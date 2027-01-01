"""Експорт агрегатів для дашборда: dashboard/public/data/*.json.

Час у JSON — **«настінний» AEST у мілісекундах як UTC** (t_utc + 10 год). Дашборд малює
вісь з `useUTC: true`, тож годинник на графіках — ринковий AEST, незалежно від поясу глядача.

Файли:
- meta.json      — станція, режими, моделі, свіжість даних, атрибуція;
- live.json      — SCADA 5 хв за 3 доби + прогнози на вчора/сьогодні/завтра (щогодини)
                   і ранкові оновлення на вчора/сьогодні;
- metrics.json   — рейтинг моделей, добова енергія, «модель × місяць», «година × місяць»,
                   D-1 проти ранкового оновлення, корекція ансамблю, розклад похибки,
                   точність за типом дня;
- regimes.json   — щоденний індекс доступності, аварійні години, знайдені стрибки;
- outages.json   — події зупинок (5 хв, з підтвердженням обліком AEMO) і підсумок за режимами;
- days/YYYY-MM.json — для кожної доби: факт, QC, прогнози всіх моделей і оновлення, похибки.

Ранкове оновлення в JSON має значення лише для годин після його видачі (07:00 AEST).
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from pvfb import config, storage
from pvfb.eval import backtest, decompose, intraday, outages, panel, qc
from pvfb.model import correction, pvmodel, regimes
from pvfb.pipeline.intraday import SOURCE as INTRADAY_SOURCE
from pvfb.sources import aemo, bom, cams, meter, openmeteo, reanalysis, satellite

log = logging.getLogger(__name__)

OUT_DIR = config.ROOT / "dashboard" / "public" / "data"
AEST_SHIFT = pd.Timedelta(hours=10)
TEST_START = date(2026, 4, 3)
BASELINE_LABELS = {
    "ensemble": "Ансамбль (середнє 7 моделей)",  # або 6, якщо запуску однієї немає
    "ens_lgbm": "Ансамбль + LightGBM",
    "ens_hourly": "Ансамбль + поправка за годиною",
    "persistence": "Persistence (факт D-2)",
    "climatology": "Кліматологія 30 діб",
    "satellite": "Модель на супутнику (не прогноз)",
}
ATTRIBUTION = [
    {"name": "AEMO", "text": "Source: AEMO (NEMWeb, MMSDM)", "url": "https://www.aemo.com.au"},
    {
        "name": "Open-Meteo",
        "text": "Weather data by Open-Meteo.com (CC BY 4.0)",
        "url": "https://open-meteo.com",
    },
    {
        "name": "BoM",
        "text": "© Bureau of Meteorology (CC BY 4.0)",
        "url": "https://www.bom.gov.au",
    },
    {
        "name": "Copernicus",
        "text": "Contains modified Copernicus Climate Change Service information (ERA5); "
        "Copernicus Atmosphere Monitoring Service information (CAMS)",
        "url": "https://atmosphere.copernicus.eu",
    },
    {
        "name": "OpenStreetMap",
        "text": "© OpenStreetMap contributors (ODbL) — геометрія рядів",
        "url": "https://www.openstreetmap.org/copyright",
    },
]


# --- допоміжне ---------------------------------------------------------------------


def _ms(times) -> list[int]:
    """UTC → «настінний» AEST у мс (для осі ECharts з useUTC)."""
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True)) + AEST_SHIFT
    return (t.as_unit("ms").asi8).tolist()


def _num(x, nd: int = 3):
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, nd)


def _nums(values, nd: int = 3) -> list:
    return [_num(v, nd) for v in values]


def _energy(mw: pd.Series) -> float | None:
    """Сума годинних МВт (МВт·год); без жодного значення — None, а не 0 (запуску NWP ще немає)."""
    return _num(mw.sum(min_count=1), 1)


def _write(name: str, obj, out_dir: Path) -> None:
    path = out_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
        encoding="utf-8",
    )
    tmp.replace(path)


def _model_list() -> list[dict]:
    models = [
        {"id": m.id, "label": m.label, "kind": "nwp", "optional": m.optional}
        for m in config.MODELS.values()
    ]
    models += [
        {"id": k, "label": v, "kind": _kind(k), "optional": False}
        for k, v in BASELINE_LABELS.items()
    ]
    return models


def _kind(model_id: str) -> str:
    if model_id in config.MODELS:
        return "nwp"
    if model_id in correction.MODELS:
        return "corrected"
    return "ensemble" if model_id == "ensemble" else "baseline"


def _label(model_id: str) -> str:
    m = config.MODELS.get(model_id)
    return m.label if m else BASELINE_LABELS.get(model_id, model_id)


# --- файли -------------------------------------------------------------------------------


def meta(st: config.Station, p: pvmodel.PlantParams) -> dict:
    def last(source: str, col: str = "time"):
        ts = storage.last_time(source, st.id, time_col=col)
        return ts.isoformat() if ts is not None else None

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "station": {
            "id": st.id,
            "name": st.name,
            "duid": st.duid,
            "region": st.nem_region,
            "lat": st.lat,
            "lon": st.lon,
            "ac_mw": st.ac_capacity_mw,
            "dc_mwp": st.dc_capacity_mwp,
            "tilt_deg": p.tilt_deg,
            "azimuth_deg": p.azimuth_deg,
            "gcr": st.gcr,
            "dc_loss": p.dc_loss,
            "shade_factor": p.shade_factor,
        },
        "regimes": [
            {
                "name": r.name,
                "start": r.start.isoformat(),
                "end": r.end.isoformat() if r.end else None,
                "exclude": r.exclude,
                "availability": r.availability,
            }
            for r in st.regimes
        ],
        "models": _model_list(),
        "test_period": {"start": TEST_START.isoformat()},
        "d1_rule": {
            "issue_local": config.ISSUE_TIME_LOCAL.strftime("%H:%M"),
            "run": f"{config.D1_RUN_HOUR_UTC:02d}z UTC за D-2",
        },
        "update_rule": {
            "issue_local": config.UPDATE_ISSUE_LOCAL.strftime("%H:%M"),
            "run": f"{config.D1_RUN_HOUR_UTC:02d}z UTC за D-1",
        },
        "freshness": {
            "scada": last(aemo.SOURCE),
            "nwp_run": last(openmeteo.SOURCE, "run"),
            "satellite": last(satellite.SOURCE),
            "cams": last(cams.SOURCE),
            "reanalysis": last(reanalysis.SOURCE),
            "meter": last(meter.SOURCE),
            "bom": last(bom.SOURCE),
        },
        "attribution": ATTRIBUTION,
    }


def _series(fc: pd.DataFrame) -> dict[str, dict]:
    out = {}
    for model, g in fc.groupby("model"):
        g = g.sort_values("time")
        out[model] = {"t": _ms(g["time"]), "mw": _nums(g["fc"])}
    return out


def live(
    st: config.Station,
    fc: pd.DataFrame,
    upd: pd.DataFrame | None = None,
    now: datetime | None = None,
    band: pd.DataFrame | None = None,
    journal: pd.DataFrame | None = None,
) -> dict:
    """Остання SCADA (5 хв) + прогнози на вчора/сьогодні/завтра (година, кінець інтервалу).

    `upd` — ранкові оновлення; беремо ті, що вже видані (після 07:00 AEST своєї доби).
    """
    now = now or datetime.now(UTC)
    today = now.astimezone(config.MARKET_TZ).date()
    days = [today - timedelta(days=1), today, today + timedelta(days=1)]
    start, _ = config.target_window_utc(days[0])
    _, end = config.target_window_utc(days[-1])

    s = storage.read(aemo.SOURCE, st.id, start=start, end=end + timedelta(minutes=5))
    hourly = aemo.to_hourly(s) if not s.empty else pd.DataFrame(columns=["time", "mw", "n"])

    f = fc[fc["day"].isin(days)]
    forecasts = _series(f)
    updates = {}
    if upd is not None and not upd.empty:
        u = upd[upd["day"].isin(days[:2]) & backtest.after_update_issue(upd)]
        issued = u["day"].map({d: pd.Timestamp(config.update_issue_utc(d)) for d in days[:2]})
        updates = _series(u[issued.astype(u["time"].dtype) <= pd.Timestamp(now)])

    band_series = None
    if band is not None and not band.empty:
        b = band[band["day"].isin(days)].sort_values("time")
        band_series = {"t": _ms(b["time"]), "p10": _nums(b["p10"]), "p90": _nums(b["p90"])}

    # енергія: сьогодні до останньої повної години та завтра цілком (МВт·год)
    last_full = hourly.loc[hourly["n"] >= 11, "time"].max() if not hourly.empty else None
    t0, t1 = config.target_window_utc(today)
    energy = {"today_actual": None, "today_fc_to_now": {}, "today_fc": {}, "tomorrow_fc": {}}
    if last_full is not None and last_full > pd.Timestamp(t0):
        h = hourly[(hourly["time"] > pd.Timestamp(t0)) & (hourly["time"] <= last_full)]
        energy["today_actual"] = _num(h["mw"].sum(), 1)
        energy["actual_until"] = _ms([last_full])[0]
    for model, g in f.groupby("model"):
        td = g[g["day"] == today]
        energy["today_fc"][model] = _energy(td["fc"])
        if last_full is not None:
            energy["today_fc_to_now"][model] = _energy(td.loc[td["time"] <= last_full, "fc"])
        energy["tomorrow_fc"][model] = _energy(g.loc[g["day"] == days[-1], "fc"])

    obs = storage.read(bom.SOURCE, st.id)
    weather = []
    if not obs.empty:
        latest = obs.sort_values("time").groupby("bom_id").tail(1)
        for r in latest.itertuples(index=False):
            weather.append(
                {
                    "station": r.name,
                    "t": _ms([r.time])[0],
                    "air_temp_c": _num(r.air_temp_c, 1),
                    "cloud_oktas": _num(r.cloud_oktas, 0),
                    "wind_kmh": _num(r.wind_kmh, 0),
                }
            )

    regime = st.regime_on(today)
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "days": [d.isoformat() for d in days],
        "capacity_mw": st.ac_capacity_mw * (regime.availability or 1.0) if regime else None,
        "scada": {"t": _ms(s["time"]), "mw": _nums(s["mw"])},
        "scada_hourly": {
            "t": _ms(hourly["time"]),
            "mw": _nums(hourly["mw"]),
            "n": hourly["n"].astype(int).tolist(),
        },
        "forecasts": forecasts,
        "forecasts_update": updates,
        "band": band_series,
        "intraday": intraday_live(journal, f, days),
        "energy": energy,
        "weather": weather,
    }


def intraday_live(journal: pd.DataFrame | None, fc: pd.DataFrame, days: list[date]) -> dict | None:
    """Етап 9: чинні уточнення на ці доби (з журналу видач) і добова енергія разом із ними."""
    if journal is None or journal.empty:
        return None
    e = intraday.effective(journal)
    e = e.assign(day=backtest.market_day(e["time"]))
    e = e[e["day"].isin(days)]
    if e.empty:
        return None
    # години без уточнення лишаються за D-1
    d1 = fc[fc["model"] == correction.LGBM].set_index("time")
    best = e.set_index("time")["fc"].reindex(d1.index).fillna(d1["fc"])
    return {
        "t": _ms(e["time"]),
        "d1": _nums(e["d1"]),
        "mw": _nums(e["fc"]),
        "p10": _nums(e["p10"]),
        "p90": _nums(e["p90"]),
        "issued": _ms(e["issued_at"]),
        "energy": {d.isoformat(): _energy(best[d1["day"] == d]) for d in days},
    }


def intraday_json(
    replay: pd.DataFrame, journal: pd.DataFrame, h: pd.DataFrame, end: date
) -> dict | None:
    """Етап 9: D-1 проти уточнення — бектест і живі видачі."""
    cmp = intraday.comparison(h, TEST_START, end, fc=replay)
    if not cmp:
        return None
    t = cmp["total"].iloc[0]
    live_q = intraday.journal_quality(journal, replay, h, end)
    if live_q:
        live_q = {
            **live_q,
            "start": live_q["start"].isoformat(),
            "end": live_q["end"].isoformat(),
            "d1": _num(live_q["d1"], 2),
            "fc": _num(live_q["fc"], 2),
        }
    return {
        "period": {"start": t["start"].isoformat(), "end": t["end"].isoformat()},
        "n_hours": int(t["n_hours"]),
        "d1": _num(t["d1_nmae"], 2),
        "fc": _num(t["fc_nmae"], 2),
        "gain_ci": [_num(t["gain_lo"], 2), _num(t["gain_hi"], 2)],
        "inside": _num(t["inside"], 1),
        "width": _num(t["width"], 1),
        "hours": [
            {"label": k, "d1": _num(r.d1_nmae, 2), "fc": _num(r.fc_nmae, 2), "n": int(r.n_hours)}
            for k, r in cmp["by hour"].iterrows()
        ],
        "live": live_q,
    }


def update_json(cmp: dict[str, pd.DataFrame]) -> dict:
    m, mon = cmp["models"], cmp["ensemble_monthly"]
    return {
        "issue_local": config.UPDATE_ISSUE_LOCAL.strftime("%H:%M"),
        "common_hours": int(m["n_hours"].iloc[0]) if len(m) else 0,
        "period": {"start": m["start"].iloc[0].isoformat(), "end": m["end"].iloc[0].isoformat()}
        if len(m)
        else None,
        "rows": [
            {
                "model": k,
                "label": _label(k),
                "kind": _kind(k),
                "nmae_d1": _num(r.nmae_pct_d1, 2),
                "nmae_update": _num(r.nmae_pct_update, 2),
                "nrmse_d1": _num(r.nrmse_pct_d1, 2),
                "nrmse_update": _num(r.nrmse_pct_update, 2),
                "nmbe_d1": _num(r.nmbe_pct_d1, 2),
                "nmbe_update": _num(r.nmbe_pct_update, 2),
                "gain": _num(r.gain_pct, 1),
            }
            for k, r in m.iterrows()
        ],
        "monthly": {
            "months": list(mon.columns),
            "d1": _nums(mon.loc["d1"], 2),
            "update": _nums(mon.loc["update"], 2),
        },
    }


def correction_json(ev: pd.DataFrame, end: date) -> dict | None:
    """Етап 7.3: ансамбль проти поправки за годиною й LightGBM на однакових годинах."""
    cmp = backtest.correction_comparison(ev, TEST_START, end)
    m, mon = cmp["models"], cmp["monthly"]
    if m.empty:
        return None
    first = m.iloc[0]
    return {
        "period": {"start": first["start"].isoformat(), "end": first["end"].isoformat()},
        "n_hours": int(first["n_hours"]),
        "window_days": correction.HOURLY_WINDOW_DAYS,
        "warmup_days": correction.WARMUP_DAYS,
        "refit_days": correction.REFIT_DAYS,
        "rows": [
            {
                "model": k,
                "label": _label(k),
                "kind": _kind(k),
                "nmae": _num(r.nmae_pct, 2),
                "wape": _num(r.wape_pct, 1),
                "nrmse": _num(r.nrmse_pct, 2),
                "nmbe": _num(r.nmbe_pct, 2),
                "daily_nmae": _num(r.daily_nmae_pct, 2),
                "gain": _num(r.gain_pct, 1),
                "gain_ci": [_num(r.gain_lo, 2), _num(r.gain_hi, 2)],
            }
            for k, r in m.iterrows()
        ],
        "monthly": {
            "months": list(mon.columns),
            "rows": [
                {"model": k, "label": _label(k), "nmae": _nums(mon.loc[k], 2)} for k in mon.index
            ],
        },
    }


def band_json(band: pd.DataFrame, ev: pd.DataFrame, h: pd.DataFrame, end: date) -> dict | None:
    """Етап 7.10: покриття смуги P10–P90 і зв'язок її ширини з похибкою."""
    types = decompose.day_types(h)["day_type"]
    cmp = backtest.band_comparison(band, ev, h, TEST_START, end, types)
    if cmp["total"].empty:
        return None
    t = cmp["total"].iloc[0]
    return {
        "period": {"start": t["start"].isoformat(), "end": t["end"].isoformat()},
        "n_hours": int(t["n_hours"]),
        "target": 80,
        "inside": _num(t["inside"], 1),
        "below": _num(t["below"], 1),
        "above": _num(t["above"], 1),
        "width": _num(t["width"], 1),
        "monthly": [
            {
                "month": k,
                "inside": _num(r.inside, 1),
                "width": _num(r.width, 1),
                "n_days": int(r.n_days),
            }
            for k, r in cmp["monthly"].iterrows()
        ],
        "by_type": [
            {
                "key": key,
                "label": label,
                "inside": _num(cmp["by_type"].loc[key, "inside"], 1),
                "width": _num(cmp["by_type"].loc[key, "width"], 1),
                "n_days": int(cmp["by_type"].loc[key, "n_days"]),
            }
            for key, label, _ in decompose.DAY_TYPES
            if key in cmp["by_type"].index
        ],
        "reliability": [
            {"key": k, "width": _num(r.width, 1), "abs_err": _num(r.abs_err, 1)}
            for k, r in cmp["reliability"].iterrows()
        ],
    }


