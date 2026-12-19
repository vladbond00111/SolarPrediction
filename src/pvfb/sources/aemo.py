"""AEMO NEMWeb: 5-хвилинна SCADA (DISPATCH_UNIT_SCADA) з трьох шарів.

| Шар     | Що                                             | Покриття                   |
|---------|------------------------------------------------|----------------------------|
| Current | zip на кожен 5-хв інтервал                     | останні ~2 доби            |
| Archive | zip із 288 zip за ринкову добу (00:05 → 24:00) | з 2025-11-25, затримка ~2 д|
| MMSDM   | місячний CSV усіх DUID (~30 МБ zip)            | 2009 → минулий-позаминулий |

Формат MMS CSV: рядки C (службові), I (заголовок таблиці), D (дані); перші 4 поля —
тип рядка, звіт, підзвіт, версія. Колонки беремо з рядка I, бо старі MMSDM не мають
LASTCHANGED. SETTLEMENTDATE — AEST (UTC+10), **кінець** 5-хвилинного інтервалу.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd

from pvfb import config

log = logging.getLogger(__name__)

NEMWEB = "https://nemweb.com.au"
CURRENT_URL = f"{NEMWEB}/Reports/Current/Dispatch_SCADA/"
ARCHIVE_URL = f"{NEMWEB}/Reports/Archive/Dispatch_SCADA/PUBLIC_DISPATCHSCADA_{{day:%Y%m%d}}.zip"
ARCHIVE_SINCE = date(2025, 11, 25)
MMSDM_DIR = (
    f"{NEMWEB}/Data_Archive/Wholesale_Electricity/MMSDM/{{y}}/MMSDM_{{y}}_{{m:02d}}"
    "/MMSDM_Historical_Data_SQLLoader/DATA/"
)
MMSDM_NEW_NAMES_SINCE = (2024, 8)  # з 08.2024 назви PUBLIC_ARCHIVE#…, до того PUBLIC_DVD_…

SOURCE = "scada"  # назва в сховищі: data/scada/station=…/month=…
TABLE = ("DISPATCH", "UNIT_SCADA")
USER_AGENT = "pvfb/0.1 (PV forecast benchmark; research)"
_CURRENT_RE = re.compile(r"PUBLIC_DISPATCHSCADA_(\d{12})_\d+\.zip", re.IGNORECASE)


def client(timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        follow_redirects=True,
        transport=httpx.HTTPTransport(retries=3),
    )


# --- Парсер MMS CSV -------------------------------------------------------------


def read_mms_table(
    lines: Iterable[bytes],
    table: tuple[str, str] = TABLE,
    contains: Iterable[bytes] = (),
) -> pd.DataFrame:
    """Рядки D однієї таблиці як DataFrame (усі значення — рядки).

    `contains` — швидкий фільтр по сирих байтах (напр. DUID) до розбору CSV:
    місячний MMSDM має ~4,5 млн рядків, нам потрібні ~9 тис.
    """
    prefix_i = f"I,{table[0]},{table[1]},".encode()
    prefix_d = f"D,{table[0]},{table[1]},".encode()
    needles = tuple(contains)
    columns: list[str] | None = None
    rows: list[list[str]] = []
    for line in lines:
        if line.startswith(prefix_d):
            if needles and not any(n in line for n in needles):
                continue
            rows.append(next(csv.reader([line.decode().rstrip("\r\n")]))[4:])
        elif line.startswith(prefix_i):
            columns = next(csv.reader([line.decode().rstrip("\r\n")]))[4:]
    if columns is None:
        return pd.DataFrame()
    width = len(columns)
    return pd.DataFrame([r[:width] for r in rows], columns=columns)


def to_scada_frame(raw: pd.DataFrame, duids: Iterable[str]) -> pd.DataFrame:
    """MMS UNIT_SCADA → колонки time (UTC, кінець інтервалу), duid, mw."""
    if raw.empty:
        return pd.DataFrame(
            {
                "time": pd.Series(dtype="datetime64[us, UTC]"),
                "duid": pd.Series(dtype="str"),
                "mw": pd.Series(dtype="float64"),
            }
        )
    df = raw[raw["DUID"].isin(set(duids))]
    local = pd.to_datetime(df["SETTLEMENTDATE"], format="%Y/%m/%d %H:%M:%S")
    out = pd.DataFrame(
        {
            "time": local.dt.tz_localize(config.MARKET_TZ).dt.tz_convert("UTC"),
            "duid": df["DUID"].astype("str"),
            "mw": pd.to_numeric(df["SCADAVALUE"], errors="coerce"),
        }
    )
    out = out.drop_duplicates(["duid", "time"], keep="last")
    return out.sort_values(["duid", "time"]).reset_index(drop=True)


def zip_lines(data: bytes) -> Iterator[bytes]:
    """Рядки з усіх CSV у zip; вкладені zip (денний архів) розкриваються рекурсивно."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if name.lower().endswith(".zip"):
                yield from zip_lines(zf.read(name))
            elif name.lower().endswith(".csv"):
                with zf.open(name) as f:
                    yield from f


def _zip_file_lines(path: Path) -> Iterator[bytes]:
    """Як `zip_lines`, але потоково з файлу (місячний MMSDM розпаковується в ~400 МБ CSV)."""
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.lower().endswith(".csv"):
                with zf.open(name) as f:
                    yield from f


