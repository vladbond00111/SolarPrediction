"""Годинна «панель» для аналізу: факт + QC + облік + супутник + реаналіз + ясне небо.

Будується на льоту з Parquet (секунди), нічого не зберігає.

Супутникове опромінення (`*_sat`) — один продукт на годину: Open-Meteo (JAXA), а де його
немає — CAMS (Heliosat-4). Open-Meteo порожній після 19.11.2026 і на світанку/ввечері.
Звідки взято годину — `sat_source`; окремі ряди `ghi_om` і `ghi_cams` лишаються для звірки.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from pvfb import config, storage
from pvfb.eval import qc
from pvfb.model import pvmodel
from pvfb.sources import aemo, cams, meter, reanalysis, satellite

SAT_COLS = ("ghi", "bhi", "dhi", "dni")
CAMS_PER_HOUR = 4  # 15-хв інтервалів у годині; неповні години CAMS не беремо


def cams_hourly(cm: pd.DataFrame) -> pd.DataFrame:
    """CAMS 15 хв → година з міткою кінця (t−1h, t]; лише повні години. BNI → dni."""
    cm = cm.set_index("time")[["ghi", "bhi", "dhi", "bni"]].rename(columns={"bni": "dni"})
    r = cm.resample("1h", closed="right", label="right")
    h = r.mean()
    h[r["ghi"].count() < CAMS_PER_HOUR] = np.nan
    return h.dropna(subset=["ghi"]).rename_axis("time").reset_index()


def combine_satellite(om: pd.DataFrame, cm: pd.DataFrame) -> pd.DataFrame:
    """Годинні `time, ghi_sat, bhi_sat, dhi_sat, dni_sat, sat_source, ghi_om, ghi_cams`.

    `om` — Open-Meteo (time + SAT_COLS), `cm` — CAMS уже погодинно (`cams_hourly`).
    Усі складові години беруться з одного продукту, щоб не змішувати алгоритми.
    """
    parts = []
    for name, df in (("om", om), ("cams", cm)):
        if df is not None and not df.empty:
            parts.append(df[["time", *SAT_COLS]].assign(sat_source=name))
    if not parts:
        cols = ["time", *(f"{c}_sat" for c in SAT_COLS), "sat_source", "ghi_om", "ghi_cams"]
        return pd.DataFrame(columns=cols)
    both = pd.concat(parts, ignore_index=True)
    raw = both.pivot_table(index="time", columns="sat_source", values="ghi")
    best = both.drop_duplicates("time", keep="first")  # om іде першим → пріоритет
    out = best.rename(columns={c: f"{c}_sat" for c in SAT_COLS}).set_index("time")
    for name in ("om", "cams"):
        out[f"ghi_{name}"] = raw[name] if name in raw else np.nan
    return out.sort_index().reset_index()


def build(station_id: str = "royalla", params: pvmodel.PlantParams | None = None) -> pd.DataFrame:
    st = config.get_station(station_id)
    p = params or pvmodel.PlantParams.from_station(st)
    scada = storage.read(aemo.SOURCE, st.id)
    h = qc.hourly(qc.flag_5min(scada, p, storage.read(meter.SOURCE, st.id)), st)

    times = pd.DatetimeIndex(h["time"])
    # година «світла», якщо Сонце над горизонтом на початку або в кінці інтервалу
    h["daylight"] = (pvmodel.elevation_at(times - pd.Timedelta("1h"), p) > 0) | (
        pvmodel.elevation_at(times, p) > 0
    )
    h["elev_mid"] = pvmodel.solar_position(times, p)["apparent_elevation"].to_numpy()
    cs = pvmodel.clearsky(times, p)
    h["ghi_cs"] = cs["ghi"].to_numpy()

    cm = storage.read(cams.SOURCE, st.id)
    sat = combine_satellite(
        storage.read(satellite.SOURCE, st.id), cams_hourly(cm) if not cm.empty else None
    )
    h = h.merge(sat, on="time", how="left")
    ra = storage.read(reanalysis.SOURCE, st.id)
    if not ra.empty:
        h = h.merge(ra, on="time", how="left")

    # спостереження GHI для підтвердження аварій — той самий об'єднаний супутник
    h["ghi_obs"] = h["ghi_sat"]
    return qc.confirm_outages(h, h["ghi_obs"], h["elev_mid"])