def decomposition_json(ev: pd.DataFrame, h: pd.DataFrame, end: date) -> dict | None:
    """Етапи 7.1–7.2: погода проти моделі станції й точність за типом дня (тест, є супутник)."""
    d = ev[(ev["day"] >= TEST_START) & (ev["day"] <= end)]
    models = [*backtest.MAIN_MODELS, "ensemble"]
    comp = decompose.components(d, h, models)
    if comp.empty:
        return None

    def row(r) -> dict:
        return {
            "n_hours": int(r.n_hours),
            "n_days": int(r.n_days),
            "total": _num(r.nmae_total, 2),
            "weather": _num(r.nmae_weather, 2),
            "station": _num(r.nmae_station, 2),
            "nmbe_weather": _num(r.nmbe_weather, 2),
            "nmbe_station": _num(r.nmbe_station, 2),
            "weather_share": _num(r.weather_share, 1),
        }

    ens = comp[comp["model"] == "ensemble"]
    groups = [
        {
            "key": "all",
            "label": "Усі дні",
            **row(decompose.summarize(ens.assign(g=0), ["g"]).iloc[0]),
        }
    ]
    by_type = decompose.summarize(ens.dropna(subset=["day_type"]), ["day_type"])
    for key, label, _ in decompose.DAY_TYPES:
        if key in by_type.index:
            groups.append({"key": key, "label": label, **row(by_type.loc[key])})
    per_model = decompose.summarize(comp, ["model"]).sort_values("nmae_total")

    # точність усіх прогнозів за типом дня: спільні години з відомим типом дня
    types = decompose.day_types(h)["day_type"]
    t = d[d["daylight"] & d["qc_ok"]].assign(day_type=lambda x: x["day"].map(types))
    t = t.dropna(subset=["day_type"])
    ranked = [*models, "persistence", "climatology"]
    t = backtest.common_hours(t, [*ranked, "satellite"])
    t = t[t["model"].isin(ranked)]
    mat = backtest.score(t, by=["model", "day_type"])["nmae_pct"].unstack("day_type")
    keys = [k for k, _, _ in decompose.DAY_TYPES if k in mat.columns]
    mat = mat.reindex(index=[m for m in ranked if m in mat.index], columns=keys)
    n_days = t.groupby("day_type")["day"].nunique()
    return {
        "period": {"start": comp["day"].min().isoformat(), "end": comp["day"].max().isoformat()},
        "thresholds": {k: lo for k, _, lo in decompose.DAY_TYPES},
        "groups": groups,
        "models": [
            {"model": m, "label": _label(m), "kind": _kind(m), **row(r)}
            for m, r in per_model.iterrows()
        ],
        "type_matrix": {
            "types": [
                {"key": k, "label": decompose.LABELS[k], "n_days": int(n_days.get(k, 0))}
                for k in keys
            ],
            "rows": [
                {"model": m, "label": _label(m), "kind": _kind(m), "nmae": _nums(mat.loc[m], 2)}
                for m in mat.index
            ],
        },
    }


