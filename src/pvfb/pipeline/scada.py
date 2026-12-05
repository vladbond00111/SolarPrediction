"""Збір SCADA: живий (Current), щоденне латання дірок (Archive) і backfill (MMSDM)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from pvfb import config, storage
from pvfb.sources import aemo

log = logging.getLogger(__name__)


def _save(df: pd.DataFrame, station: config.Station) -> int:
    df = df[df["duid"] == station.duid][["time", "mw"]]
    return storage.upsert(df, aemo.SOURCE, station.id)


def collect_live(station_id: str = "royalla") -> int:
    """Нові інтервали з Current (новіші за останній збережений). Для hourly-job."""
    st = config.get_station(station_id)
    since = storage.last_time(aemo.SOURCE, st.id)
    with aemo.client() as http:
        df = aemo.fetch_current(http, [st.duid], since=since)
    added = _save(df, st)
    log.info("scada live %s: since=%s fetched=%d added=%d", st.id, since, len(df), added)
    return added


def patch_recent(station_id: str = "royalla", lookback_days: int = 4) -> int:
    """Перезалити останні доби з Archive: латає дірки, якщо hourly-job пропускав запуски."""
    st = config.get_station(station_id)
    today = datetime.now(config.MARKET_TZ).date()
    added = 0
    with aemo.client() as http:
        for day in aemo.days(today - timedelta(days=lookback_days), today - timedelta(days=1)):
            added += _save(aemo.fetch_archive_day(http, day, [st.duid]), st)
    log.info("scada archive patch %s: last %d days, added=%d", st.id, lookback_days, added)
    return added


def backfill(
    station_id: str = "royalla",
    start: date = date(2024, 1, 1),
    end: date | None = None,
    cache_dir: Path | None = None,
) -> int:
    """Історія: MMSDM по місяцях → Archive по днях для неопублікованих місяців → Current."""
    st = config.get_station(station_id)
    end = end or datetime.now(config.MARKET_TZ).date()
    cache_dir = cache_dir or config.data_dir() / "cache" / "aemo"
    added = 0
    with aemo.client(timeout=300) as http:
        for y, m in aemo.mmsdm_months(start, end):
            path = aemo.download_mmsdm(http, y, m, cache_dir)
            if path is not None:
                n = _save(aemo.read_mmsdm(path, [st.duid]), st)
                log.info("mmsdm %d-%02d: added=%d", y, m, n)
            else:
                first = max(date(y, m, 1), start, aemo.ARCHIVE_SINCE)
                last = min((pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd()).date(), end)
                n = sum(
                    _save(aemo.fetch_archive_day(http, d, [st.duid]), st)
                    for d in aemo.days(first, last)
                )
                log.info("archive %d-%02d (%s → %s): added=%d", y, m, first, last, n)
            added += n
        n = _save(aemo.fetch_current(http, [st.duid]), st)
        log.info("current: added=%d", n)
        added += n
    return added


def coverage(station_id: str = "royalla") -> pd.DataFrame:
    """Повнота по ринкових добах: кількість 5-хв інтервалів (норма 288)."""
    df = storage.read(aemo.SOURCE, station_id)
    if df.empty:
        return pd.DataFrame(columns=["day", "n"])
    day = (df["time"] - pd.Timedelta("1ns")).dt.tz_convert(config.MARKET_TZ).dt.date
    return df.groupby(day).size().rename("n").rename_axis("day").reset_index()
