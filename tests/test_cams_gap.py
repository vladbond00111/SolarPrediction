from datetime import datetime, timedelta

import pandas as pd
import pytest

from pvfb import config, storage
from pvfb.pipeline import weather
from pvfb.sources import cams


@pytest.mark.parametrize(("days_ago", "expected"), [(26, 26), (2, 5), (None, 5)])
def test_cams_default_window_covers_the_gap(monkeypatch, tmp_path, days_ago, expected):
    """Збір стояв 26 діб → беремо від останньої доби; інакше (чи без даних) — останні 5."""
    monkeypatch.setenv("PVFB_DATA_DIR", str(tmp_path))
    today = datetime.now(config.MARKET_TZ).date()
    if days_ago:
        t = pd.Timestamp(today - timedelta(days=days_ago), tz="UTC") + pd.Timedelta("3h")
        storage.upsert(pd.DataFrame({"time": [t], "ghi": [1.0]}), cams.SOURCE, "royalla")
    asked = {}

    def fake(lat, lon, start, end):
        asked.update(start=start, end=end)
        return pd.DataFrame({"time": [pd.Timestamp(end, tz="UTC")], "ghi": [0.0]})

    monkeypatch.setattr(cams, "fetch", fake)
    weather.collect_cams("royalla")
    assert asked == {"start": today - timedelta(days=expected), "end": today - timedelta(days=1)}
