"""Станції, NWP-моделі, шляхи та правила часу для D-1.

Час: усе зберігаємо в UTC. Ринок NEM живе в AEST (UTC+10, без літнього часу),
тому межі доби рахуємо в `Etc/GMT-10`, а не в Australia/Sydney (там є DST).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[2]
STATIONS_FILE = Path(__file__).with_name("stations.yaml")

MARKET_TZ = ZoneInfo("Etc/GMT-10")  # AEST = UTC+10; знак в Etc/ інвертований
ISSUE_TIME_LOCAL = time(11, 0)  # видача прогнозу D-1 об 11:00 AEST (= 01:00 UTC)
UPDATE_ISSUE_LOCAL = time(7, 0)  # ранкове оновлення в саму добу D (запуск 12z UTC за D-1)
D1_RUN_HOUR_UTC = 12  # для доби D беремо запуск 12z UTC за D-2 (у всіх моделей однаковий)
EARLY_RUN_HOUR_UTC = 6  # запуск 06z UTC за D-1: готовий близько опівночі AEST, для ранкових годин
AVAILABILITY_MARGIN = timedelta(hours=1)  # запас до виміряної затримки появи запуску

# Уточнення протягом доби (етап 9): прогноз на годину можна змінити не пізніше ніж за 3 год до її
# початку; планова видача — за 4 год, тобто запуск о 08:xx AEST уточнює 12:00–13:00.
INTRADAY_GATE = timedelta(hours=3)
INTRADAY_LEAD = timedelta(hours=4)
HOUR = timedelta(hours=1)


def data_dir() -> Path:
    """Корінь Parquet-сховища; можна перевизначити змінною PVFB_DATA_DIR."""
    return Path(os.environ.get("PVFB_DATA_DIR", ROOT / "data"))


# --- Станції -----------------------------------------------------------------


@dataclass(frozen=True)
class Regime:
    name: str
    start: date
    end: date | None  # включно; None = триває
    exclude: bool = False  # виключити з калібрування й тесту
    availability: float | None = None  # частка робочого обладнання (1.0 = повна потужність)

    def contains(self, day: date) -> bool:
        return self.start <= day and (self.end is None or day <= self.end)


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    duid: str
    nem_region: str
    lat: float
    lon: float
    market_tz: str
    ac_capacity_mw: float
    dc_capacity_mwp: float
    tilt_deg: float | None
    azimuth_pvlib_deg: float
    dc_loss: float
    gcr: float
    shade_factor: float
    regimes: tuple[Regime, ...]
    weather_obs: tuple[str, ...] = ()

    def regime_on(self, day: date) -> Regime | None:
        """Режим потужності на ринкову (AEST) добу `day`."""
        return next((r for r in self.regimes if r.contains(day)), None)


@cache
def load_stations(path: Path = STATIONS_FILE) -> dict[str, Station]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    stations = {}
    for sid, s in raw.items():
        regimes = tuple(
            Regime(
                name=r["name"],
                start=r["start"],
                end=r.get("end"),
                exclude=bool(r.get("exclude", False)),
                availability=r.get("availability"),
            )
            for r in s.get("regimes", [])
        )
        stations[sid] = Station(
            id=sid,
            name=s["name"],
            duid=s["duid"],
            nem_region=s["nem_region"],
            lat=float(s["lat"]),
            lon=float(s["lon"]),
            market_tz=s["market_tz"],
            ac_capacity_mw=float(s["ac_capacity_mw"]),
            dc_capacity_mwp=float(s["dc_capacity_mwp"]),
            tilt_deg=s.get("tilt_deg"),
            azimuth_pvlib_deg=float(s["azimuth_pvlib_deg"]),
            dc_loss=float(s.get("dc_loss", 0.10)),
            gcr=float(s["gcr"]),
            shade_factor=float(s.get("shade_factor", 1.0)),
            regimes=regimes,
            weather_obs=tuple(s.get("weather_obs", [])),
        )
    return stations


def get_station(station_id: str) -> Station:
    try:
        return load_stations()[station_id]
    except KeyError:
        raise KeyError(f"unknown station {station_id!r}; see {STATIONS_FILE.name}") from None


# --- NWP-моделі (Open-Meteo Single Runs) ---------------------------------------


@dataclass(frozen=True)
class NwpModel:
    id: str  # параметр `models=` в Open-Meteo
    label: str
    availability_delay_h: float  # ініціалізація → поява в Open-Meteo (виміряно 05.12.2026)
    single_runs_since: date
    optional: bool = False


MODELS: dict[str, NwpModel] = {
    m.id: m
    for m in (
        NwpModel("ecmwf_ifs", "ECMWF IFS HRES 9 km", 6.6, date(2024, 3, 1)),
        NwpModel("ecmwf_ifs025", "ECMWF IFS 0.25°", 7.7, date(2026, 4, 3)),
        NwpModel("ecmwf_aifs025_single", "ECMWF AIFS 0.25°", 5.6, date(2026, 4, 3)),
        NwpModel("ncep_gfs_global", "NCEP GFS 0.13°", 5.7, date(2026, 4, 3)),
        NwpModel("dwd_icon_global", "DWD ICON global", 4.8, date(2026, 4, 3)),
        NwpModel("meteofrance_arpege_world", "Météo-France ARPEGE", 4.6, date(2026, 4, 3)),
        NwpModel("ukmo_global_deterministic_10km", "UKMO global 10 km", 7.5, date(2026, 4, 3)),
        NwpModel("cmc_gem_gdps", "CMC GEM GDPS", 5.9, date(2026, 4, 3), optional=True),
    )
}


# --- Правила D-1 ----------------------------------------------------------------


def target_window_utc(target_day: date) -> tuple[datetime, datetime]:
    """Доба D за AEST як напіввідкритий інтервал [початок, кінець) в UTC."""
    start = datetime.combine(target_day, time(0), MARKET_TZ)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def issue_time_utc(target_day: date) -> datetime:
    """Момент видачі прогнозу на добу D: 11:00 AEST за D-1."""
    issue = datetime.combine(target_day - timedelta(days=1), ISSUE_TIME_LOCAL, MARKET_TZ)
    return issue.astimezone(UTC)


def d1_run_utc(target_day: date) -> datetime:
    """Запуск NWP, який використовуємо для D-1: 12z UTC за D-2."""
    run_day = target_day - timedelta(days=2)
    return datetime.combine(run_day, time(D1_RUN_HOUR_UTC), UTC)


def update_run_utc(target_day: date) -> datetime:
    """Запуск для оновленого прогнозу доби D: 12z UTC за D-1 (випередження 2–26 год)."""
    return datetime.combine(target_day - timedelta(days=1), time(D1_RUN_HOUR_UTC), UTC)


def update_issue_utc(target_day: date) -> datetime:
    """Момент видачі оновлення: 07:00 AEST у добу D."""
    return datetime.combine(target_day, UPDATE_ISSUE_LOCAL, MARKET_TZ).astimezone(UTC)


def early_run_utc(target_day: date) -> datetime:
    """Запуск 06z UTC за D-1: свіжіший за D-1, доки ранкового 12z ще немає."""
    return datetime.combine(target_day - timedelta(days=1), time(EARLY_RUN_HOUR_UTC), UTC)


HORIZONS = {"d1": d1_run_utc, "early": early_run_utc, "update": update_run_utc}


def run_for(target_day: date, horizon: str = "d1") -> datetime:
    return HORIZONS[horizon](target_day)


def intraday_gate(label: datetime) -> datetime:
    """Крайній строк змін для години з міткою кінця `label` (сам строк ще годиться)."""
    return label - HOUR - INTRADAY_GATE


def intraday_target(now: datetime) -> datetime:
    """Мітка кінця години, яку планово уточнює запуск у момент `now` (08:07 → 13:00 AEST)."""
    return now.replace(minute=0, second=0, microsecond=0) + INTRADAY_LEAD + HOUR


def run_available_at(model: NwpModel, run: datetime) -> datetime:
    """Найраніший момент, коли запуск чесно можна вважати доступним (із запасом)."""
    return run + timedelta(hours=model.availability_delay_h) + AVAILABILITY_MARGIN
