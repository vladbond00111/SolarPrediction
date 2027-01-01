"""Бектест D-1: прогнози NWP → потужність станції → порівняння з фактом SCADA.

Для доби D кожна модель дає прогноз із запуску 12z UTC за D-2 (config.d1_run_utc).
Ранкове оновлення (horizon="update") — запуск 12z UTC за D-1, видача о 07:00 AEST у добу D;
його порівнюємо з D-1 лише на годинах після видачі (`update_comparison`).
Режим потужності враховується множником доступності (вихід PVWatts лінійний за нею).

Базові прогнози (усе, що відомо о 11:00 AEST D-1):
- `persistence`    — профіль факту за D-2 (остання повна доба);
- `climatology`    — ясне небо × середній індекс ясності генерації за 30 діб до D-2;
- `ensemble`       — середнє основних моделей NWP (без опційних);
- `ens_hourly`, `ens_lgbm` — ансамбль зі статистичною корекцією (model/correction.py);
- `satellite`      — модель на фактичному супутниковому опроміненні: «стеля» якості моделі
                     станції (це не прогноз, а оцінка похибки самого ланцюжка pvlib).
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from pvfb import config, storage
from pvfb.model import correction, pvmodel
from pvfb.sources import openmeteo

BASELINES = ("persistence", "climatology", "satellite")
MAIN_MODELS = [m.id for m in config.MODELS.values() if not m.optional]  # члени ансамблю
# Open-Meteo зрідка не має запуску однієї з моделей (≈ 1 з 25 діб) — тоді середнє решти.
# На рейтинг це не впливає: метрики рахуємо на годинах, де є всі моделі.
ENSEMBLE_MAX_MISSING = 1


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


def select_runs(nwp: pd.DataFrame, horizon: str = "d1") -> pd.DataFrame:
    """Для кожної години лишити тільки запуск, який правило `horizon` призначає її добі."""
    nwp = nwp.assign(day=market_day(nwp["time"]))
    runs = {d: pd.Timestamp(config.run_for(d, horizon)) for d in nwp["day"].unique()}
    want = nwp["day"].map(runs).astype(nwp["run"].dtype)
    return nwp[nwp["run"] == want]


def nwp_power(station_id: str = "royalla", horizon: str = "d1") -> pd.DataFrame:
    """Потужність за кожною моделлю для діб D (запуск за правилом `horizon`): model, day, time, fc.

    horizon="d1"     — запуск 12z UTC за D-2 (видача 11:00 AEST D-1);
    horizon="early"  — запуск 06z UTC за D-1 (лише для уточнення протягом доби, eval/intraday.py);
    horizon="update" — запуск 12z UTC за D-1 (ранкове оновлення 07:00 AEST у добу D).
    """
    st = config.get_station(station_id)
    p = pvmodel.PlantParams.from_station(st, availability=1.0)
    nwp = select_runs(storage.read(openmeteo.SOURCE, st.id), horizon)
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


def ensemble(fc: pd.DataFrame, members: list[str], max_missing: int = 0) -> pd.DataFrame:
    """Середнє моделей; година враховується, якщо бракує не більше `max_missing` учасників."""
    m = fc[fc["model"].isin(members)].pivot_table(
        index=["day", "time"], columns="model", values="fc"
    )
    m = m.reindex(columns=members)
    m = m[m.notna().sum(axis=1) >= len(members) - max_missing]
    return m.mean(axis=1).rename("fc").reset_index().assign(model="ensemble")


def nwp_forecasts(station_id: str = "royalla", horizon: str = "d1") -> pd.DataFrame:
    """Усі моделі NWP + ансамбль основних для правила `horizon`: model, day, time, fc."""
    fc = nwp_power(station_id, horizon)
    ens = ensemble(fc, MAIN_MODELS, ENSEMBLE_MAX_MISSING)
    return pd.concat([fc, ens], ignore_index=True)


def with_correction(
    fc: pd.DataFrame, panel: pd.DataFrame, station_id: str = "royalla", days=None
) -> pd.DataFrame:
    """Прогнози одного горизонту + скоригований ансамбль (`days` — корекція лише для цих діб).

    D-1 і ранкове оновлення коригуємо окремо: кожне вчиться на власних минулих похибках.
    """
    cor = correction.correct(fc, panel, MAIN_MODELS, station_id, days)
    return pd.concat([fc, cor], ignore_index=True) if len(cor) else fc


def after_update_issue(fc: pd.DataFrame) -> pd.Series:
    """Маска годин, що починаються не раніше видачі оновлення (07:00 AEST своєї доби)."""
    issue = {d: pd.Timestamp(config.update_issue_utc(d)) for d in fc["day"].unique()}
    return fc["time"] - pd.Timedelta("1h") >= fc["day"].map(issue).astype(fc["time"].dtype)


def evaluation_frame(
    panel: pd.DataFrame, station_id: str = "royalla", fc: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Усі прогнози D-1 + факт + прапорці QC в одній таблиці (довгий формат)."""
    st = config.get_station(station_id)
    fc = with_correction(nwp_forecasts(station_id), panel, station_id) if fc is None else fc
    fc = pd.concat([fc, baselines(panel, station_id)], ignore_index=True)
    cols = ["time", "mw", "qc_ok", "daylight", "outage", "regime"]
    df = fc.merge(panel[cols], on="time", how="inner")
    df["cap"] = st.ac_capacity_mw * _availability(st, df["day"])
    return df


