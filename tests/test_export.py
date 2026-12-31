from datetime import UTC, datetime

import numpy as np
import pandas as pd

from pvfb import config, storage
from pvfb.pipeline import export
from pvfb.sources import aemo


def test_live_energy_is_null_without_forecast(monkeypatch, tmp_path):
    """Немає запуску на завтра → null («—» на дашборді), а не 0 МВт·год; нічні нулі — це 0."""
    monkeypatch.setenv("PVFB_DATA_DIR", str(tmp_path))
    now = datetime(2026, 12, 31, 17, tzinfo=UTC)  # 03:00 AEST 1 січня
    today = now.astimezone(config.MARKET_TZ).date()
    t = pd.date_range("2026-12-31 15:00", periods=3, freq="1h", tz="UTC")
    scada = pd.DataFrame({"time": pd.date_range(t[0], periods=12, freq="5min"), "mw": 0.0})
    storage.upsert(scada, aemo.SOURCE, "royalla")
    fc = pd.concat(
        [
            pd.DataFrame({"model": "ensemble", "day": today, "time": t, "fc": [1.0, 2.0, 3.0]}),
            pd.DataFrame({"model": "night", "day": today, "time": t, "fc": 0.0}),
        ]
    )
    e = export.live(config.get_station("royalla"), fc, now=now)["energy"]
    assert e["today_fc"] == {"ensemble": 6.0, "night": 0.0}
    assert e["tomorrow_fc"] == {"ensemble": None, "night": None}


def test_day_bias_keeps_sign_on_the_same_hours():
    """Похибки ±2 гасяться в bias, але не в nMAE; години поза маскою й без прогнозу не рахуємо."""
    obs = np.array([8.0, 8.0, 8.0, 8.0])
    ok = np.array([True, True, False, True])
    fc = {"mix": [6.0, 10.0, 0.0, None], "low": [6.0, 6.0, 0.0, None]}
    assert export._nmae(fc, obs, ok, 10.0) == {"mix": 20.0, "low": 20.0}
    assert export._nmae(fc, obs, ok, 10.0, signed=True) == {"mix": 0.0, "low": -20.0}
