"""Уточнення протягом доби: збір нових запусків NWP і журнал видач (етап 9).

Журнал `data/intraday/` — що й коли ми справді спрогнозували. Рядки лише додаються, тож він
показує живу точність, а не відтворену заднім числом. Чинна видача на годину — остання до строку
(`eval.intraday.effective`); де її немає, чинним лишається D-1.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime, timedelta

import httpx
import pandas as pd

from pvfb import config, storage
from pvfb.eval import intraday, panel
from pvfb.pipeline import forecasts
from pvfb.sources import aemo, openmeteo

log = logging.getLogger(__name__)

SOURCE = "intraday"
KEYS = ("time", "issued_at")
MW_COLS = ("d1", "fresh", "fc", "p10", "p90")
# 06z за D-1 → кінець доби D за AEST = +32 год; 12z завантажуємо повним: це й D-1 на завтра
RUN_HOURS = {"early": 36, "update": openmeteo.FORECAST_HOURS}
PUBLISH_RESERVE = timedelta(minutes=5)  # розрахунок і коміт мають устигнути до строку


def collect(
    station_id: str = "royalla",
    start: date | None = None,
    now: datetime | None = None,
    pause_s: float = 1.0,
) -> int:
    """Запуски 06z і 12z за D-1, які вже вийшли, але ще не збережені.

    За замовчуванням для сьогодні й завтра; `start` — добрати історію від цієї доби.
    """
    st = config.get_station(station_id)
    now = now or datetime.now(UTC)
    today = now.astimezone(config.MARKET_TZ).date()
    have = forecasts._stored_runs(st.id)
    added, tried, failed = 0, 0, []
    with openmeteo.client() as http:
        for day in aemo.days(start or today, today + timedelta(days=1)):
            for horizon, hours in RUN_HOURS.items():
                run = config.run_for(day, horizon)
                todo = [
                    m
                    for m in forecasts.models_for(run, include_optional=False)
                    if (m, run) not in have
                    and config.run_available_at(config.MODELS[m], run) <= now
                ]
                if not todo:
                    continue
                tried += 1
                try:
                    df = forecasts._fetch_with_fallback(http, st, run, todo, pause_s, hours)
                except httpx.HTTPError as e:  # наступний запуск добере
                    log.warning("D=%s run=%s failed: %r", day, run, e)
                    failed.append(run)
                    continue
                if not df.empty:
                    n = storage.upsert(df, openmeteo.SOURCE, st.id, keys=("model", "run", "time"))
                    added += n
                    log.info("D=%s run=%s models=%d added=%d", day, run, df["model"].nunique(), n)
                time.sleep(pause_s)
    if failed and len(failed) == tried:
        raise RuntimeError("all requests failed")
    return added


def issue(station_id: str = "royalla", now: datetime | None = None) -> int:
    """Уточнити всі години, які ще можна змінити, і дописати журнал. Повертає кількість рядків.

    Пишемо лише світлі години, де є запуск, новіший за D-1, і де щось змінилося від попередньої
    видачі. Тому повторний запуск без нових даних нічого не додає.
    """
    st = config.get_station(station_id)
    fixed = now
    now = now or datetime.now(UTC)
    today = now.astimezone(config.MARKET_TZ).date()
    days = [today, today + timedelta(days=1)]
    fc = intraday.forecast(panel.build(st.id), st.id, as_of=now, days=days)
    issued_at = fixed or datetime.now(UTC)
    gate = fc["time"].map(config.intraday_gate)
    fc = fc[(gate >= issued_at + PUBLISH_RESERVE) & (fc["n_fresh"] > 0) & (fc["p90"] > 0)]
    fc = fc.drop(columns="day").round(dict.fromkeys(MW_COLS, 3))
    new = _changed(fc, storage.read(SOURCE, st.id))
    if new.empty:
        log.info("intraday %s: no changes (%d open hours)", st.id, len(fc))
        return 0
    new = new.assign(issued_at=pd.Timestamp(issued_at).tz_convert("UTC"))
    added = storage.upsert(new, SOURCE, st.id, keys=KEYS)
    log.info("intraday %s: %s → %s issued=%d", st.id, new["time"].min(), new["time"].max(), added)
    return added


def _changed(fc: pd.DataFrame, journal: pd.DataFrame) -> pd.DataFrame:
    """Рядки, де прогноз або використані запуски відрізняються від останньої видачі."""
    if journal.empty or fc.empty:
        return fc
    last = journal.sort_values("issued_at").drop_duplicates("time", keep="last")
    last = last.set_index("time")[["fc", "runs"]].reindex(pd.DatetimeIndex(fc["time"]))
    same = (fc["fc"].to_numpy() == last["fc"].to_numpy()) & (
        fc["runs"].to_numpy() == last["runs"].to_numpy()
    )
    return fc[~same]
