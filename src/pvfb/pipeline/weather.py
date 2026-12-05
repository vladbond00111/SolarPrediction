"""Фактична погода: зрізи BoM (щогодини). Далі тут з'являться супутник і CAMS."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from pvfb import config, storage
from pvfb.sources import bom, cams, reanalysis, satellite

log = logging.getLogger(__name__)


def collect_bom(station_id: str = "royalla") -> int:
    st = config.get_station(station_id)
    ids = bom.station_ids(st.weather_obs)
    df = bom.parse(bom.fetch_xml(), ids)
    added = storage.upsert(df, bom.SOURCE, st.id, keys=("bom_id", "time"))
    log.info("bom %s: stations=%s rows=%d added=%d", st.id, ids, len(df), added)
    return added


def backfill_satellite(station_id: str = "royalla", start: date = date(2024, 1, 1)) -> int:
    """Історія Open-Meteo Satellite до вчора (UTC); порожні години API відкидає."""
    st = config.get_station(station_id)
    end = datetime.now(config.MARKET_TZ).date() - timedelta(days=1)
    df = satellite.fetch(st.lat, st.lon, start, end)
    added = storage.upsert(df, satellite.SOURCE, st.id)
    log.info("satellite %s: %s → %s rows=%d added=%d", st.id, start, end, len(df), added)
    return added


def collect_cams(
    station_id: str = "royalla", start: date | None = None, end: date | None = None
) -> int:
    """CAMS 15 хв за [start, end]; за замовчуванням останні 5 діб (перекриття ловить правки)."""
    st = config.get_station(station_id)
    today = datetime.now(config.MARKET_TZ).date()
    end = end or today - timedelta(days=1)
    start = start or end - timedelta(days=4)
    df = cams.fetch(st.lat, st.lon, start, end)
    added = storage.upsert(df, cams.SOURCE, st.id)
    log.info("cams %s: %s → %s rows=%d added=%d", st.id, start, end, len(df), added)
    return added


def backfill_reanalysis(station_id: str = "royalla", start: date = date(2024, 1, 1)) -> int:
    st = config.get_station(station_id)
    end = datetime.now(config.MARKET_TZ).date() - timedelta(days=2)
    df = reanalysis.fetch(st.lat, st.lon, start, end)
    added = storage.upsert(df, reanalysis.SOURCE, st.id)
    log.info("reanalysis %s: %s → %s rows=%d added=%d", st.id, start, end, len(df), added)
    return added
