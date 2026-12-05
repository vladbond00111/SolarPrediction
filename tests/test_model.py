from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from pvfb import config
from pvfb.model import pvmodel, regimes

P = pvmodel.PlantParams.from_station(config.get_station("royalla"))


def day_hours(d: str) -> pd.DatetimeIndex:
    start = pd.Timestamp(d, tz=config.MARKET_TZ) + pd.Timedelta("1h")
    return pd.date_range(start, periods=24, freq="1h").tz_convert("UTC")


def test_clearsky_power_zero_at_night_and_capped_by_ac():
    ac = pvmodel.simulate_clearsky(day_hours("2026-12-21"), P)
    local_hour = ac.index.tz_convert(config.MARKET_TZ).hour
    assert (ac[(local_hour <= 4) | (local_hour >= 21)] == 0).all()
    assert 0 < ac.max() <= P.ac_mw * P.availability + 1e-9


def test_output_scales_linearly_with_availability():
    t = day_hours("2026-03-01")
    full = pvmodel.simulate_clearsky(t, replace(P, availability=1.0))
    part = pvmodel.simulate_clearsky(t, replace(P, availability=0.6))
    np.testing.assert_allclose(part, 0.6 * full, rtol=1e-9, atol=1e-9)


def test_row_shading_winter_morning_not_summer_noon():
    t = day_hours("2026-06-21")
    sp = pvmodel.solar_position(t, P)
    fs = pd.Series(pvmodel.row_shade_fraction(sp["apparent_zenith"], sp["azimuth"], P), index=t)
    local = fs.index.tz_convert(config.MARKET_TZ).hour
    assert fs[local == 8].iloc[0] > 0.5  # година 07–08 узимку
    assert fs[local == 9].iloc[0] > 0.1  # година 08–09
    assert fs[local == 13].iloc[0] == 0.0
    no_rows = replace(P, gcr=None)
    assert not pvmodel.row_shade_fraction(sp["apparent_zenith"], sp["azimuth"], no_rows).any()


def test_shade_threshold_matches_geometry():
    # Сонце прямо перед рядами (Δaz = 0): тінь зникає при tan β = sin θ / (1/GCR − cos θ)
    p = replace(P, tilt_deg=35.0, gcr=0.54)
    th = np.radians(35.0)
    beta = np.degrees(np.arctan(np.sin(th) / (1 / 0.54 - np.cos(th))))
    fs = pvmodel.row_shade_fraction(
        pd.Series([90 - (beta + 1), 90 - (beta - 1)]), pd.Series([0.0, 0.0]), p
    )
    assert fs[0] == 0.0 and fs[1] > 0.0


def test_missing_dni_hours_fall_back_to_decomposition():
    t = day_hours("2026-12-21")
    cs = pvmodel.clearsky(t, P)
    dni = cs["dni"].copy()
    dni.iloc[10:14] = np.nan  # модель NWP пропустила DNI в кілька годин
    a = pvmodel.simulate(t, cs["ghi"], P, dni, cs["dhi"])
    b = pvmodel.simulate(t, cs["ghi"], P)  # повністю Erbs
    assert a.iloc[10:14].to_numpy() == pytest.approx(b.iloc[10:14].to_numpy())


def test_detect_single_step():
    rng = np.random.default_rng(0)
    days = pd.date_range("2025-06-01", periods=120, freq="D").date
    vals = np.r_[np.full(60, 1.0), np.full(60, 0.6)] + rng.normal(0, 0.03, 120)
    steps = regimes.detect_steps(pd.Series(vals, index=days), window=14, min_change=0.2)
    assert len(steps) == 1
    assert abs((steps[0].day - days[60]).days) <= 2
    assert steps[0].change == pytest.approx(-0.4, abs=0.05)
