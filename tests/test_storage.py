from datetime import UTC, datetime

import pandas as pd
import pytest

from pvfb import storage


def frame(start: str, periods: int, value: float = 1.0, freq: str = "1h") -> pd.DataFrame:
    t = pd.date_range(start, periods=periods, freq=freq, tz="UTC")
    return pd.DataFrame({"time": t, "mw": value})


def test_roundtrip_and_month_partitions(tmp_path):
    df = frame("2026-11-30 22:00", 4)  # 30.11 22:00 → 01.12 01:00 UTC
    assert storage.upsert(df, "scada", "royalla", root=tmp_path) == 4

    months = sorted(p.name for p in (tmp_path / "scada" / "station=royalla").iterdir())
    assert months == ["month=2026-11", "month=2026-12"]

    out = storage.read("scada", "royalla", root=tmp_path)
    pd.testing.assert_frame_equal(out, df)


def test_upsert_is_idempotent(tmp_path):
    df = frame("2026-12-01", 24)
    storage.upsert(df, "scada", "royalla", root=tmp_path)
    assert storage.upsert(df, "scada", "royalla", root=tmp_path) == 0
    assert len(storage.read("scada", "royalla", root=tmp_path)) == 24


def test_upsert_overwrites_with_newer_values(tmp_path):
    storage.upsert(frame("2026-12-01", 3, value=1.0), "scada", "royalla", root=tmp_path)
    added = storage.upsert(
        frame("2026-12-01 02:00", 2, value=5.0), "scada", "royalla", root=tmp_path
    )
    assert added == 1  # 02:00 оновлено, 03:00 нова
    out = storage.read("scada", "royalla", root=tmp_path)
    assert out["mw"].tolist() == [1.0, 1.0, 5.0, 5.0]


def test_composite_keys(tmp_path):
    t = pd.Timestamp("2026-12-01 03:00", tz="UTC")
    df = pd.DataFrame(
        {"time": [t, t], "model": ["ecmwf_ifs", "dwd_icon_global"], "ghi": [500.0, 450.0]}
    )
    storage.upsert(df, "nwp", "royalla", keys=("model", "time"), root=tmp_path)
    storage.upsert(
        df.assign(ghi=[510.0, 450.0]), "nwp", "royalla", keys=("model", "time"), root=tmp_path
    )
    out = storage.read("nwp", "royalla", root=tmp_path)
    assert dict(zip(out["model"], out["ghi"], strict=True)) == {
        "ecmwf_ifs": 510.0,
        "dwd_icon_global": 450.0,
    }


def test_read_window_is_half_open(tmp_path):
    storage.upsert(frame("2026-11-30", 72), "scada", "royalla", root=tmp_path)
    out = storage.read(
        "scada",
        "royalla",
        start=datetime(2026, 11, 30, 14, tzinfo=UTC),
        end=datetime(2026, 12, 1, 14, tzinfo=UTC),
        root=tmp_path,
    )
    assert len(out) == 24
    assert out["time"].min() == pd.Timestamp("2026-11-30 14:00", tz="UTC")
    assert out["time"].max() == pd.Timestamp("2026-12-01 13:00", tz="UTC")


def test_non_utc_input_is_converted(tmp_path):
    t = pd.date_range("2026-12-01 10:00", periods=2, freq="1h", tz="Etc/GMT-10")
    storage.upsert(pd.DataFrame({"time": t, "mw": 1.0}), "scada", "royalla", root=tmp_path)
    out = storage.read("scada", "royalla", root=tmp_path)
    assert out["time"].iloc[0] == pd.Timestamp("2026-12-01 00:00", tz="UTC")


def test_rejects_naive_time(tmp_path):
    df = pd.DataFrame({"time": pd.date_range("2026-12-01", periods=2, freq="1h"), "mw": 1.0})
    with pytest.raises(ValueError, match="tz-aware"):
        storage.upsert(df, "scada", "royalla", root=tmp_path)
    with pytest.raises(ValueError, match="tz-aware"):
        storage.read("scada", "royalla", start=datetime(2026, 12, 1), root=tmp_path)


def test_read_missing_returns_empty(tmp_path):
    assert storage.read("scada", "nowhere", root=tmp_path).empty
