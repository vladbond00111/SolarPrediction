"""AEMO: комерційний облік генерації METER_DATA_GEN_DUID (звіт Next Day Actual Gen).

Незалежне від SCADA джерело: лічильник на точці приєднання. Публікується наступного дня
для торгової доби 04:00 → 04:00 AEST; крок 5 хв, INTERVAL_DATETIME — AEST, **кінець** інтервалу.
Попри назву, MWH_READING — це середня потужність за інтервал у МВт: на Royalla вона збігається
з SCADA (кореляція 1,0, енергія = сума / 12).

| Шар     | Що                                          | Покриття          |
|---------|---------------------------------------------|-------------------|
| Current | zip на торгову добу                         | останні ~60 діб   |
| Archive | zip за місяць (усередині — zip на кожну добу) | з 10.2025         |

Навіщо: відрізнити справжню зупинку станції (нуль і в SCADA, і в лічильнику) від збою
телеметрії (нуль лише в SCADA).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, datetime

import httpx
import pandas as pd

from pvfb import config
from pvfb.sources import aemo

CURRENT_URL = f"{aemo.NEMWEB}/Reports/Current/Next_Day_Actual_Gen/"
ARCHIVE_URL = (
    f"{aemo.NEMWEB}/Reports/Archive/Next_Day_Actual_Gen/NEXT_DAY_ACTUAL_GEN_{{y}}{{m:02d}}01.zip"
)
ARCHIVE_SINCE = date(2025, 10, 1)
SOURCE = "meter"
TABLE = ("METER_DATA", "GEN_DUID")
_CURRENT_RE = re.compile(r"PUBLIC_NEXT_DAY_ACTUAL_GEN_(\d{8})_\d+\.zip", re.IGNORECASE)


def to_frame(raw: pd.DataFrame, duids: Iterable[str]) -> pd.DataFrame:
    """MMS METER_DATA_GEN_DUID → time (UTC, кінець інтервалу), duid, mw."""
    if raw.empty:
        return pd.DataFrame(
            {
                "time": pd.Series(dtype="datetime64[us, UTC]"),
                "duid": pd.Series(dtype="str"),
                "mw": pd.Series(dtype="float64"),
            }
        )
    df = raw[raw["DUID"].isin(set(duids))]
    local = pd.to_datetime(df["INTERVAL_DATETIME"], format="%Y/%m/%d %H:%M:%S")
    out = pd.DataFrame(
        {
            "time": local.dt.tz_localize(config.MARKET_TZ).dt.tz_convert("UTC"),
            "duid": df["DUID"].astype("str"),
            "mw": pd.to_numeric(df["MWH_READING"], errors="coerce"),
        }
    )
    # доба може трапитися двічі (перевидання) — лишаємо останню версію
    out = out.drop_duplicates(["duid", "time"], keep="last")
    return out.sort_values(["duid", "time"]).reset_index(drop=True)


def parse(data: bytes, duids: Iterable[str]) -> pd.DataFrame:
    duids = list(duids)
    raw = aemo.read_mms_table(aemo.zip_lines(data), TABLE, contains=[d.encode() for d in duids])
    return to_frame(raw, duids)


def list_current(http: httpx.Client) -> list[tuple[date, str]]:
    """Файли Current як (торгова доба, абсолютний URL), за зростанням."""
    resp = http.get(CURRENT_URL)
    resp.raise_for_status()
    found: dict[date, str] = {}
    for href in re.findall(r'href="([^"]+)"', resp.text, flags=re.IGNORECASE):
        m = _CURRENT_RE.search(href)
        if m:
            day = datetime.strptime(m.group(1), "%Y%m%d").date()
            found[day] = str(httpx.URL(CURRENT_URL).join(href))
    return sorted(found.items())


def fetch_current(
    http: httpx.Client, duids: Iterable[str], since: date | None = None
) -> pd.DataFrame:
    """Торгові доби з Current, не раніше `since` (None → усі ~60)."""
    duids = list(duids)
    frames = []
    for day, url in list_current(http):
        if since is not None and day < since:
            continue
        resp = http.get(url)
        resp.raise_for_status()
        frames.append(parse(resp.content, duids))
    return _concat(frames, duids)


def fetch_archive_month(http: httpx.Client, year: int, month: int, duids) -> pd.DataFrame:
    """Місяць з Archive. 404 → порожньо (місяць ще в Current або до ARCHIVE_SINCE)."""
    resp = http.get(ARCHIVE_URL.format(y=year, m=month))
    if resp.status_code == 404:
        return to_frame(pd.DataFrame(), duids)
    resp.raise_for_status()
    return parse(resp.content, duids)


def _concat(frames: list[pd.DataFrame], duids) -> pd.DataFrame:
    frames = [f for f in frames if not f.empty]
    if not frames:
        return to_frame(pd.DataFrame(), duids)
    out = pd.concat(frames, ignore_index=True).drop_duplicates(["duid", "time"], keep="last")
    return out.sort_values(["duid", "time"]).reset_index(drop=True)