def stops_json(ev: pd.DataFrame, h: pd.DataFrame, end: date) -> dict:
    """Етап 7.4: поправка на зупинки в прогнозі ансамблю (калібрування — режим B до тесту)."""
    st_b = next(r for r in config.get_station("royalla").regimes if r.name == "B")
    flags = h[["time", "excluded", "incomplete", "stuck"]]
    r = backtest.stop_adjustment(
        ev.merge(flags, on="time"), (st_b.start, TEST_START - timedelta(days=1)), (TEST_START, end)
    )
    return {
        "loss_fixed": _num(100 * r["loss_fixed"], 1),
        "loss_test": _num(100 * r["loss_test"], 1),
        "roll_days": backtest.STOP_ROLL_DAYS,
        "n_days": r["n_days"],
        "rows": {k: {m: _num(v, 2) for m, v in col.items()} for k, col in r["table"].items()},
    }


def metrics(
    ev: pd.DataFrame,
    end: date,
    cmp: dict[str, pd.DataFrame] | None = None,
    h: pd.DataFrame | None = None,
    band: pd.DataFrame | None = None,
) -> dict:
    d = ev[(ev["day"] >= TEST_START) & (ev["day"] <= end) & ev["daylight"]]
    models = [*backtest.MAIN_MODELS, "ensemble", "persistence", "climatology"]
    c = backtest.common_hours(d, models)
    # рейтинг — разом із корекцією, тож на спільних годинах після її розгону (60 діб);
    # решта розрізів (місяці, теплові карти) — на всьому тестовому періоді
    corrected = [m for m in correction.MODELS if m in set(d["model"])]
    rk = backtest.common_hours(d, [*models, *corrected])
    rk_ok = rk[rk["qc_ok"]].dropna(subset=["mw", "cap"])
    rep_hourly = backtest.score(rk_ok).join(
        backtest.score(rk)[["nmae_pct"]].rename(columns={"nmae_pct": "nmae_raw_pct"})
    )
    rep_hourly["skill"] = 1 - rep_hourly["nrmse_pct"] / rep_hourly.loc["persistence", "nrmse_pct"]
    rep_daily = backtest.score_daily(backtest.daily_energy(rk))
    ranking = rep_hourly.join(rep_daily).sort_values("nmae_pct")

    c = c.assign(
        month=pd.to_datetime(c["day"]).dt.strftime("%Y-%m"),
        hour=(c["time"] + AEST_SHIFT).dt.hour.replace(0, 24),
    )
    ok = c[c["qc_ok"]]
    monthly = backtest.score(ok, by=["model", "month"])["nmae_pct"].unstack("month")
    monthly = monthly.reindex([m for m in ranking.index if m in monthly.index])
    ens = ok[ok["model"] == "ensemble"]
    heat = backtest.score(ens, by=["hour", "month"])
    heat_nmae = heat["nmae_pct"].unstack("month").sort_index()
    heat_bias = heat["nmbe_pct"].unstack("month").reindex_like(heat_nmae)

    # довга історія HRES (з 03.2024) за режимом і роком
    hist = ev[ev["daylight"] & ev["model"].isin(["ecmwf_ifs", "persistence", "climatology"])]
    hist = backtest.common_hours(hist, ["ecmwf_ifs", "persistence", "climatology"])
    hist = hist.assign(
        period=hist["regime"].astype(str) + " " + pd.to_datetime(hist["day"]).dt.year.astype(str)
    )
    hres = backtest.score(hist[hist["qc_ok"]], by=["model", "period"])["nmae_pct"].unstack("period")

    return {
        "period": {"start": TEST_START.isoformat(), "end": end.isoformat()},
        "common_hours": int(c["time"].nunique()),
        "ranking_period": {
            "start": rk_ok["day"].min().isoformat(),
            "end": rk_ok["day"].max().isoformat(),
        },
        "ranking": [
            {
                "model": m,
                "label": _label(m),
                "kind": _kind(m),
                "n_hours": int(r.n_hours),
                "nmae": _num(r.nmae_pct, 2),
                "wape": _num(r.wape_pct, 1),
                "nrmse": _num(r.nrmse_pct, 2),
                "nmbe": _num(r.nmbe_pct, 2),
                "nmae_raw": _num(r.nmae_raw_pct, 2),
                "skill": _num(r.skill, 3),
                "n_days": int(r.n_days) if not pd.isna(r.n_days) else None,
                "daily_nmae": _num(r.daily_nmae_pct, 2),
                "daily_nmbe": _num(r.daily_nmbe_pct, 2),
            }
            for m, r in ranking.iterrows()
        ],
        "monthly": {
            "months": list(monthly.columns),
            "rows": [
                {"model": m, "label": _label(m), "nmae": _nums(monthly.loc[m], 2)}
                for m in monthly.index
            ],
        },
        "heatmap": {
            "model": "ensemble",
            "hours": [int(h) for h in heat_nmae.index],
            "months": list(heat_nmae.columns),
            "nmae": [_nums(row, 2) for row in heat_nmae.to_numpy()],
            "nmbe": [_nums(row, 2) for row in heat_bias.to_numpy()],
        },
        "history": {
            "periods": list(hres.columns),
            "rows": [
                {"model": m, "label": _label(m), "nmae": _nums(hres.loc[m], 2)} for m in hres.index
            ],
        },
        "update": update_json(cmp) if cmp is not None else None,
        "correction": correction_json(ev, end),
        "band": band_json(band, ev, h, end) if band is not None and h is not None else None,
        "decomposition": decomposition_json(ev, h, end) if h is not None else None,
        "stops": stops_json(ev, h, end) if h is not None else None,
    }


