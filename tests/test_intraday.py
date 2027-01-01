from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from pvfb import config, storage
from pvfb.eval import backtest, intraday
from pvfb.pipeline import export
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


def journal_row(label, issued, fc, runs="new"):
    row = {"time": label, "issued_at": issued, "d1": 5.0, "fresh": fc, "fc": fc}
    return {**row, "p10": fc - 1, "p90": fc + 1, "runs": runs, "n_fresh": 7}


def frame(rows):
    df = pd.DataFrame(rows)
    for c in {"time", "issued_at"} & set(df.columns):
        df[c] = pd.to_datetime(df[c], utc=True).astype(storage.TIME_DTYPE)
    return df


def test_live_quality_counts_missed_late_and_stale_hours():
    """4 світлі години: вчасно, зі старим запуском, із запізненням і зовсім без видачі."""
    labels = [aest(h) for h in (12, 13, 14, 15)]
    j = frame(
        [
            journal_row(labels[0], aest(7, 7), 6.0),
            journal_row(labels[1], aest(1, 7), 7.0, runs="old"),
            journal_row(labels[2], aest(10, 1), 6.0),
        ]
    )
    panel = frame({"time": labels, "mw": 6.0, "qc_ok": True, "daylight": True})
    replay = frame([{"time": t, "runs": "new"} for t in labels])
    q = intraday.journal_quality(j, replay, panel, D)
    assert (q["n_hours"], q["issued"], q["on_plan"], q["n_scored"]) == (4, 2, 1, 2)
    assert q["d1"] == pytest.approx(100 / 12.4) and q["fc"] == pytest.approx(50 / 12.4)
    assert intraday.journal_quality(j, replay, panel, D - timedelta(days=1)) is None


def test_day_page_uses_replay_only_before_the_journal_starts():
    before = D - timedelta(days=1)
    replay = frame([journal_row(aest(12, day=d), None, 9.0) for d in (before, D)])
    replay = replay.drop(columns="issued_at").assign(day=[before, D])
    j = frame([journal_row(aest(13), aest(7, 7), 6.0)])
    x = export.refined_hours(replay, j)
    assert x[["day", "fc"]].values.tolist() == [[before, 9.0], [D, 6.0]]
    assert x["issued_at"].isna().tolist() == [True, False]


def test_live_energy_keeps_day_ahead_where_not_refined():
    t = pd.Series([aest(12), aest(13)])
    d1 = frame({"model": "ens_lgbm", "day": D, "time": t, "fc": [5.0, 5.0]})
    j = frame([journal_row(aest(13), aest(7, 7), 6.0), journal_row(aest(12), aest(9), 1.0)])
    x = export.intraday_live(j, d1, [D])
    assert x["mw"] == [6.0] and x["energy"] == {D.isoformat(): 11.0}
    assert export.intraday_live(j.iloc[:0], d1, [D]) is None
