from datetime import UTC, date, datetime

import pytest

from pvfb import config


def test_royalla_station():
    s = config.get_station("royalla")
    assert s.duid == "ROYALLA1"
    assert s.market_tz == "Etc/GMT-10"
    assert abs(s.azimuth_pvlib_deg) <= 10  # північ у pvlib (0)
    with pytest.raises(KeyError):
        config.get_station("nope")


@pytest.mark.parametrize(
    ("day", "regime", "exclude"),
    [
        (date(2024, 1, 1), "A", False),
        (date(2025, 8, 12), "A", False),
        (date(2025, 8, 13), "transition", True),
        (date(2025, 9, 3), "transition", True),
        (date(2025, 9, 4), "B", False),
        (date(2026, 12, 6), "B", False),
    ],
)
def test_regimes(day, regime, exclude):
    r = config.get_station("royalla").regime_on(day)
    assert r is not None and r.name == regime and r.exclude is exclude


def test_regimes_cover_without_gaps():
    regimes = config.get_station("royalla").regimes
    for a, b in zip(regimes, regimes[1:], strict=False):
        assert (b.start - a.end).days == 1


def test_d1_timeline():
    d = date(2026, 12, 8)
    start, end = config.target_window_utc(d)
    assert start == datetime(2026, 12, 7, 14, tzinfo=UTC)  # 00:00 AEST
    assert end == datetime(2026, 12, 8, 14, tzinfo=UTC)
    assert config.issue_time_utc(d) == datetime(2026, 12, 7, 1, tzinfo=UTC)  # 11:00 AEST D-1
    assert config.d1_run_utc(d) == datetime(2026, 12, 6, 12, tzinfo=UTC)  # 12z D-2


@pytest.mark.parametrize("model", list(config.MODELS.values()), ids=lambda m: m.id)
def test_d1_run_is_available_before_issue(model):
    d = date(2026, 12, 8)
    assert config.run_available_at(model, config.d1_run_utc(d)) < config.issue_time_utc(d)


def test_update_timeline():
    d = date(2026, 12, 8)
    assert config.update_run_utc(d) == datetime(2026, 12, 7, 12, tzinfo=UTC)  # 12z D-1
    assert config.update_run_utc(d) == config.d1_run_utc(date(2026, 12, 9))  # той самий запуск
    assert config.update_issue_utc(d) == datetime(2026, 12, 7, 21, tzinfo=UTC)  # 07:00 AEST D
    assert config.run_for(d, "d1") == config.d1_run_utc(d)
    assert config.run_for(d, "update") == config.update_run_utc(d)


@pytest.mark.parametrize("model", list(config.MODELS.values()), ids=lambda m: m.id)
def test_update_run_is_available_before_issue(model):
    d = date(2026, 12, 8)
    assert config.run_available_at(model, config.update_run_utc(d)) < config.update_issue_utc(d)