def regimes_json(h: pd.DataFrame, st: config.Station, p: pvmodel.PlantParams) -> dict:
    idx = regimes.daily_index(h, p)
    steps = regimes.detect_steps(idx, window=21, min_change=0.2)
    day_hours = h[h["daylight"]]
    outage = day_hours.groupby("market_day")["outage"].sum()
    days = pd.to_datetime(pd.Series(outage.index))
    return {
        "index": {
            "t": _ms(pd.to_datetime(pd.Series(idx.index)).dt.tz_localize("UTC")),
            "value": _nums(idx.to_numpy(), 3),
        },
        "outage_hours": {
            "t": _ms(days.dt.tz_localize("UTC")),
            "hours": outage.astype(int).tolist(),
        },
        "steps": [
            {
                "day": s.day.isoformat(),
                "before": _num(s.before),
                "after": _num(s.after),
                "change": _num(s.change),
            }
            for s in steps
        ],
        "regimes": [
            {
                "name": r.name,
                "start": r.start.isoformat(),
                "end": r.end.isoformat() if r.end else None,
                "availability": r.availability,
                "exclude": r.exclude,
            }
            for r in st.regimes
        ],
    }


def _by_hour(fc: pd.DataFrame) -> pd.DataFrame:
    return fc.assign(hour=(fc["time"] + AEST_SHIFT).dt.hour.replace(0, 24))


