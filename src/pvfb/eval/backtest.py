"""Бектест D-1: прогнози NWP → потужність станції → порівняння з фактом SCADA.

Для доби D кожна модель дає прогноз із запуску 12z UTC за D-2 (config.d1_run_utc).
Режим потужності враховується множником доступності (вихід PVWatts лінійний за нею).

Базові прогнози (усе, що відомо о 11:00 AEST D-1):
- `persistence`    — профіль факту за D-2 (остання повна доба);
- `climatology`    — ясне небо × середній індекс ясності генерації за 30 діб до D-2;
- `ensemble`       — середнє основних моделей NWP (без опційних);
- `satellite`      — модель на фактичному супутниковому опроміненні: «стеля» якості моделі
                     станції (це не прогноз, а оцінка похибки самого ланцюжка pvlib).
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from pvfb import config, storage
from pvfb.model import pvmodel
from pvfb.sources import openmeteo

BASELINES = ("persistence", "climatology", "satellite")


def _availability(st: config.Station, days: pd.Series) -> pd.Series:
    cache: dict[date, float] = {}
    for d in days.unique():
        r = st.regime_on(d)
        cache[d] = (
            np.nan
            if r is None or r.exclude
            else (r.availability if r.availability is not None else 1.0)
        )
    return days.map(cache).astype(float)


def market_day(times: pd.Series) -> pd.Series:
    """Ринкова доба AEST для міток кінця години."""
    return (times - pd.Timedelta("1ns")).dt.tz_convert(config.MARKET_TZ).dt.date


def nwp_power(station_id: str = "royalla") -> pd.DataFrame:
    """Потужність за кожною моделлю для діб D (лише запуск D-1): model, day, time, fc."""
    st = config.get_station(station_id)
    p = pvmodel.PlantParams.from_station(st, availability=1.0)
    nwp = storage.read(openmeteo.SOURCE, st.id)
    nwp["day"] = market_day(nwp["time"])
    d1_run = nwp["day"].map({d: pd.Timestamp(config.d1_run_utc(d)) for d in nwp["day"].unique()})
    nwp = nwp[nwp["run"] == d1_run.astype(nwp["run"].dtype)]
    out = []
    for model, g in nwp.groupby("model"):
        g = g.sort_values("time")
        t = pd.DatetimeIndex(g["time"])
        c = {k: pd.Series(g[k].to_numpy(), index=t) for k in openmeteo.VARIABLES.values()}
        sim = pvmodel.simulate(t, c["ghi"], p, c["dni"], c["dhi"], c["temp_air"], c["wind_speed"])
        out.append(
            pd.DataFrame(
                {
                    "model": model,
                    "day": g["day"].to_numpy(),
                    "time": g["time"].to_numpy(),
                    "fc_full": sim.to_numpy(),
                }
            )
        )
    df = pd.concat(out, ignore_index=True)
    df["fc"] = df["fc_full"] * _availability(st, df["day"])
    return df.drop(columns="fc_full")


def baselines(panel: pd.DataFrame, station_id: str = "royalla") -> pd.DataFrame:
    """Базові прогнози на тих самих годинах, що й панель. Колонки: model, day, time, fc."""
    st = config.get_station(station_id)
    p = pvmodel.PlantParams.from_station(st, availability=1.0)
    h = panel.sort_values("time").reset_index(drop=True)
    times = pd.DatetimeIndex(h["time"])
    avail = _availability(st, h["market_day"]).to_numpy()
    cs = pvmodel.simulate_clearsky(times, p).to_numpy() * avail

    # persistence: та сама година за D-2 (48 год тому)
    obs = pd.Series(h["mw"].to_numpy(), index=times)
    persist = obs.reindex(times - pd.Timedelta("48h")).to_numpy()

    # climatology: ясне небо × Σфакт / Σясне небо за 30 діб до D-2 (лише qc_ok світлі години)
    ok = (h["qc_ok"] & h["daylight"]).to_numpy()
    day = pd.Series(h["market_day"].to_numpy())
    daily = pd.DataFrame({"obs": np.where(ok, h["mw"], 0.0), "cs": np.where(ok, cs, 0.0)})
    daily = daily.groupby(day.to_numpy()).sum()
    daily.index = pd.to_datetime(daily.index)
    roll = daily.rolling("30D").sum()
    ratio = (roll["obs"] / roll["cs"].where(roll["cs"] > 0)).clip(0, 1.2)
    ratio.index = ratio.index + pd.Timedelta(days=2)  # останнє відоме значення — за D-2
    ratio = ratio.reindex(pd.to_datetime(day)).to_numpy()
    clim = cs * ratio

    frames = [
        pd.DataFrame({"model": "persistence", "fc": persist}),
        pd.DataFrame({"model": "climatology", "fc": clim}),
    ]
    if "ghi_sat" in h:
        sat_ok = h["ghi_sat"].notna().to_numpy()
        t = pd.Series(h["temp_air"].to_numpy(), index=times)
        w = pd.Series(h["wind_speed"].to_numpy(), index=times)
        sim = pvmodel.simulate(
            times,
            pd.Series(h["ghi_sat"].to_numpy(), index=times),
            p,
            pd.Series(h["dni_sat"].to_numpy(), index=times),
            pd.Series(h["dhi_sat"].to_numpy(), index=times),
            t,
            w,
        ).to_numpy()
        frames.append(
            pd.DataFrame({"model": "satellite", "fc": np.where(sat_ok, sim * avail, np.nan)})
        )
    out = []
    for f in frames:
        f["day"] = h["market_day"].to_numpy()
        f["time"] = h["time"].to_numpy()
        out.append(f)
    return pd.concat(out, ignore_index=True)[["model", "day", "time", "fc"]]


def ensemble(fc: pd.DataFrame, members: list[str]) -> pd.DataFrame:
    """Середнє моделей; година враховується, лише якщо є всі учасники."""
    m = fc[fc["model"].isin(members)].pivot_table(
        index=["day", "time"], columns="model", values="fc"
    )
    m = m.dropna()
    return m.mean(axis=1).rename("fc").reset_index().assign(model="ensemble")


def evaluation_frame(panel: pd.DataFrame, station_id: str = "royalla") -> pd.DataFrame:
    """Усі прогнози + факт + прапорці QC в одній таблиці (довгий формат)."""
    st = config.get_station(station_id)
    fc = nwp_power(station_id)
    main = [m.id for m in config.MODELS.values() if not m.optional]
    fc = pd.concat([fc, ensemble(fc, main), baselines(panel, station_id)], ignore_index=True)
    cols = ["time", "mw", "qc_ok", "daylight", "outage", "regime"]
    df = fc.merge(panel[cols], on="time", how="inner")
    df["cap"] = st.ac_capacity_mw * _availability(st, df["day"])
    return df


def score(df: pd.DataFrame, by: list[str] | str = "model") -> pd.DataFrame:
    """nMAE, nRMSE, nMBE (% від ефективної потужності режиму) і skill щодо persistence."""
    d = df.dropna(subset=["fc", "mw", "cap"])
    err = d["fc"] - d["mw"]
    g = pd.DataFrame({"ae": err.abs(), "se": err**2, "e": err, "cap": d["cap"]}).groupby(
        [d[c] for c in ([by] if isinstance(by, str) else by)]
    )
    out = pd.DataFrame(
        {
            "n_hours": g["ae"].size(),
            "nmae_pct": 100 * g["ae"].mean() / g["cap"].mean(),
            "nrmse_pct": 100 * np.sqrt(g["se"].mean()) / g["cap"].mean(),
            "nmbe_pct": 100 * g["e"].mean() / g["cap"].mean(),
        }
    )
    return out


def daily_energy(df: pd.DataFrame) -> pd.DataFrame:
    """Добова енергія (МВт·год) прогнозу й факту; доба лише з повністю qc_ok світлими годинами."""
    d = df[df["daylight"]].dropna(subset=["fc", "mw"])
    g = d.groupby(["model", "day"])
    out = g.agg(fc=("fc", "sum"), mw=("mw", "sum"), cap=("cap", "first"), ok=("qc_ok", "all"))
    return out.reset_index()


def score_daily(daily: pd.DataFrame) -> pd.DataFrame:
    """nMAE добової енергії: % від середньої фактичної добової енергії."""
    d = daily[daily["ok"]]
    err = d["fc"] - d["mw"]
    g = pd.DataFrame({"ae": err.abs(), "e": err, "mw": d["mw"]}).groupby(d["model"])
    return pd.DataFrame(
        {
            "n_days": g["ae"].size(),
            "daily_nmae_pct": 100 * g["ae"].mean() / g["mw"].mean(),
            "daily_nmbe_pct": 100 * g["e"].mean() / g["mw"].mean(),
        }
    )


def common_hours(df: pd.DataFrame, models: list[str]) -> pd.DataFrame:
    """Лише години, де є прогнози всіх `models` (чесне порівняння на однаковій вибірці)."""
    have = df[df["model"].isin(models)].dropna(subset=["fc"]).groupby("time")["model"].nunique()
    keep = have[have == len(models)].index
    return df[df["time"].isin(keep) & df["model"].isin(models)]


def test_period(start: date = date(2026, 4, 3), end: date | None = None) -> tuple[date, date]:
    end = end or (pd.Timestamp.now(tz=config.MARKET_TZ).date() - timedelta(days=1))
    return start, end


def report(
    panel: pd.DataFrame, start: date, end: date, station_id: str = "royalla"
) -> dict[str, pd.DataFrame]:
    """Головні таблиці для періоду [start, end] на спільних годинах усіх основних моделей."""
    df = evaluation_frame(panel, station_id)
    d = df[(df["day"] >= start) & (df["day"] <= end) & df["daylight"]]
    main = [m.id for m in config.MODELS.values() if not m.optional]
    models = [m for m in [*main, "ensemble", "persistence", "climatology"] if m in set(d["model"])]
    c = common_hours(d, models)
    hourly = score(c[c["qc_ok"]]).join(
        score(c)[["nmae_pct"]].rename(columns={"nmae_pct": "nmae_raw_pct"})
    )
    if "persistence" in hourly.index:
        hourly["skill_vs_persistence"] = (
            1 - hourly["nrmse_pct"] / hourly.loc["persistence", "nrmse_pct"]
        )
    hourly = hourly.sort_values("nmae_pct")
    c = c.assign(month=pd.to_datetime(c["day"]).dt.strftime("%Y-%m"))
    monthly = score(c[c["qc_ok"]], by=["model", "month"])["nmae_pct"].unstack("month")
    return {
        "hourly": hourly,
        "daily": score_daily(daily_energy(c)).sort_values("daily_nmae_pct"),
        "monthly": monthly.reindex(hourly.index),
    }
