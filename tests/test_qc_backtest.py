import numpy as np
import pandas as pd
import pytest

from pvfb import config
from pvfb.eval import backtest, qc
from pvfb.model import pvmodel

ST = config.get_station("royalla")
P = pvmodel.PlantParams.from_station(ST)


def scada_day(d: str, mw: float = 8.0) -> pd.DataFrame:
    start = pd.Timestamp(d, tz=config.MARKET_TZ) + pd.Timedelta("5min")
    t = pd.date_range(start, periods=288, freq="5min").tz_convert("UTC")
    cs = pvmodel.simulate_clearsky(pd.DatetimeIndex(t), P, step="5min").to_numpy()
    rng = np.random.default_rng(1)
    vals = np.where(cs > 0.5, mw * cs / cs.max() + rng.normal(0, 0.05, len(t)), 0.0)
    return pd.DataFrame({"time": t, "mw": vals})


def test_outage_flagged_in_daylight_only():
    df = scada_day("2026-01-15")
    noon = df["time"].dt.tz_convert(config.MARKET_TZ).dt.hour.between(12, 13)
    df.loc[noon, "mw"] = 0.0
    f = qc.flag_5min(df, P)
    assert f.loc[noon, "outage"].all()
    night = df["time"].dt.tz_convert(config.MARKET_TZ).dt.hour < 4
    assert not f.loc[night, "outage"].any()


def test_stuck_needs_30_minutes():
    df = scada_day("2026-01-15")
    df.loc[150:155, "mw"] = 7.0  # 6 інтервалів = 30 хв
    df.loc[200:204, "mw"] = 7.0  # 5 інтервалів = 25 хв
    f = qc.flag_5min(df, P)
    assert f.loc[150:155, "stuck"].all()
    assert not f.loc[200:204, "stuck"].any()


def test_outage_needs_bright_sky_confirmation():
    h = pd.DataFrame(
        {
            "outage_candidate": [True, True, True, True],
            "stuck": False,
            "incomplete": False,
            "excluded": False,
        }
    )
    ghi_obs = pd.Series([600.0, 60.0, np.nan, np.nan])  # світло / хмари / немає супутника ×2
    elev = pd.Series([40.0, 40.0, 40.0, 8.0])
    out = qc.confirm_outages(h, ghi_obs, elev)
    assert out["outage"].tolist() == [True, False, True, False]
    assert out["qc_ok"].tolist() == [False, True, False, True]


def test_score_and_ensemble():
    t = pd.date_range("2026-06-01 01:00", periods=4, freq="1h", tz="UTC")
    fc = pd.DataFrame(
        {
            "model": ["a"] * 4 + ["b"] * 3,
            "day": [t[0].date()] * 7,
            "time": list(t) + list(t[:3]),
            "fc": [10.0, 10.0, 10.0, 10.0, 6.0, 6.0, 6.0],
        }
    )
    ens = backtest.ensemble(fc, ["a", "b"])
    assert len(ens) == 3 and (ens["fc"] == 8.0).all()  # година без «b» не входить

    df = ens.assign(mw=[7.0, 9.0, 8.0], cap=10.0)
    s = backtest.score(df).loc["ensemble"]
    assert s["nmae_pct"] == pytest.approx(100 * (1 + 1 + 0) / 3 / 10)
    assert s["nmbe_pct"] == 0.0