def score(df: pd.DataFrame, by: list[str] | str = "model") -> pd.DataFrame:
    """nMAE, nRMSE, nMBE (% ефективної потужності режиму) і WAPE (% фактичної енергії)."""
    d = df.dropna(subset=["fc", "mw", "cap"])
    err = d["fc"] - d["mw"]
    g = pd.DataFrame(
        {"ae": err.abs(), "se": err**2, "e": err, "cap": d["cap"], "mw": d["mw"]}
    ).groupby([d[c] for c in ([by] if isinstance(by, str) else by)])
    out = pd.DataFrame(
        {
            "n_hours": g["ae"].size(),
            "nmae_pct": 100 * g["ae"].mean() / g["cap"].mean(),
            "nrmse_pct": 100 * np.sqrt(g["se"].mean()) / g["cap"].mean(),
            "nmbe_pct": 100 * g["e"].mean() / g["cap"].mean(),
            "wape_pct": 100 * g["ae"].sum() / g["mw"].sum(),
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
    models = [
        m for m in [*MAIN_MODELS, "ensemble", "persistence", "climatology"] if m in set(d["model"])
    ]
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
        **{f"correction: {k}": v for k, v in correction_comparison(df, start, end).items()},
    }


def correction_comparison(ev: pd.DataFrame, start: date, end: date) -> dict[str, pd.DataFrame]:
    """Ансамбль проти скоригованого на однакових годинах (після розгону корекції).

    Потребує лише ансамблю й корекції, тому годин більше, ніж у рейтингу дашборда, де мають
    бути всі моделі. `gain_lo/hi` — 95 % інтервал зменшення nMAE щодо
    ансамблю, в. п. (бутстреп цілими добами, бо похибки годин однієї доби залежні).
    """
    models = ["ensemble", *correction.MODELS]
    d = ev[(ev["day"] >= start) & (ev["day"] <= end) & ev["daylight"]]
    c = common_hours(d, models)
    ok = c[c["qc_ok"]].dropna(subset=["mw", "cap"])
    if ok.empty:
        return {"models": pd.DataFrame(), "monthly": pd.DataFrame()}
    table = score(ok).join(score_daily(daily_energy(c))).reindex(models)
    base = table.loc["ensemble", "nmae_pct"]
    table["gain_pct"] = 100 * (1 - table["nmae_pct"] / base)

    ae = (ok["fc"] - ok["mw"]).abs().groupby([ok["day"], ok["model"]]).sum().unstack("model")
    cap = ok[ok["model"] == "ensemble"].groupby("day")["cap"].sum().reindex(ae.index).to_numpy()
    pick = np.random.default_rng(0).integers(0, len(ae), (2000, len(ae)))
    for m in correction.MODELS:
        diff = (ae["ensemble"] - ae[m]).to_numpy()
        boot = 100 * diff[pick].sum(axis=1) / cap[pick].sum(axis=1)
        table.loc[m, ["gain_lo", "gain_hi"]] = np.percentile(boot, [2.5, 97.5])
    ok = ok.assign(month=pd.to_datetime(ok["day"]).dt.strftime("%Y-%m"))
    monthly = score(ok, by=["model", "month"])["nmae_pct"].unstack("month").reindex(models)
    table["start"], table["end"] = ok["day"].min(), ok["day"].max()
    return {"models": table, "monthly": monthly}


def band_comparison(
    band: pd.DataFrame,
    ev: pd.DataFrame,
    panel: pd.DataFrame,
    start: date,
    end: date,
    day_type: pd.Series,
) -> dict[str, pd.DataFrame]:
    """Чи чесна смуга P10–P90: частка годин із фактом усередині (ціль 80 %) і її ширина.

    `reliability` — середня |похибка| P50 у третинах годин за шириною смуги (Сонце вище 20°,
    інакше «вузькими» були б просто світанки): добра смуга широка там, де прогноз помиляється.
    """
    d = ev[(ev["model"] == correction.LGBM) & ev["day"].between(start, end)]
    d = d[d["daylight"] & d["qc_ok"]].dropna(subset=["fc", "mw", "cap"])
    d = d.merge(band[["time", *correction.BAND]], on="time")
    d = d.merge(panel[["time", "elev_mid"]], on="time")
    if d.empty:
        return {k: pd.DataFrame() for k in ("total", "monthly", "by_type", "reliability")}
    d["inside"] = 100.0 * d["mw"].between(d["p10"], d["p90"])
    d["below"] = 100.0 * (d["mw"] < d["p10"])
    d["above"] = 100.0 * (d["mw"] > d["p90"])
    d["width"] = 100 * (d["p90"] - d["p10"]) / d["cap"]
    d["abs_err"] = 100 * (d["fc"] - d["mw"]).abs() / d["cap"]
    d["month"] = pd.to_datetime(d["day"]).dt.strftime("%Y-%m")

    d["day_type"] = d["day"].map(day_type)

    def table(by) -> pd.DataFrame:
        g = d.groupby(by)
        t = g[["inside", "below", "above", "width"]].mean()
        return t.assign(n_hours=g.size(), n_days=g["day"].nunique())

    high = d[d["elev_mid"] > 20]
    third = pd.qcut(high["width"].rank(method="first"), 3, labels=["narrow", "medium", "wide"])
    rel = high.groupby(third, observed=True)[["width", "abs_err"]].mean()
    total = table(lambda _: "all").assign(start=d["day"].min(), end=d["day"].max())
    return {
        "total": total,
        "monthly": table("month"),
        "by_type": table("day_type"),
        "reliability": rel,
    }


def update_comparison(
    panel: pd.DataFrame,
    start: date,
    end: date,
    station_id: str = "royalla",
    d1: pd.DataFrame | None = None,
    update: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """D-1 проти ранкового оновлення на однакових годинах.

    Години: починаються не раніше видачі оновлення (07:00 AEST), світлі, без аварій, і для
    кожної є обидва прогнози всіх основних моделей та ансамблю. Повертає таблицю по моделях
    (nMAE/nRMSE/nMBE обох горизонтів і виграш оновлення, %) та nMAE ансамблю по місяцях.
    Якщо є корекція, таблиця моделей — на спільних годинах після її розгону (`start`/`end`),
    а місяці — на всьому періоді.
    """
    st = config.get_station(station_id)
    if d1 is None:
        d1 = with_correction(nwp_forecasts(station_id, "d1"), panel, station_id)
    if update is None:
        update = with_correction(nwp_forecasts(station_id, "update"), panel, station_id)
    base = [*MAIN_MODELS, "ensemble"]
    both = set(d1["model"]) & set(update["model"])
    models = [*base, *(m for m in correction.MODELS if m in both)]
    fc = pd.concat([d1.assign(horizon="d1"), update.assign(horizon="update")], ignore_index=True)
    fc = fc[fc["model"].isin(models) & (fc["day"] >= start) & (fc["day"] <= end)]
    fc = fc[after_update_issue(fc)]

    df = fc.merge(panel[["time", "mw", "qc_ok", "daylight"]], on="time", how="inner")
    df = df[df["qc_ok"] & df["daylight"]].dropna(subset=["fc", "mw"])
    df["cap"] = st.ac_capacity_mw * _availability(st, df["day"])

    def common(ids: list[str]) -> pd.DataFrame:
        x = df[df["model"].isin(ids)]
        have = (x["model"] + "|" + x["horizon"]).groupby(x["time"]).nunique()
        return x[x["time"].isin(have[have == 2 * len(ids)].index)]

    table = common(models)
    s = score(table, by=["model", "horizon"])
    wide = s[["nmae_pct", "nrmse_pct", "nmbe_pct"]].unstack("horizon")
    wide.columns = [f"{m}_{h}" for m, h in wide.columns]
    wide["n_hours"] = s["n_hours"].groupby("model").first()
    wide["gain_pct"] = 100 * (1 - wide["nmae_pct_update"] / wide["nmae_pct_d1"])
    wide["start"], wide["end"] = table["day"].min(), table["day"].max()
    ens = common(base)
    ens = ens[ens["model"] == "ensemble"]
    ens = ens.assign(month=pd.to_datetime(ens["day"]).dt.strftime("%Y-%m"))
    monthly = score(ens, by=["horizon", "month"])["nmae_pct"].unstack("month")
    return {"models": wide.sort_values("nmae_pct_update"), "ensemble_monthly": monthly}


STOP_ROLL_DAYS = 60


def stop_adjustment(
    ev: pd.DataFrame, calib: tuple[date, date], test: tuple[date, date], model: str = "ensemble"
) -> dict:
    """Етап 7.4: чи варто множити прогноз на (1 − L), де L — частка енергії, втраченої на зупинки.

    Варіанти: `raw` — без поправки; `fixed` — L з калібрування (режим B до тесту);
    `rolling` — L за останні 60 діб, відомих на момент видачі (дані до D-2).
    L = Σ моделі на супутнику в аварійні години / Σ за всі світлі години.
    Перевірка на тесті — на всіх повних світлих годинах, включно з аваріями (як у реальності).
    `ev` має містити прапорці панелі excluded / incomplete / stuck.
    """
    base = ev[ev["daylight"] & ~ev["excluded"] & ~ev["incomplete"] & ~ev["stuck"]]
    base = base[base["cap"].notna()]
    sat = base[base["model"] == "satellite"].dropna(subset=["fc"])
    lost = sat["fc"].where(sat["outage"], 0.0)
    daily = pd.DataFrame({"lost": lost, "all": sat["fc"]}).groupby(pd.to_datetime(sat["day"])).sum()
    cal = daily[(daily.index >= pd.Timestamp(calib[0])) & (daily.index <= pd.Timestamp(calib[1]))]
    fixed = float(cal["lost"].sum() / cal["all"].sum())
    roll = daily.rolling(f"{STOP_ROLL_DAYS}D").sum()
    rolling = (roll["lost"] / roll["all"]).shift(2, freq="D")  # на D-1 відомо до D-2

    t = base[(base["model"] == model) & base["day"].between(*test)].dropna(subset=["fc", "mw"])
    full = t.groupby("day")["time"].size()
    want = base[base["day"].between(*test)].drop_duplicates("time").groupby("day").size()
    days = full[full == want.reindex(full.index)].index
    t = t[t["day"].isin(days)]
    k_roll = 1 - pd.to_datetime(t["day"]).map(rolling).fillna(0).to_numpy()
    rows = {}
    for name, k in (("raw", 1.0), ("fixed", 1.0 - fixed), ("rolling", k_roll)):
        x = t.assign(fc=t["fc"] * k)
        hourly = score(x).iloc[0]
        d = x.groupby("day").agg(fc=("fc", "sum"), mw=("mw", "sum"))
        err = d["fc"] - d["mw"]
        rows[name] = {
            "hourly_nmae": hourly["nmae_pct"],
            "hourly_nmbe": hourly["nmbe_pct"],
            "daily_nmae": 100 * err.abs().mean() / d["mw"].mean(),
            "daily_nmbe": 100 * err.mean() / d["mw"].mean(),
        }
    test_loss = daily[
        (daily.index >= pd.Timestamp(test[0])) & (daily.index <= pd.Timestamp(test[1]))
    ]
    return {
        "loss_fixed": fixed,
        "loss_test": float(test_loss["lost"].sum() / test_loss["all"].sum()),
        "n_days": len(days),
        "n_hours": len(t),
        "table": pd.DataFrame(rows),
    }
