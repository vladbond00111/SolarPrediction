"""Зупинки станції: суцільні серії нульових 5-хв інтервалів удень.

Подія — щонайменше 3 інтервали поспіль (≥ 15 хв) з прапорцем `outage` з QC (≈0 МВт, коли ясне
небо обіцяє ≥ 15 % потужності), якщо хоч одна її година підтверджена як аварія на годинному
рівні (супутник або висота Сонця, і лічильник не бачить генерації).

Для кожної події: початок і кінець (UTC), тривалість, ринкова доба, режим, рівень за 15 хв
до й після, середнє обліку AEMO під час події: "zero" — лічильник теж нуль (справжня зупинка),
None — облік ще не опубліковано. Інтервали, де облік бачить генерацію, у подію не входять.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from pvfb import config

MIN_INTERVALS = 3
STEP = pd.Timedelta("5min")


def events(flagged: pd.DataFrame, h: pd.DataFrame, station: config.Station) -> pd.DataFrame:
    """`flagged` — результат qc.flag_5min (з обліком); `h` — годинна панель з `outage`."""
    f = flagged.sort_values("time").reset_index(drop=True)
    # нуль, який облік спростовує, — збій телеметрії, а не зупинка
    f["zero"] = f["outage"] & ~f["telemetry"]
    # серія = суцільні нульові інтервали без пропусків у часі
    gap = f["time"].diff() != STEP
    run = (f["zero"] != f["zero"].shift()) | gap
    f["run"] = run.cumsum()
    runs = (
        f[f["zero"]]
        .groupby("run")
        .agg(
            i0=("time", lambda x: x.index[0]),
            i1=("time", lambda x: x.index[-1]),
            n=("time", "size"),
        )
    )
    runs = runs[runs["n"] >= MIN_INTERVALS]

    confirmed = set(h.loc[h["outage"], "time"])
    rows = []
    for r in runs.itertuples():
        times = f.loc[r.i0 : r.i1, "time"]
        hours = set(times.dt.ceil("1h"))
        if not hours & confirmed:
            continue
        start = times.iloc[0] - STEP
        local = start.tz_convert(config.MARKET_TZ)
        day = (times.iloc[0] - pd.Timedelta("1ns")).tz_convert(config.MARKET_TZ).date()
        regime = station.regime_on(day)
        m = f.loc[r.i0 : r.i1, "meter_mw"].dropna()
        metered = "zero" if len(m) > len(times) // 2 else None
        rows.append(
            {
                "start": start,
                "end": times.iloc[-1],
                "minutes": int(r.n) * 5,
                "day": day,
                "start_local": local.strftime("%H:%M"),
                "hour": local.hour + local.minute / 60,
                "regime": regime.name if regime else None,
                "pre_mw": f.loc[max(r.i0 - 3, 0) : r.i0 - 1, "mw"].mean(),
                "post_mw": f.loc[r.i1 + 1 : r.i1 + 3, "mw"].mean(),
                "meter_mw": m.mean() if len(m) else np.nan,
                "metered": metered,
            }
        )
    cols = ["start", "end", "minutes", "day", "start_local", "hour", "regime"]
    cols += ["pre_mw", "post_mw", "meter_mw", "metered"]
    return pd.DataFrame(rows, columns=cols)


def summary(ev: pd.DataFrame, h: pd.DataFrame) -> pd.DataFrame:
    """По режимах: кількість, діб у режимі, частота на добу, медіана й частка 55–65 хв, облік."""
    days = h[h["daylight"]].groupby("regime")["market_day"].nunique()
    g = ev.groupby("regime")
    out = pd.DataFrame(
        {
            "n": g.size(),
            "median_min": g["minutes"].median(),
            "n_55_65": g["minutes"].apply(lambda x: int(x.between(55, 65).sum())),
            "checked": g["metered"].apply(lambda x: int(x.notna().sum())),
            "meter_zero": g["metered"].apply(lambda x: int((x == "zero").sum())),
        }
    )
    out["days"] = days.reindex(out.index)
    out["per_day"] = out["n"] / out["days"]
    return out
