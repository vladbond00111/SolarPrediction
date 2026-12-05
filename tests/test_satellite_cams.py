import pandas as pd

from pvfb.sources import cams, satellite


def test_satellite_parse_drops_empty_hours():
    payload = {
        "hourly": {
            "time": ["2026-11-19T22:00", "2026-11-19T23:00", "2026-11-20T00:00"],
            "shortwave_radiation": [147.2, 160.8, None],
            "direct_radiation": [15.9, 8.1, None],
            "diffuse_radiation": [131.2, 152.8, None],
            "direct_normal_irradiance": [30.6, 11.7, None],
        }
    }
    df = satellite.parse(payload)
    assert df["time"].tolist() == [
        pd.Timestamp("2026-11-19 22:00", tz="UTC"),
        pd.Timestamp("2026-11-19 23:00", tz="UTC"),
    ]
    assert df["ghi"].tolist() == [147.2, 160.8]


# Формат за документацією CAMS; звірити з першим реальним файлом після реєстрації в ADS.
CAMS_CSV = """# Coding: utf-8
# Title: CAMS solar radiation time-series
# Latitude (positive North, ITRF93): -35.4898
# Time reference: Universal time (UT)
# Observation period;TOA;Clear sky GHI;Clear sky BHI;Clear sky DHI;Clear sky BNI;GHI;BHI;DHI;BNI;Reliability
2026-12-01T00:00:00.0/2026-12-01T00:15:00.0;300.0;220.0;170.0;50.0;230.0;200.0;150.0;50.0;210.0;1.000
2026-12-01T00:15:00.0/2026-12-01T00:30:00.0;305.0;225.0;174.0;51.0;232.0;0.0;0.0;0.0;0.0;0.500
"""


def test_cams_parse_converts_wh_to_mean_w_and_labels_interval_end():
    df = cams.parse(CAMS_CSV, pd.Timedelta("15min"))
    assert df["time"].tolist() == [
        pd.Timestamp("2026-12-01 00:15", tz="UTC"),
        pd.Timestamp("2026-12-01 00:30", tz="UTC"),
    ]
    assert df.loc[0, "ghi"] == 800.0  # 200 Wh/m² за 15 хв = 800 W/m²
    assert df.loc[0, "ghi_cs"] == 880.0
    assert df.loc[1, "reliability"] == 0.5


def test_cams_request_matches_ads_form():
    from datetime import date

    r = cams.request(-35.489826, 149.142704, date(2026, 11, 20), date(2026, 12, 4))
    assert r["sky_type"] == "observed_cloud"
    assert r["date"] == ["2026-11-20/2026-12-04"]
    assert r["time_step"] in {"1minute", "15minute", "1hour", "1day", "1month"}
    assert r["time_reference"] == "universal_time" and r["data_format"] == "csv"
