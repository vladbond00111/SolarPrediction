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


# Скорочений заголовок справжнього файлу ADS (запит 06.12.2026, CAMS Radiation Service v4.6).
CAMS_CSV = """# Coding: utf-8
# File format version: 2
# Title: CAMS Radiation Service v4.6 all-sky irradiation (derived from satellite data).
# Latitude (positive North, ISO 19115): -35.4898
# Longitude (positive East, ISO 19115): 149.1427
# Time reference: Universal time (UT)
#     uom:"Wh m-2" [unit]
# noValue: nan
#
# Columns:
# 1. Observation period (ISO 8601)
# 11. Reliability. Proportion of reliable data in the summarization (0-1)
#
# Observation period;TOA;Clear sky GHI;Clear sky BHI;Clear sky DHI;Clear sky BNI;GHI;BHI;DHI;BNI;Reliability
2026-12-01T00:00:00.0/2026-12-01T00:15:00.0;300.0;220.0;170.0;50.0;230.0;200.0;150.0;50.0;210.0;1.0000
2026-12-01T00:15:00.0/2026-12-01T00:30:00.0;305.0;225.0;174.0;51.0;232.0;nan;nan;nan;nan;0.5000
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
    assert pd.isna(df.loc[1, "ghi"])  # noValue: nan


def test_cams_request_matches_ads_form():
    from datetime import date

    r = cams.request(-35.489826, 149.142704, date(2026, 11, 20), date(2026, 12, 4))
    assert r["sky_type"] == "observed_cloud"
    assert r["date"] == ["2026-11-20/2026-12-04"]
    assert r["time_step"] in {"1minute", "15minute", "1hour", "1day", "1month"}
    assert r["time_reference"] == "universal_time" and r["data_format"] == "csv"


def _cams_15min(start: str, n: int, ghi: float) -> pd.DataFrame:
    t = pd.date_range(start, periods=n, freq="15min", tz="UTC") + pd.Timedelta("15min")
    return pd.DataFrame({"time": t, "ghi": ghi, "bhi": ghi / 2, "dhi": ghi / 2, "bni": ghi})


def test_cams_hourly_labels_hour_end_and_drops_partial_hours():
    from pvfb.eval import panel

    cm = _cams_15min("2026-12-01 00:00", 6, 400.0)  # 00:15 … 01:30: одна повна година
    h = panel.cams_hourly(cm)
    assert h["time"].tolist() == [pd.Timestamp("2026-12-01 01:00", tz="UTC")]
    assert h.loc[0, "ghi"] == 400.0 and h.loc[0, "dni"] == 400.0


def test_combine_satellite_prefers_open_meteo_and_keeps_one_product_per_hour():
    from pvfb.eval import panel

    t = lambda s: pd.Timestamp(s, tz="UTC")  # noqa: E731
    om = pd.DataFrame(
        {
            "time": [t("2026-11-19 01:00")],
            "ghi": [500.0],
            "bhi": [300.0],
            "dhi": [200.0],
            "dni": [600.0],
        }
    )
    cm = panel.cams_hourly(_cams_15min("2026-11-19 00:00", 8, 520.0))  # 01:00 і 02:00
    sat = panel.combine_satellite(om, cm).set_index("time")
    assert sat.loc[t("2026-11-19 01:00"), "sat_source"] == "om"
    assert sat.loc[t("2026-11-19 01:00"), "dni_sat"] == 600.0  # складові не змішуються
    assert sat.loc[t("2026-11-19 01:00"), "ghi_cams"] == 520.0  # ряд CAMS лишається для звірки
    assert sat.loc[t("2026-11-19 02:00"), "sat_source"] == "cams"
    assert sat.loc[t("2026-11-19 02:00"), "ghi_sat"] == 520.0
    assert pd.isna(sat.loc[t("2026-11-19 02:00"), "ghi_om"])


def test_combine_satellite_without_data():
    from pvfb.eval import panel

    out = panel.combine_satellite(pd.DataFrame(), None)
    assert out.empty and "ghi_sat" in out.columns and "sat_source" in out.columns
