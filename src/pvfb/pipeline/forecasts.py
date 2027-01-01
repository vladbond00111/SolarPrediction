"""Архів прогнозів NWP: для доби D — запуск 12z UTC за D-2 (config.d1_run_utc).

Той самий запуск — ранкове оновлення для доби D-1 (config.update_run_utc), тож окремо його
не завантажуємо: для доби D потрібні запуски, зібрані для D (D-1) і для D+1 (оновлення).
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

import httpx
import pandas as pd

from pvfb import config, storage
from pvfb.sources import aemo, openmeteo

log = logging.getLogger(__name__)


def models_for(run: datetime, include_optional: bool = True) -> list[str]:
    return [
        m.id
        for m in config.MODELS.values()
        if m.single_runs_since <= run.date() and (include_optional or not m.optional)
    ]


def _stored_runs(station_id: str) -> set[tuple[str, datetime]]:
    df = storage.read(openmeteo.SOURCE, station_id)
    if df.empty:
        return set()
    pairs = df[["model", "run"]].drop_duplicates()
    return {(m, r.to_pydatetime()) for m, r in pairs.itertuples(index=False)}


def collect_d1(
    station_id: str = "royalla",
    start: date | None = None,
    end: date | None = None,
    pause_s: float = 1.0,
) -> int:
    """Запуски для діб D ∈ [start, end]. За замовчуванням — завтра (живий D-1) і 5 діб до нього.

    Повторний запуск продовжує з місця зупинки: вже збережені (model, run) пропускаються.
    """
    st = config.get_station(station_id)
    tomorrow = datetime.now(config.MARKET_TZ).date() + timedelta(days=1)
    # за замовчуванням ще й 5 попередніх діб: добираємо запуски, що запізнилися чи впали
    heal = start is None
    start, end = start or tomorrow - timedelta(days=5), end or tomorrow
    have = _stored_runs(st.id)
    added = 0
    failed: list[date] = []
    with openmeteo.client() as http:
        for day in aemo.days(start, end):
            run = config.d1_run_utc(day)
            # при добиранні минулих діб опційні моделі (часто без запуску) не перепитуємо
            optional = not heal or day == end
            todo = [m for m in models_for(run, optional) if (m, run) not in have]
            if not todo:
                continue
            try:
                df = _fetch_with_fallback(http, st, run, todo, pause_s)
            except httpx.HTTPError as e:  # таймаут чи 5xx: пропустити добу, наступний запуск добере
                log.warning("D=%s run=%s failed: %r", day, run, e)
                failed.append(day)
                time.sleep(pause_s * 10)
                continue
            if df.empty:
                continue
            n = storage.upsert(df, openmeteo.SOURCE, st.id, keys=("model", "run", "time"))
            added += n
            log.info("D=%s run=%s models=%d added=%d", day, run, df["model"].nunique(), n)
            time.sleep(pause_s)
    if failed:
        log.warning("failed days (%d): %s", len(failed), ", ".join(map(str, failed)))
        if len(failed) == len(list(aemo.days(start, end))):
            raise RuntimeError("all requests failed")
    return added


def _fetch_with_fallback(
    http,
    st: config.Station,
    run: datetime,
    models,
    pause_s: float,
    hours: int = openmeteo.FORECAST_HOURS,
):
    """Один запит на всі моделі; якщо 400 (якоїсь моделі немає для цього запуску) — по одній."""
    try:
        return openmeteo.fetch_run(http, st.lat, st.lon, run, models, hours)
    except ValueError:
        log.warning("run %s: multi-model request failed, retrying per model", run)
    parts = []
    for m in models:
        time.sleep(pause_s)
        try:
            parts.append(openmeteo.fetch_run(http, st.lat, st.lon, run, [m], hours))
        except ValueError as e:
            log.warning("skip: %s", e)
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
