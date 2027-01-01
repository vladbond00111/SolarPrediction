from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from pvfb import config
from pvfb.eval import backtest
from pvfb.model import correction

MEMBERS = ["a", "b"]
START = date(2026, 4, 5)
N_DAYS = 75


@pytest.fixture(scope="module")
def data():
    """Дві моделі, що завжди занижують факт на 1 МВт удень."""
    t0 = pd.Timestamp(START, tz=config.MARKET_TZ)
    t = pd.date_range(t0 + pd.Timedelta("1h"), periods=24 * N_DAYS, freq="1h").tz_convert("UTC")
    local = (t - pd.Timedelta("1ns")).tz_convert(config.MARKET_TZ)
    shape = np.clip(np.sin((local.hour - 6) / 12 * np.pi), 0, None)
    base = 6 * shape * np.random.default_rng(0).uniform(0.4, 1.0, len(t))
    frames = [
        pd.DataFrame({"model": m, "day": local.date, "time": t, "fc": base + k})
        for m, k in (("a", -0.1), ("b", 0.1), ("ensemble", 0.0))
    ]
    fc = pd.concat(frames, ignore_index=True)
    panel = pd.DataFrame({"time": t, "mw": base + (shape > 0), "qc_ok": True})
    return fc, panel


def run(fc, panel, days=None):
    out = correction.correct(fc, panel, MEMBERS, days=days)
    return out.set_index(["model", "time"])["fc"].sort_index()


def test_removes_systematic_error_after_warmup(data):
    fc, panel = data
    out = correction.correct(fc, panel, MEMBERS)
    assert out["day"].min() == START + timedelta(days=correction.WARMUP_DAYS)
    ens = fc[fc["model"] == "ensemble"]
    x = out.merge(panel, on="time").merge(ens[["time", "fc"]], on="time", suffixes=("", "_ens"))
    noon = x[x["fc_ens"] > 1.5]
    before = (noon["fc_ens"] - noon["mw"]).abs().mean()
    after = (noon["fc"] - noon["mw"]).abs().groupby(noon["model"]).mean()
    assert before == pytest.approx(1.0)
    assert after[correction.HOURLY] < 0.05 and after[correction.LGBM] < 0.3
    night = x[x["time"].dt.tz_convert(config.MARKET_TZ).dt.hour < 4]
    assert (night["fc"] == night["fc_ens"]).all()


def test_uses_only_facts_known_at_issue_time(data):
    """Факт за D-1 і пізніше не змінює прогноз на D, а факт за D-2 — змінює."""
    fc, panel = data
    d = START + timedelta(days=correction.WARMUP_DAYS + correction.REFIT_DAYS)  # доба перенавчання
    day = backtest.market_day(panel["time"])
    ref = run(fc, panel, [d])
    future = panel.assign(mw=panel["mw"].where(day < d - timedelta(days=1), 9.0))
    pd.testing.assert_series_equal(run(fc, future, [d]), ref)
    known = panel.assign(mw=panel["mw"].where(day != d - timedelta(days=2), 9.0))
    changed = run(fc, known, [d])
    for m in correction.MODELS:
        assert not np.allclose(changed[m], ref[m])


def test_bad_hours_are_not_learned(data):
    fc, panel = data
    d = START + timedelta(days=correction.WARMUP_DAYS + 3)
    bad = backtest.market_day(panel["time"]) == START + timedelta(days=50)
    a = panel.assign(qc_ok=~bad)
    b = a.assign(mw=a["mw"].where(~bad, 0.0))
    pd.testing.assert_series_equal(run(fc, a, [d]), run(fc, b, [d]))


def test_subset_of_days_matches_full_run(data):
    """Щогодинний експорт (3 доби) і повний дають однакові числа."""
    fc, panel = data
    days = [START + timedelta(days=N_DAYS - k) for k in (3, 2, 1)]
    full = correction.correct(fc, panel, MEMBERS)
    full = full[full["day"].isin(days)].set_index(["model", "time"])["fc"].sort_index()
    pd.testing.assert_series_equal(run(fc, panel, days), full)


