"""Parquet-сховище: data/{source}/station={id}/month=YYYY-MM/part.parquet.

Правила:
- час лише tz-aware UTC; місяць партиції рахується в UTC;
- upsert ідемпотентний: дублікати за ключами замінюються новішими рядками;
- запис атомарний (тимчасовий файл + os.replace), тож обірваний job не псує партицію.

Hive-розкладка дає змогу читати все одразу через DuckDB:
    read_parquet('data/scada/*/*/*.parquet', hive_partitioning = true)
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pandas as pd

from pvfb import config

PART_FILE = "part.parquet"
TIME_DTYPE = "datetime64[us, UTC]"  # юніт Parquet і pandas 3 за замовчуванням


def station_dir(source: str, station_id: str, root: Path | None = None) -> Path:
    return (root or config.data_dir()) / source / f"station={station_id}"


def _ensure_utc(df: pd.DataFrame, time_col: str) -> pd.DataFrame:
    if time_col not in df.columns:
        raise KeyError(f"column {time_col!r} not found")
    col = df[time_col]
    if not isinstance(col.dtype, pd.DatetimeTZDtype):
        raise ValueError(f"column {time_col!r} must be tz-aware (UTC), got {col.dtype}")
    out = df.copy()
    out[time_col] = col.dt.tz_convert("UTC").astype(TIME_DTYPE)
    return out


def _normalize_times(df: pd.DataFrame) -> pd.DataFrame:
    """Зводимо всі tz-колонки до одного юніта (us) в UTC, щоб concat і порівняння були стабільні."""
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.tz_convert("UTC").astype(TIME_DTYPE)
    return df


def _atomic_write(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def upsert(
    df: pd.DataFrame,
    source: str,
    station_id: str,
    keys: Sequence[str] = ("time",),
    time_col: str = "time",
    root: Path | None = None,
) -> int:
    """Додати або оновити рядки. Повертає кількість нових ключів (оновлення не рахуються)."""
    if df.empty:
        return 0
    keys = list(keys)
    missing = [k for k in keys if k not in df.columns]
    if missing:
        raise KeyError(f"key columns not found: {missing}")
    df = _ensure_utc(df, time_col)
    if df.duplicated(keys).any():
        df = df.drop_duplicates(keys, keep="last")

    base = station_dir(source, station_id, root)
    added = 0
    months = df[time_col].dt.strftime("%Y-%m")
    for month, part in df.groupby(months, sort=True):
        path = base / f"month={month}" / PART_FILE
        if path.exists():
            old = _normalize_times(pd.read_parquet(path))
            combined = pd.concat([old, part], ignore_index=True)
            combined = combined.drop_duplicates(keys, keep="last")
            added += len(combined) - len(old)
        else:
            combined = part
            added += len(part)
        combined = combined.sort_values(keys, kind="stable").reset_index(drop=True)
        _atomic_write(combined, path)
    return added


def last_time(
    source: str, station_id: str, time_col: str = "time", root: Path | None = None
) -> pd.Timestamp | None:
    """Найпізніша мітка часу в сховищі (читає лише останню місячну партицію)."""
    parts = sorted(station_dir(source, station_id, root).glob(f"month=*/{PART_FILE}"))
    if not parts:
        return None
    col = pd.read_parquet(parts[-1], columns=[time_col])[time_col]
    return None if col.empty else col.max().tz_convert("UTC")


def _month_key(ts: datetime | pd.Timestamp) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m")


def read(
    source: str,
    station_id: str,
    start: datetime | pd.Timestamp | None = None,
    end: datetime | pd.Timestamp | None = None,
    time_col: str = "time",
    root: Path | None = None,
) -> pd.DataFrame:
    """Прочитати [start, end) в UTC. Межі мають бути tz-aware. Немає даних → порожній DataFrame."""
    for name, ts in (("start", start), ("end", end)):
        if ts is not None and pd.Timestamp(ts).tzinfo is None:
            raise ValueError(f"{name} must be tz-aware")

    base = station_dir(source, station_id, root)
    if not base.exists():
        return pd.DataFrame()
    lo = _month_key(start) if start is not None else None
    hi = _month_key(end) if end is not None else None
    paths = []
    for d in sorted(base.glob("month=*")):
        month = d.name.removeprefix("month=")
        if (lo and month < lo) or (hi and month > hi):
            continue
        if (d / PART_FILE).exists():
            paths.append(d / PART_FILE)
    if not paths:
        return pd.DataFrame()

    df = _normalize_times(pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True))
    mask = pd.Series(True, index=df.index)
    if start is not None:
        mask &= df[time_col] >= pd.Timestamp(start).tz_convert("UTC")
    if end is not None:
        mask &= df[time_col] < pd.Timestamp(end).tz_convert("UTC")
    return df.loc[mask].reset_index(drop=True)
