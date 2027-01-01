"""Уточнення прогнозу протягом доби (етап 9): для кожної години — найсвіжіші доступні запуски NWP.

Прогноз на годину можна змінити не пізніше ніж за 3 год до її початку (`config.intraday_gate`),
планова видача — за 4 год. На цю мить для кожної моделі беремо найновіший запуск, який уже
вийшов: 12z за D-1, інакше 06z за D-1, інакше той самий 12z за D-2, що й у D-1. Далі — ансамбль,
корекція LightGBM, навчена окремо на таких самих прогнозах, і середнє з D-1 LightGBM.

SCADA і запуск 18z не беремо: за 4 год наперед виграшу не дали (PLAN.md, етап 9).
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, datetime

import numpy as np
import pandas as pd

from pvfb import config
from pvfb.eval import backtest
from pvfb.model import correction

INTRADAY = "intraday"
RUN_ORDER = ("d1", "early", "update")  # від найстарішого запуску до найновішого
HOUR_GROUPS = {"до 09": (1, 9), "09–11": (10, 11), "11–14": (12, 14), "після 14": (15, 24)}


def issue_times(times: pd.Series, as_of: datetime | None = None) -> pd.Series:
    """Коли видано прогноз на кожну годину: планово за 4 год до її початку.

    `as_of` — жива видача: години, які ще можна змінити, видаємо зараз.
    """
    planned = times - pd.Timedelta(config.INTRADAY_LEAD + config.HOUR)
    if as_of is None:
        return planned
    now = pd.Timestamp(as_of).tz_convert("UTC")
    still_open = times.map(config.intraday_gate) >= now
    return planned.mask(still_open, now)


def compose(power: dict[str, pd.DataFrame], as_of: datetime | None = None) -> pd.DataFrame:
    """Найсвіжіший запуск кожної моделі, доступний на мить видачі: model, day, time, fc, run.

    `power` — потужність за правилами `config.HORIZONS` (вихід `backtest.nwp_power`).
    """
    parts = []
    for order, horizon in enumerate(RUN_ORDER):
        f = power[horizon]
        f = f[f["model"].isin(backtest.MAIN_MODELS) & f["fc"].notna()]
        if f.empty:
            continue
        runs = {d: pd.Timestamp(config.run_for(d, horizon)) for d in f["day"].unique()}
        keys = f[["model", "day"]].drop_duplicates()
        ready = {
            (m, d): pd.Timestamp(config.run_available_at(config.MODELS[m], runs[d]))
            for m, d in keys.itertuples(index=False)
        }
        known = pd.Series(
            [ready[k] for k in zip(f["model"], f["day"], strict=True)], index=f.index
        ) <= issue_times(f["time"], as_of)
        parts.append(f[known].assign(run=f["day"].map(runs), order=order))
    out = pd.concat(parts, ignore_index=True).sort_values("order", kind="stable")
    return out.drop_duplicates(["model", "time"], keep="last").drop(columns="order")


def forecast(
    panel: pd.DataFrame,
    station_id: str = "royalla",
    as_of: datetime | None = None,
    days: Collection[date] | None = None,
) -> pd.DataFrame:
    """Уточнений прогноз: day, time, d1, fresh, fc, p10, p90 (МВт), runs, n_fresh.

    `fresh` — LightGBM на найсвіжіших запусках, `fc` — середнє `fresh` і D-1 LightGBM; межі смуги
    усереднюємо так само, тому p10 ≤ fc ≤ p90. `n_fresh` — скільки моделей новіші за D-1.
    """
    power = {h: backtest.nwp_power(station_id, h) for h in RUN_ORDER}
    newest = compose(power, as_of)
    members = backtest.MAIN_MODELS
    out = None
    for name, src in (("d1", power["d1"]), ("fresh", newest.drop(columns="run"))):
        ens = backtest.ensemble(src, members, backtest.ENSEMBLE_MAX_MISSING)
        fc = pd.concat([src, ens], ignore_index=True)
        fc = backtest.with_correction(fc, panel, station_id, days)
        t = fc[fc["model"] == correction.LGBM][["day", "time", "fc"]]
        t = t.merge(correction.band(fc, panel, members, station_id, days), on=["day", "time"])
        t = t.rename(columns={"fc": name, "p10": f"p10_{name}", "p90": f"p90_{name}"})
        out = t if out is None else out.merge(t, on=["day", "time"])
    out["fc"] = (out["d1"] + out["fresh"]) / 2
    for q in correction.BAND:
        out[q] = (out[f"{q}_d1"] + out[f"{q}_fresh"]) / 2

    newest = newest[newest["day"].isin(set(out["day"]))].sort_values("model")
    d1_run = newest["day"].map({d: config.d1_run_utc(d) for d in newest["day"].unique()})
    newest = newest.assign(
        sig=newest["model"] + "=" + newest["run"].dt.strftime("%Y%m%d%H"),
        newer=newest["run"] > d1_run,
    )
    g = newest.groupby("time")
    used = pd.DataFrame({"runs": g["sig"].agg(";".join), "n_fresh": g["newer"].sum()})
    out = out.merge(used, left_on="time", right_index=True)
    cols = ["day", "time", "d1", "fresh", "fc", *correction.BAND, "runs", "n_fresh"]
    return out[cols].sort_values("time").reset_index(drop=True)


def effective(journal: pd.DataFrame) -> pd.DataFrame:
    """Чинна видача на кожну годину: остання з виданих до строку; запізнілі не рахуються."""
    in_time = journal["issued_at"] <= journal["time"].map(config.intraday_gate)
    j = journal[in_time].sort_values("issued_at")
    return j.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)


def scored(
    fc: pd.DataFrame, panel: pd.DataFrame, start: date, end: date, station_id: str = "royalla"
) -> pd.DataFrame:
    """Світлі години без аварій із фактом: похибки D-1 і уточнення, % доступної потужності."""
    st = config.get_station(station_id)
    x = fc.drop(columns="day", errors="ignore")
    x = x.assign(day=backtest.market_day(x["time"]))
    x = x.merge(panel[["time", "mw", "qc_ok", "daylight"]], on="time", how="inner")
    x = x[x["day"].between(start, end) & x["daylight"] & x["qc_ok"]]
    x = x.assign(cap=x["day"].map({d: correction._capacity(st, d) for d in x["day"].unique()}))
    x = x.dropna(subset=["mw", "cap"])
    for c in ("d1", "fresh", "fc"):
        x[f"{c}_nmae"] = 100 * (x[c] - x["mw"]).abs() / x["cap"]
    x["inside"] = 100.0 * x["mw"].between(x["p10"], x["p90"])
    x["width"] = 100 * (x["p90"] - x["p10"]) / x["cap"]
    return x


def comparison(
    panel: pd.DataFrame,
    start: date,
    end: date,
    station_id: str = "royalla",
    fc: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """Бектест: D-1 LightGBM проти уточнення, виданого за 4 год, на однакових світлих годинах.

    `fc` — готовий вихід `forecast`, щоб не рахувати двічі.
    """
    fc = forecast(panel, station_id) if fc is None else fc
    x = scored(fc, panel, start, end, station_id)
    if x.empty:
        return {}
    local_hour = (x["time"] - pd.Timedelta("1h")).dt.tz_convert(config.MARKET_TZ).dt.hour + 1
    x["hours"] = None
    for name, (lo, hi) in HOUR_GROUPS.items():
        x.loc[local_hour.between(lo, hi), "hours"] = name

    cols = ["d1_nmae", "fresh_nmae", "fc_nmae", "inside", "width"]
    groups = x.groupby("hours")[cols].mean().reindex(list(HOUR_GROUPS))
    groups["n_hours"] = x.groupby("hours").size()
    total = x[cols].mean().to_frame("усі").T.assign(n_hours=len(x), n_days=x["day"].nunique())
    total["start"], total["end"] = x["day"].min(), x["day"].max()
    daily = (x["d1_nmae"] - x["fc_nmae"]).groupby(x["day"]).agg(["sum", "size"]).to_numpy()
    pick = np.random.default_rng(0).integers(0, len(daily), (2000, len(daily)))
    boot = daily[pick, 0].sum(axis=1) / daily[pick, 1].sum(axis=1)
    total[["gain_lo", "gain_hi"]] = np.percentile(boot, [2.5, 97.5])
    return {"total": total, "by hour": groups}


def journal_quality(
    journal: pd.DataFrame,
    replay: pd.DataFrame,
    panel: pd.DataFrame,
    end: date,
    station_id: str = "royalla",
) -> dict | None:
    """Живі видачі за завершені доби: скільки годин уточнено вчасно і з якою похибкою.

    `on_plan` — чинна видача використала ті самі запуски, що й бектест (`replay`), тобто
    вийшла не пізніше, ніж планувалося. None — журнал ще не має завершених діб.
    """
    if journal.empty:
        return None
    start = backtest.market_day(journal["time"]).min()
    day = backtest.market_day(panel["time"])
    light = panel.loc[panel["daylight"] & day.between(start, end), ["time"]]
    if light.empty:
        return None
    e = effective(journal)
    x = light.merge(e[["time", "runs"]], on="time", how="left")
    x = x.merge(replay[["time", "runs"]], on="time", how="left", suffixes=("", "_plan"))
    s = scored(e, panel, start, end, station_id)
    return {
        "start": start,
        "end": end,
        "n_hours": len(x),
        "issued": int(x["runs"].notna().sum()),
        "on_plan": int((x["runs"].notna() & (x["runs"] == x["runs_plan"])).sum()),
        "n_scored": len(s),
        "d1": s["d1_nmae"].mean() if len(s) else None,
        "fc": s["fc_nmae"].mean() if len(s) else None,
    }