def test_missing_member_still_gets_forecast(data):
    fc, panel = data
    d = START + timedelta(days=N_DAYS - 1)
    fc = fc[~((fc["model"] == "b") & (fc["day"] == d))]
    out = run(fc, panel, [d])
    assert len(out) == 48 and out.notna().all()


def test_comparison_uses_common_hours(data):
    fc, panel = data
    ev = pd.concat([fc, correction.correct(fc, panel, MEMBERS)], ignore_index=True)
    ev = ev.merge(panel, on="time").assign(daylight=True, cap=12.4)
    r = backtest.correction_comparison(ev, START, START + timedelta(days=N_DAYS))["models"]
    assert r["n_hours"].nunique() == 1
    assert r.loc["ensemble", "gain_pct"] == 0
    assert (r.loc[list(correction.MODELS), "gain_lo"] > 0).all()


def test_update_comparison_adds_corrected_rows(data):
    """Таблиця — на спільних годинах після розгону корекції, місяці — на всьому періоді."""
    fc, panel = data
    ens = fc[fc["model"] == "ensemble"]
    d1 = pd.concat([ens.assign(model=m) for m in [*backtest.MAIN_MODELS, "ensemble"]])
    upd = d1.assign(fc=d1["fc"] + 0.5 * (d1["fc"] > 0))  # оновлення вдвічі точніше
    panel = panel.assign(daylight=True)
    end = START + timedelta(days=N_DAYS)
    d1, upd = (backtest.with_correction(x, panel) for x in (d1, upd))
    r = backtest.update_comparison(panel, START, end, d1=d1, update=upd)
    m = r["models"]
    assert set(correction.MODELS) <= set(m.index) and m["n_hours"].nunique() == 1
    assert m["start"].iloc[0] == START + timedelta(days=correction.WARMUP_DAYS)
    assert m.loc["ensemble", "gain_pct"] == pytest.approx(50, abs=1)
    assert m.loc[correction.LGBM, "nmae_pct_update"] < m.loc["ensemble", "nmae_pct_update"]
    assert r["ensemble_monthly"].columns[0] == "2026-04"


def test_band_covers_target_share_and_brackets_p50(data):
    """Шум ±1 МВт: смуга тримає P50 усередині й накриває приблизно 80 % годин."""
    fc, panel = data
    noise = np.random.default_rng(3).uniform(-1, 1, len(panel))
    panel = panel.assign(mw=(panel["mw"] + noise * (panel["mw"] > 1.5)).clip(lower=0))
    full = pd.concat([fc, correction.correct(fc, panel, MEMBERS)], ignore_index=True)
    b = correction.band(full, panel, MEMBERS)
    x = b.merge(full[full["model"] == correction.LGBM][["time", "fc"]], on="time")
    assert len(x) == len(b) == 24 * (N_DAYS - correction.WARMUP_DAYS)
    assert (x["p10"] <= x["fc"]).all() and (x["fc"] <= x["p90"]).all()
    x = x.merge(panel, on="time")
    day = x[x["fc"] > 3]
    assert 0.6 < day["mw"].between(day["p10"], day["p90"]).mean() < 0.95
    night = x[x["time"].dt.tz_convert(config.MARKET_TZ).dt.hour < 4]
    assert (night["p90"] == 0).all()


def test_band_uses_only_known_facts_and_matches_live_subset(data):
    fc, panel = data
    full = pd.concat([fc, correction.correct(fc, panel, MEMBERS)], ignore_index=True)
    d = START + timedelta(days=correction.WARMUP_DAYS + correction.REFIT_DAYS)
    ref = correction.band(full, panel, MEMBERS, days=[d])
    future = panel.assign(
        mw=panel["mw"].where(backtest.market_day(panel["time"]) < d - timedelta(days=1), 9.0)
    )
    pd.testing.assert_frame_equal(correction.band(full, future, MEMBERS, days=[d]), ref)
    every = correction.band(full, panel, MEMBERS)
    pd.testing.assert_frame_equal(every[every["day"] == d].reset_index(drop=True), ref)
