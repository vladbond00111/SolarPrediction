"""Статистична корекція ансамблю (етапи 7.3, 7.6): поправка за годиною і LightGBM.

Обидва варіанти додають до ансамблю поправку, вивчену на минулих похибках (факт − ансамбль):

- `ens_hourly` — середня похибка цієї години доби за останні 30 діб; простий еталон;
- `ens_lgbm`   — дерева рішень: поправка залежить від прогнозів усіх моделей, їхнього
                 розкиду, висоти Сонця, ясного неба й години.

Чесність: для доби D навчання бачить факт лише до D-2 (о 11:00 AEST D-1 доба D-1 ще триває).
Ранкове оновлення (07:00 у добу D) коригуємо так само, але з окремим навчанням на його
прогнозах; факт за D-1 тоді вже відомий, та перевірка не показала від нього користі.
LightGBM перенавчається раз на 7 діб; межі блоків відлічуються від першої доби з ансамблем, а
не від «сьогодні», тож щогодинний і щоденний експорт дають ту саму модель. Перші 60 діб —
розгін без прогнозу. `band` дає смугу P10–P90 навколо `ens_lgbm` (він же P50, бо `l1` — медіана):
ті самі ознаки й розклад навчання, але ціль — квантиль (етап 7.10). Потужність ділимо на доступну
потужність режиму, щоб навчене в одному режимі годилося для іншого. Гіперпараметри
зафіксовано наперед, під тест не підбирались.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd

from pvfb import config
from pvfb.model import pvmodel

HOURLY, LGBM = "ens_hourly", "ens_lgbm"
MODELS = (HOURLY, LGBM)

KNOWN_LAG_DAYS = 2  # останній повний факт на момент видачі — за D-2
HOURLY_WINDOW_DAYS = 30
WARMUP_DAYS = 60
REFIT_DAYS = 7
N_TREES = 150
BAND = {"p10": 0.1, "p90": 0.9}
LGBM_PARAMS = {
    "objective": "l1",  # мінімізуємо те, чим міряємо (nMAE)
    "learning_rate": 0.03,
    "num_leaves": 8,
    "min_data_in_leaf": 40,
    "bagging_fraction": 0.7,
    "bagging_freq": 1,
    "feature_fraction": 0.6,
    "seed": 0,
    "deterministic": True,
    "force_row_wise": True,
    "num_threads": 2,
    "verbose": -1,
}


def _capacity(st: config.Station, day: date) -> float:
    r = st.regime_on(day)
    if r is None or r.exclude:
        return np.nan
    return st.ac_capacity_mw * (1.0 if r.availability is None else r.availability)


def features(fc: pd.DataFrame, members: list[str], st: config.Station) -> pd.DataFrame:
    """Рядок на годину: day, time, cap, daylight, ens і ознаки (частки доступної потужності)."""
    wide = fc[fc["model"].isin([*members, "ensemble"])].pivot_table(
        index=["day", "time"], columns="model", values="fc"
    )
    wide = wide.reindex(columns=[*members, "ensemble"]).dropna(subset=["ensemble"]).reset_index()
    times = pd.DatetimeIndex(wide["time"])
    p = pvmodel.PlantParams.from_station(st, availability=1.0)
    caps = {d: _capacity(st, d) for d in wide["day"].unique()}
    out = wide[["day", "time"]].copy()
    out["cap"] = wide["day"].map(caps).astype(float)
    out["daylight"] = (pvmodel.elevation_at(times - pd.Timedelta("1h"), p) > 0) | (
        pvmodel.elevation_at(times, p) > 0
    )
    for m in members:
        out[m] = wide[m] / out["cap"]  # пропущена модель лишається NaN: LightGBM це вміє
    out["ens"] = wide["ensemble"] / out["cap"]
    out["spread"] = out[members].std(axis=1, ddof=0)
    out["elev"] = pvmodel.solar_position(times, p)["apparent_elevation"].to_numpy()
    out["cs"] = pvmodel.simulate_clearsky(times, p).to_numpy() / st.ac_capacity_mw
    out["hour"] = (times - pd.Timedelta("1h")).tz_convert(config.MARKET_TZ).hour
    out["ens_to_cs"] = out["ens"] / out["cs"].clip(lower=0.025)
    return out


def _setup(fc, panel, members, station_id, days):
    """Спільна підготовка: таблиця годин, ознаки, ціль, придатні години, номери діб, що рахувати."""
    x = features(fc, members, config.get_station(station_id))
    x = x[x["cap"].notna()].merge(panel[["time", "mw", "qc_ok"]], on="time", how="left")
    cols = [*members, "ens", "spread", "elev", "cs", "hour", "ens_to_cs"]
    resid = x["mw"] / x["cap"] - x["ens"]
    usable = (x["daylight"] & x["qc_ok"].eq(True) & resid.notna()).to_numpy()
    n = pd.to_datetime(x["day"])
    n = (n - n.min()).dt.days.to_numpy()  # номер доби від першої доби з ансамблем
    todo = n >= WARMUP_DAYS
    if days is not None:
        todo &= x["day"].isin(list(days)).to_numpy()
    return x, cols, resid, usable, n, todo


def _boost(x, cols, resid, usable, n, todo, params: dict) -> np.ndarray:
    """Поправка LightGBM для годин `todo`; навчання раз на 7 діб на факті до D-2."""
    add = np.zeros(len(x))
    block = WARMUP_DAYS + (n - WARMUP_DAYS) // REFIT_DAYS * REFIT_DAYS  # доба перенавчання
    for b in np.unique(block[todo]):
        now = todo & (block == b)
        past = usable & (n <= b - KNOWN_LAG_DAYS)
        if not past.any():
            continue
        train = lgb.Dataset(x.loc[past, cols].astype(float), label=resid[past])
        booster = lgb.train(params, train, num_boost_round=N_TREES)
        add[now] = booster.predict(x.loc[now, cols].astype(float))
    return add


def _power(x: pd.DataFrame, add: np.ndarray) -> pd.Series:
    """Ансамбль + поправка вдень, у межах 0…доступна потужність, МВт."""
    return (x["ens"] + np.where(x["daylight"], add, 0.0)).clip(0, 1) * x["cap"]


def correct(
    fc: pd.DataFrame,
    panel: pd.DataFrame,
    members: list[str],
    station_id: str = "royalla",
    days: Collection[date] | None = None,
) -> pd.DataFrame:
    """Скориговані прогнози (D-1 або оновлення, за `fc`): model, day, time, fc (МВт).

    `days` — лише ці доби (None = всі).
    """
    x, cols, resid, usable, n, todo = _setup(fc, panel, members, station_id, days)
    if not todo.any():
        return pd.DataFrame(columns=["model", "day", "time", "fc"])
    hourly = np.zeros(len(x))
    for d in np.unique(n[todo]):
        now = todo & (n == d)
        past = usable & (n <= d - KNOWN_LAG_DAYS) & (n > d - KNOWN_LAG_DAYS - HOURLY_WINDOW_DAYS)
        by_hour = resid[past].groupby(x.loc[past, "hour"]).mean()
        hourly[now] = x.loc[now, "hour"].map(by_hour).fillna(0.0)
    add = {HOURLY: hourly, LGBM: _boost(x, cols, resid, usable, n, todo, LGBM_PARAMS)}
    frames = [
        x.loc[todo, ["day", "time"]].assign(model=m, fc=_power(x, add[m])[todo]) for m in MODELS
    ]
    return pd.concat(frames, ignore_index=True)[["model", "day", "time", "fc"]]


def band(
    fc: pd.DataFrame,
    panel: pd.DataFrame,
    members: list[str],
    station_id: str = "royalla",
    days: Collection[date] | None = None,
) -> pd.DataFrame:
    """Смуга P10–P90 навколо `ens_lgbm`: day, time, p10, p90 (МВт).

    `fc` має містити й рядки `ens_lgbm` (вихід `correct`). Квантилі вчаться окремо, тож інколи
    могли б перетнутися з P50: тоді межу притискаємо до нього.
    """
    x, cols, resid, usable, n, todo = _setup(fc, panel, members, station_id, days)
    if not todo.any():
        return pd.DataFrame(columns=["day", "time", *BAND])
    out = x.loc[todo, ["day", "time"]]
    for name, alpha in BAND.items():
        params = {**LGBM_PARAMS, "objective": "quantile", "alpha": alpha}
        out[name] = _power(x, _boost(x, cols, resid, usable, n, todo, params))[todo]
    mid = fc[fc["model"] == LGBM][["time", "fc"]]
    out = out.merge(mid, on="time", how="inner")
    out["p10"] = out[["p10", "fc"]].min(axis=1)
    out["p90"] = out[["p90", "fc"]].max(axis=1)
    return out[["day", "time", *BAND]]
