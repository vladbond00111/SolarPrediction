"""Годинна «панель» для аналізу: факт + QC + облік + супутник + реаналіз + ясне небо.

Будується на льоту з Parquet (секунди), нічого не зберігає.
"""

from __future__ import annotations

import pandas as pd

from pvfb import config, storage
from pvfb.eval import qc
from pvfb.model import pvmodel
from pvfb.sources import aemo, cams, meter, reanalysis, satellite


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

    sat = storage.read(satellite.SOURCE, st.id)
    if not sat.empty:
        sat = sat.rename(columns={c: f"{c}_sat" for c in ["ghi", "bhi", "dhi", "dni"]})
        h = h.merge(sat, on="time", how="left")
    cm = storage.read(cams.SOURCE, st.id)
    if not cm.empty:  # 15 хв → година (кінець інтервалу)
        cm = cm.set_index("time")[["ghi", "dhi", "bni"]]
        cm = cm.resample("1h", closed="right", label="right").mean()
        cm = cm.rename(columns={"ghi": "ghi_cams", "dhi": "dhi_cams", "bni": "dni_cams"})
        h = h.merge(cm.reset_index(), on="time", how="left")
    ra = storage.read(reanalysis.SOURCE, st.id)
    if not ra.empty:
        h = h.merge(ra, on="time", how="left")

    # найкраще доступне спостереження GHI: супутник Open-Meteo, інакше CAMS
    h["ghi_obs"] = h.get("ghi_sat", pd.Series(index=h.index, dtype=float))
    if "ghi_cams" in h:
        h["ghi_obs"] = h["ghi_obs"].fillna(h["ghi_cams"])
    return qc.confirm_outages(h, h["ghi_obs"], h["elev_mid"])