def _nmae(
    series: dict[str, list], obs: np.ndarray, ok: np.ndarray, cap: float, signed: bool = False
) -> dict:
    """nMAE кожного прогнозу за добу, % від `cap`; `signed` — зі знаком, тобто bias (nMBE)."""
    out = {}
    for m, vals in series.items():
        v = np.array([np.nan if x is None else x for x in vals], dtype=float)
        mask = ok & ~np.isnan(v) & ~np.isnan(obs)
        if mask.any():
            err = v[mask] - obs[mask]
            out[m] = _num(100 * np.mean(err if signed else np.abs(err)) / cap, 2)
    return out


def _hhmm(ts: pd.Timestamp) -> str:
    """Час AEST «ГГ:ХХ»; кінець доби — «24:00»."""
    local = ts.tz_convert(config.MARKET_TZ)
    return "24:00" if (local.hour, local.minute) == (0, 0) else local.strftime("%H:%M")


def outages_json(ev: pd.DataFrame, h: pd.DataFrame, flagged: pd.DataFrame) -> dict:
    summ = outages.summary(ev, h)
    return {
        "min_minutes": outages.MIN_INTERVALS * 5,
        "meter_since": meter.ARCHIVE_SINCE.isoformat(),
        "telemetry_intervals": int(flagged["telemetry"].sum()),
        "summary": [
            {
                "regime": k,
                "n": int(r.n),
                "days": int(r.days) if not pd.isna(r.days) else None,
                "per_day": _num(r.per_day, 3),
                "median_min": _num(r.median_min, 0),
                "n_55_65": int(r.n_55_65),
                "checked": int(r.checked),
                "meter_zero": int(r.meter_zero),
            }
            for k, r in summ.iterrows()
        ],
        "events": [
            {
                "day": r.day.isoformat(),
                "start": r.start_local,
                "end": _hhmm(r.end),
                "minutes": int(r.minutes),
                "hour": int(r.hour),
                "regime": r.regime,
                "metered": r.metered if isinstance(r.metered, str) else None,
                "pre_mw": _num(r.pre_mw, 2),
                "post_mw": _num(r.post_mw, 2),
            }
            for r in ev.itertuples(index=False)
        ],
    }


