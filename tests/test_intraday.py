from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from pvfb import config, storage
from pvfb.eval import backtest, intraday
from pvfb.pipeline import intraday as live

D = date(2026, 12, 10)


def aest(hour, minute=0, day=D):
    t = datetime(day.year, day.month, day.day, tzinfo=config.MARKET_TZ)
    return (t + timedelta(hours=hour, minutes=minute)).astimezone(UTC)


@pytest.mark.parametrize(
    ("now", "label"),
    [
        (aest(8, 7), aest(13)),
        (aest(8, 59), aest(13)),
        (aest(9, 0), aest(14)),
        (aest(0, 0), aest(5)),
        (aest(23, 30), aest(4, day=D + timedelta(days=1))),
    ],
)
def test_target_hour_can_still_be_changed(now, label):
    assert config.intraday_target(now) == label
    assert now <= config.intraday_gate(label)
    assert config.intraday_gate(label) - now <= timedelta(hours=1)


def test_gate_is_three_hours_before_the_hour_starts():
    assert config.intraday_gate(aest(13)) == aest(9)


@pytest.fixture
def power():
    """Кожен горизонт має власне стале значення, тож видно, який запуск узято."""
    t = pd.Series(pd.date_range(aest(1), periods=24, freq="1h")).astype(storage.TIME_DTYPE)
    return {
        h: pd.concat(
            [
                pd.DataFrame({"model": m, "day": D, "time": t, "fc": v})
                for m in backtest.MAIN_MODELS
            ],
            ignore_index=True,
        )
        for h, v in (("d1", 1.0), ("early", 2.0), ("update", 3.0))
    }


def picked(power, as_of=None):
    x = intraday.compose(power, as_of)
    hour = (x["time"] - pd.Timedelta("1h")).dt.tz_convert(config.MARKET_TZ).dt.hour + 1
    return x.assign(hour=hour).pivot(index="hour", columns="model", values="fc")


def test_backtest_uses_only_runs_published_four_hours_ahead(power):
    x = picked(power)
    assert len(x) == 24 and x.notna().all().all()
    assert (x.loc[12:] == 3).all().all()  # о 07:00 вийшли всі 12z
    assert (x.loc[6:8] == 2).all().all()  # о 01:00–03:00 є лише 06z
    assert x.loc[10, "dwd_icon_global"] == 3 and x.loc[10, "ecmwf_ifs025"] == 2
    full = intraday.compose(power)
    for model, t, run in full[["model", "time", "run"]].itertuples(index=False):
        ready = config.run_available_at(config.MODELS[model], run.to_pydatetime())
        assert ready <= t - timedelta(hours=5)


def test_live_issue_covers_open_hours_with_what_is_known_now(power):
    x = picked(power, aest(4, 10))
    assert x.loc[20, "ecmwf_ifs025"] == 2  # 12z цієї моделі о 04:10 ще немає
    assert x.loc[20, "dwd_icon_global"] == 3
    # минулі години лишаються такими, як у бектесті
    pd.testing.assert_frame_equal(picked(power, aest(23)), picked(power))


def test_missing_run_falls_back_to_older_one(power):
    u = power["update"]
    power["update"] = u[u["model"] != "ecmwf_ifs"]
    x = picked(power)
    assert (x.loc[12:, "ecmwf_ifs"] == 2).all() and (x.loc[12:, "ecmwf_ifs025"] == 3).all()


def test_effective_takes_last_issue_before_gate():
    t = pd.Timestamp(aest(13))
    j = pd.DataFrame(
        {
            "time": t,
            "issued_at": pd.to_datetime([aest(9, 1), aest(4, 10), aest(8, 7)]),
            "fc": [9.0, 1.0, 2.0],
        }
    )
    assert intraday.effective(j)["fc"].tolist() == [2.0]  # 09:01 — запізно


def test_journal_appends_only_changes(monkeypatch, tmp_path):
    monkeypatch.setenv("PVFB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(live.panel, "build", lambda station: None)
    t = pd.Series(pd.date_range(aest(1), periods=24, freq="1h")).astype(storage.TIME_DTYPE)
    table = pd.DataFrame(
        {"day": D, "time": t, "d1": 1.0, "fresh": 3.0, "fc": 2.0, "p10": 1.0, "p90": 3.0}
    ).assign(runs="a=1", n_fresh=1)
    table.loc[19:, "p90"] = 0.0  # ніч
    monkeypatch.setattr(live.intraday, "forecast", lambda *a, **k: table.copy())
    first = live.issue(now=aest(4, 10))
    assert first == 11  # мітки 09–19: строк для 08:00 (04:00) минув, після 19 — ніч
    assert live.issue(now=aest(5, 10)) == 0  # нічого нового
    table["fc"] = 2.5
    assert live.issue(now=aest(6, 10)) == 9  # мітки 11–19
    j = storage.read(live.SOURCE, "royalla")
    assert len(j) == 20 and j.groupby("time").size().max() == 2
    assert intraday.effective(j).set_index("time")["fc"].loc[pd.Timestamp(aest(9))] == 2.0
    table["n_fresh"] = 0
    table["fc"] = 1.0
    assert live.issue(now=aest(6, 20)) == 0  # лише запуски D-1 — уточнення немає