def parse_scada_zip(data: bytes, duids: Iterable[str]) -> pd.DataFrame:
    duids = list(duids)
    raw = read_mms_table(zip_lines(data), contains=[d.encode() for d in duids])
    return to_scada_frame(raw, duids)


# --- Current: живі дані -----------------------------------------------------------


def list_current(http: httpx.Client) -> list[tuple[datetime, str]]:
    """Файли Current як (кінець інтервалу в UTC, абсолютний URL), за зростанням часу."""
    resp = http.get(CURRENT_URL)
    resp.raise_for_status()
    found: dict[datetime, str] = {}
    for href in re.findall(r'href="([^"]+)"', resp.text, flags=re.IGNORECASE):
        m = _CURRENT_RE.search(href)
        if not m:
            continue
        local = datetime.strptime(m.group(1), "%Y%m%d%H%M").replace(tzinfo=config.MARKET_TZ)
        found[local.astimezone(UTC)] = str(httpx.URL(CURRENT_URL).join(href))
    return sorted(found.items())


def fetch_current(
    http: httpx.Client, duids: Iterable[str], since: datetime | None = None
) -> pd.DataFrame:
    """Усі інтервали Current, новіші за `since` (UTC). None → усе, що є (~576 файлів).

    Збійний файл пропускаємо, щоб не втратити решту: дірку закриє денний Archive
    (`patch_recent`). RuntimeError — лише коли не вдався жоден файл.
    """
    duids = list(duids)
    files = [(ts, url) for ts, url in list_current(http) if since is None or ts > since]
    frames = []
    last_error: Exception | None = None
    for ts, url in files:
        try:
            resp = http.get(url)
            resp.raise_for_status()
            frames.append(parse_scada_zip(resp.content, duids))
        except (httpx.HTTPError, zipfile.BadZipFile, ValueError, KeyError) as e:
            log.warning("scada current %s skipped: %s: %s", ts, type(e).__name__, e)
            last_error = e
    if files and not frames:
        raise RuntimeError(f"scada current: all {len(files)} files failed") from last_error
    if last_error is not None:
        log.warning("scada current: skipped %d of %d files", len(files) - len(frames), len(files))
    return _concat(frames)


# --- Archive: денні пакети ---------------------------------------------------------


def fetch_archive_day(http: httpx.Client, day: date, duids: Iterable[str]) -> pd.DataFrame:
    """Ринкова доба AEST (інтервали 00:05 → 24:00). 404 → порожньо (ще не опубліковано)."""
    resp = http.get(ARCHIVE_URL.format(day=day))
    if resp.status_code == 404:
        return to_scada_frame(pd.DataFrame(), duids)
    resp.raise_for_status()
    return parse_scada_zip(resp.content, duids)


# --- MMSDM: місячні архіви -----------------------------------------------------------


def mmsdm_url(year: int, month: int) -> str:
    base = MMSDM_DIR.format(y=year, m=month)
    if (year, month) >= MMSDM_NEW_NAMES_SINCE:
        return f"{base}PUBLIC_ARCHIVE%23DISPATCH_UNIT_SCADA%23FILE01%23{year}{month:02d}010000.zip"
    return f"{base}PUBLIC_DVD_DISPATCH_UNIT_SCADA_{year}{month:02d}010000.zip"


def download_mmsdm(http: httpx.Client, year: int, month: int, cache_dir: Path) -> Path | None:
    """Завантажити місячний zip у кеш (повторно не качає). None, якщо місяць ще не опубліковано."""
    path = cache_dir / f"mmsdm_dispatch_unit_scada_{year}{month:02d}.zip"
    if path.exists():
        return path
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".zip.tmp")
    with http.stream("GET", mmsdm_url(year, month)) as resp:
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in resp.iter_bytes(1 << 20):
                f.write(chunk)
    tmp.replace(path)
    return path


def read_mmsdm(path: Path, duids: Iterable[str]) -> pd.DataFrame:
    duids = list(duids)
    raw = read_mms_table(_zip_file_lines(path), contains=[d.encode() for d in duids])
    return to_scada_frame(raw, duids)


# --- Допоміжне -------------------------------------------------------------------------


def _concat(frames: list[pd.DataFrame]) -> pd.DataFrame:
    frames = [f for f in frames if not f.empty]
    if not frames:
        return to_scada_frame(pd.DataFrame(), [])
    out = pd.concat(frames, ignore_index=True).drop_duplicates(["duid", "time"], keep="last")
    return out.sort_values(["duid", "time"]).reset_index(drop=True)


def to_hourly(df: pd.DataFrame) -> pd.DataFrame:
    """5 хв → 1 год з міткою кінця години: година t = інтервали (t−1h, t].

    Так само усереднене опромінення Open-Meteo (середнє за попередню годину).
    `n` — кількість 5-хв значень (повна година = 12); неповні години відсіює QC.
    """
    s = df.set_index("time")["mw"]
    agg = s.resample("1h", closed="right", label="right").agg(["mean", "count"])
    return agg.rename(columns={"mean": "mw", "count": "n"}).rename_axis("time").reset_index()


def mmsdm_months(start: date, end: date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def days(start: date, end: date) -> Iterator[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)