def day_files(
    ev: pd.DataFrame,
    h: pd.DataFrame,
    upd: pd.DataFrame | None = None,
    stops: pd.DataFrame | None = None,
    band: pd.DataFrame | None = None,
    refined: pd.DataFrame | None = None,
) -> dict[str, dict]:
    """days/YYYY-MM.json: по добі — 24 значення на години 01…24 (кінець години, AEST).

    `upd` — ранкові оновлення (NWP, ансамбль і його корекція); години до видачі (≤ 07:00) — null.
    `refined` — уточнення протягом доби (`refined_hours`).
    `nmae_after_update` — nMAE D-1 і оновлення на тих самих годинах після 07:00.
    """
    hrs = h[["time", "market_day", "mw", "qc_ok", "outage", "daylight"]].copy()
    hrs["hour"] = (hrs["time"] + AEST_SHIFT).dt.hour.replace(0, 24)
    fc = _by_hour(ev[["model", "day", "time", "fc"]])
    upd_by_day = {}
    if upd is not None and not upd.empty:
        u = _by_hour(upd[backtest.after_update_issue(upd)])
        upd_by_day = dict(tuple(u.groupby("day")))
    band_by_day = {}
    if band is not None and not band.empty:
        band_by_day = dict(tuple(_by_hour(band).groupby("day")))
    refined_by_day = {}
    if refined is not None and not refined.empty:
        refined_by_day = dict(tuple(_by_hour(refined).groupby("day")))
    first_upd_hour = config.UPDATE_ISSUE_LOCAL.hour + 1  # перша година, що починається о 07:00
    stops_by_day: dict = {}
    if stops is not None and not stops.empty:
        for r in stops.itertuples(index=False):
            stops_by_day.setdefault(r.day, []).append(
                {
                    "start": r.start_local,
                    "end": _hhmm(r.end),
                    "minutes": int(r.minutes),
                    "metered": r.metered if isinstance(r.metered, str) else None,
                }
            )

    actual = {d: g.set_index("hour") for d, g in hrs.groupby("market_day")}
    out: dict[str, dict] = {}
    for d, g in fc.groupby("day"):
        a = actual.get(d)
        if a is None:
            continue
        a = a.reindex(range(1, 25))
        series = {
            m: _nums(gg.set_index("hour")["fc"].reindex(range(1, 25)), 3)
            for m, gg in g.groupby("model")
        }
        ug = upd_by_day.get(d)
        updates = (
            {
                m: _nums(gg.set_index("hour")["fc"].reindex(range(1, 25)), 3)
                for m, gg in ug.groupby("model")
            }
            if ug is not None
            else {}
        )
        ok = (a["qc_ok"].fillna(False) & a["daylight"].fillna(False)).to_numpy(bool)
        cap = ev.loc[ev["day"] == d, "cap"].dropna()
        cap = float(cap.iloc[0]) if len(cap) else None
        scores, bias, after = {}, {}, {}
        if cap and ok.any():
            obs = a["mw"].to_numpy(float)
            scores = _nmae(series, obs, ok, cap)
            bias = _nmae(series, obs, ok, cap, signed=True)
            # D-1 і оновлення на однакових годинах: після видачі й там, де є обидва
            late = ok & (np.arange(1, 25) >= first_upd_hour)
            for m, u in updates.items():
                if m not in series:
                    continue
                both = (
                    late
                    & np.array([x is not None for x in u])
                    & np.array([x is not None for x in series[m]])
                )
                pair = _nmae({"d1": series[m], "update": u}, obs, both, cap)
                if len(pair) == 2:
                    after[m] = pair
        intra = None
        if d in refined_by_day:
            r = refined_by_day[d].set_index("hour").reindex(range(1, 25))
            intra = {k: _nums(r[k], 3) for k in ("fc", "p10", "p90")}
            intra["issued"] = [None if pd.isna(x) else _hhmm(x) for x in r["issued_at"]]
            both = ok & r["fc"].notna().to_numpy() & r["d1"].notna().to_numpy()
            if cap and both.any():
                pair = {"d1": _nums(r["d1"], 3), "fc": intra["fc"]}
                intra["nmae"] = _nmae(pair, a["mw"].to_numpy(float), both, cap)
        month = d.strftime("%Y-%m")
        out.setdefault(month, {"days": {}})["days"][d.isoformat()] = {
            "actual": _nums(a["mw"], 3),
            "qc_ok": a["qc_ok"].fillna(False).astype(bool).tolist(),
            "outage": a["outage"].fillna(False).astype(bool).tolist(),
            "capacity_mw": _num(cap, 2),
            "forecasts": series,
            "forecasts_update": updates,
            "band": {
                q: _nums(band_by_day[d].set_index("hour")[q].reindex(range(1, 25)), 3)
                for q in correction.BAND
            }
            if d in band_by_day
            else None,
            "intraday": intra,
            "nmae": scores,
            "nmbe": bias,
            "nmae_after_update": after,
            "stops": stops_by_day.get(d, []),
        }
    return out


