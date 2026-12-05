"""Підбір геометрії й втрат станції за ясними годинами (супутникове опромінення → SCADA).

Перебір по сітці: нахил × азимут × втрати DC. Для кожної геометрії POA рахуємо один раз,
втрати змінюють лише останній крок. Критерій — RMSE на ясних годинах, де модель найменше
залежить від похибки опромінення.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from pvfb.model import pvmodel

TILTS = np.arange(25.0, 42.6, 2.5)
AZIMUTHS = np.arange(-10.0, 10.1, 5.0)
LOSSES = np.arange(0.0, 0.351, 0.01)
SHADE_FACTORS = (0.0, 1.0, 2.0, 3.0, 4.0, 6.0)  # 0 = без затінення рядів


def clear_hours(panel: pd.DataFrame, regime: str, min_elev: float = 10.0) -> pd.DataFrame:
    """Ясні стабільні години: kt = GHI_sat / GHI_cs ∈ [0.85, 1.15] у самій і сусідніх годинах."""
    h = panel.sort_values("time").copy()
    kt = h["ghi_sat"] / h["ghi_cs"].where(h["ghi_cs"] > 50)
    clear = kt.between(0.85, 1.15)
    stable = clear & clear.shift(1, fill_value=False) & clear.shift(-1, fill_value=False)
    mask = stable & h["qc_ok"] & (h["regime"] == regime) & (h["elev_mid"] >= min_elev)
    return h[mask & h["temp_air"].notna()]


def simulate_hours(h: pd.DataFrame, p: pvmodel.PlantParams) -> pd.Series:
    times = pd.DatetimeIndex(h["time"])
    s = lambda c: pd.Series(h[c].to_numpy(), index=times)  # noqa: E731
    return pvmodel.simulate(
        times, s("ghi_sat"), p, s("dni_sat"), s("dhi_sat"), s("temp_air"), s("wind_speed")
    )


def fit(h: pd.DataFrame, base: pvmodel.PlantParams) -> pd.DataFrame:
    """Таблиця (tilt, azimuth, shade_factor, dc_loss, rmse, mbe) для сітки, найкращі зверху."""
    times = pd.DatetimeIndex(h["time"])
    obs = h["mw"].to_numpy()
    ghi = pd.Series(h["ghi_sat"].to_numpy(), index=times)
    dni = pd.Series(h["dni_sat"].to_numpy(), index=times)
    dhi = pd.Series(h["dhi_sat"].to_numpy(), index=times)
    temp = pd.Series(h["temp_air"].to_numpy(), index=times)
    wind = pd.Series(h["wind_speed"].to_numpy(), index=times)
    rows = []
    for tilt in TILTS:
        for az in AZIMUTHS:
            for sf in SHADE_FACTORS:
                p = replace(base, tilt_deg=float(tilt), azimuth_deg=float(az), shade_factor=sf)
                poa = pvmodel.poa(times, ghi, p, dni, dhi)
                for loss in LOSSES:
                    sim = pvmodel.ac_power(poa, replace(p, dc_loss=float(loss)), temp, wind)
                    err = sim.to_numpy() - obs
                    rows.append((tilt, az, sf, loss, np.sqrt(np.mean(err**2)), np.mean(err)))
    cols = ["tilt", "azimuth", "shade_factor", "dc_loss", "rmse", "mbe"]
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values("rmse").reset_index(drop=True)


def fit_availability(h: pd.DataFrame, p: pvmodel.PlantParams) -> float:
    """Частка робочого обладнання для режиму при відомій геометрії (1-вимірний пошук)."""
    grid = np.arange(0.3, 1.051, 0.01)
    obs = h["mw"].to_numpy()
    rmse = [
        np.sqrt(
            np.mean((simulate_hours(h, replace(p, availability=float(a))).to_numpy() - obs) ** 2)
        )
        for a in grid
    ]
    return float(grid[int(np.argmin(rmse))])
