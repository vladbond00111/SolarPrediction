from datetime import UTC, datetime

import pandas as pd

from pvfb.pipeline import forecasts
from pvfb.sources import openmeteo

RUN = datetime(2026, 12, 3, 12, tzinfo=UTC)


def payload(models):
    h = {"time": ["2026-12-03T12:00", "2026-12-03T13:00"]}
    for m in models:
        for v in openmeteo.VARIABLES:
            h[f"{v}_{m}"] = [None, 1.0]
    return {"hourly": h}


def test_parse_multi_model_long_format():
    df = openmeteo.parse(
        payload(["ecmwf_ifs", "dwd_icon_global"]), RUN, ["ecmwf_ifs", "dwd_icon_global"]
    )
    assert set(df["model"]) == {"ecmwf_ifs", "dwd_icon_global"}
    assert len(df) == 4
    assert (df["run"] == pd.Timestamp(RUN)).all()
    assert df.columns[:3].tolist() == ["model", "run", "time"]


def test_parse_drops_models_without_radiation():
    p = payload(["ecmwf_ifs"])
    p["hourly"]["shortwave_radiation_kma_gdps"] = [None, None]
    df = openmeteo.parse(p, RUN, ["ecmwf_ifs", "kma_gdps"])
    assert set(df["model"]) == {"ecmwf_ifs"}


def test_parse_single_model_unsuffixed_keys():
    p = {"hourly": {"time": ["2026-12-03T13:00"], **{v: [2.0] for v in openmeteo.VARIABLES}}}
    df = openmeteo.parse(p, RUN, ["ecmwf_ifs"])
    assert df.loc[0, "ghi"] == 2.0


def test_models_for_respects_single_runs_start():
    assert forecasts.models_for(datetime(2025, 6, 1, 12, tzinfo=UTC)) == ["ecmwf_ifs"]
    assert len(forecasts.models_for(datetime(2026, 12, 3, 12, tzinfo=UTC))) == 8