def refined_hours(replay: pd.DataFrame, journal: pd.DataFrame) -> pd.DataFrame:
    """Уточнення для сторінки доби: до появи журналу — бектест (issued_at порожній), далі — лише
    справжні видачі. Тож у живих добах пропущена година лишається порожньою."""
    cols = ["day", "time", "d1", "fc", "p10", "p90", "issued_at"]
    past = replay[replay["p90"] > 0].assign(
        issued_at=pd.Series(pd.NaT, index=replay.index, dtype=storage.TIME_DTYPE)
    )
    if journal.empty:
        return past[cols]
    e = intraday.effective(journal)
    e = e.assign(day=backtest.market_day(e["time"]))
    past = past[past["day"] < e["day"].min()]
    return pd.concat([past[cols], e[cols]], ignore_index=True)


# --- точки входу ----------------------------------------------------------------------------


def export_live(station_id: str = "royalla", out_dir: Path = OUT_DIR) -> None:
    """Експорт для щогодинного job: live.json + meta.json (корекція — лише для трьох діб)."""
    st = config.get_station(station_id)
    p = pvmodel.PlantParams.from_station(st)
    today = datetime.now(config.MARKET_TZ).date()
    days = [today + timedelta(days=k) for k in (-1, 0, 1)]
    h = panel.build(station_id, p)
    fc = backtest.with_correction(backtest.nwp_forecasts(station_id, "d1"), h, station_id, days)
    band = correction.band(fc, h, backtest.MAIN_MODELS, station_id, days)
    journal = storage.read(INTRADAY_SOURCE, st.id)
    upd = backtest.nwp_forecasts(station_id, "update")
    upd = backtest.with_correction(upd, h, station_id, days)
    _write("live.json", live(st, fc, upd, band=band, journal=journal), out_dir)
    _write("meta.json", meta(st, p), out_dir)
    log.info("export live → %s", out_dir)


def export_all(station_id: str = "royalla", out_dir: Path = OUT_DIR) -> None:
    st = config.get_station(station_id)
    p = pvmodel.PlantParams.from_station(st)
    h = panel.build(station_id, p)
    flagged = qc.flag_5min(storage.read(aemo.SOURCE, st.id), p, storage.read(meter.SOURCE, st.id))
    stops = outages.events(flagged, h, st)
    fc = backtest.with_correction(backtest.nwp_forecasts(station_id, "d1"), h, station_id)
    band = correction.band(fc, h, backtest.MAIN_MODELS, station_id)
    upd = backtest.with_correction(backtest.nwp_forecasts(station_id, "update"), h, station_id)
    ev = backtest.evaluation_frame(h, station_id, fc)
    end = datetime.now(config.MARKET_TZ).date() - timedelta(days=1)
    replay = intraday.forecast(h, station_id)
    journal = storage.read(INTRADAY_SOURCE, st.id)
    cmp = backtest.update_comparison(h, TEST_START, end, station_id, fc, upd)

    _write("meta.json", meta(st, p), out_dir)
    _write("live.json", live(st, fc, upd, band=band, journal=journal), out_dir)
    scores = metrics(ev, end, cmp, h, band)
    scores["intraday"] = intraday_json(replay, journal, h, end)
    _write("metrics.json", scores, out_dir)
    _write("regimes.json", regimes_json(h, st, p), out_dir)
    _write("outages.json", outages_json(stops, h, flagged), out_dir)
    months = day_files(ev, h, upd, stops, band, refined_hours(replay, journal))
    for month, obj in months.items():
        _write(f"days/{month}.json", obj, out_dir)
    _write("days/index.json", {"months": sorted(months)}, out_dir)
    log.info("export all → %s (%d month files)", out_dir, len(months))
