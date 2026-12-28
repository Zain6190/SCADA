"""A level rise is judged per 6 hours over the real gap between readings.

On 28 Dec 2026 a 2.30 ft rise at Tarbela over three days was reported as
"2.30 ft in 6h" and raised a CRITICAL alert.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from infrastructure.thresholds import engine as thresholds

NOW = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
ASSET = SimpleNamespace(id=1, canonical_name="Tarbela Reservoir")
LIMITS = SimpleNamespace(level_rise_watch_6h=0.5, level_rise_warning_6h=1.0, level_rise_critical_6h=2.0,
                         stale_hours_warning=72)


def reading(level, hours_ago=0, now=NOW):
    return SimpleNamespace(water_level_ft=level, observed_at=now - timedelta(hours=hours_ago))


@pytest.fixture
def previous(monkeypatch):
    def set_previous(obs):
        monkeypatch.setattr(thresholds, "_get_observation_n_hours_ago", lambda *a: obs)
    return set_previous


def evaluate(obs):
    return thresholds._eval_rate_of_change(None, ASSET, LIMITS, obs)


@pytest.mark.parametrize("before,after,hours", [
    (1451.60, 1453.90, 73),  # Tarbela 24 -> 27 Dec
    (1150.00, 1151.25, 73),  # Mangla 24 -> 27 Dec
    (1450.89, 1451.60, 24),  # Tarbela 23 -> 24 Dec
])
def test_slow_rise_over_days_raises_nothing(previous, before, after, hours):
    previous(reading(before, hours))
    assert evaluate(reading(after)) == []


@pytest.mark.parametrize("rise,hours,kind,severity", [
    (0.6, 6, "RISING_LEVEL", "WATCH"),
    (1.2, 6, "RAPID_RISE", "WARNING"),
    (2.0, 6, "RAPID_RISE", "CRITICAL"),
    (9.0, 24, "RAPID_RISE", "CRITICAL"),  # a real flood in a daily reading
])
def test_fast_rise_still_alerts(previous, rise, hours, kind, severity):
    previous(reading(1450.0, hours))
    [(got_kind, got_severity, message, value, _)] = evaluate(reading(1450.0 + rise))
    assert (got_kind, got_severity) == (kind, severity)
    assert f"{rise:.2f} ft in {hours}h" in message
    assert value == pytest.approx(rise * 6 / hours)


def test_fall_and_missing_readings_raise_nothing(previous):
    previous(reading(1450.0, 24))
    assert evaluate(reading(1440.0)) == [] and evaluate(reading(None)) == []
    previous(None)
    assert evaluate(reading(1450.0)) == []


def test_reading_without_timezone(previous):
    previous(SimpleNamespace(water_level_ft=1450.0, observed_at=(NOW - timedelta(hours=6)).replace(tzinfo=None)))
    assert evaluate(reading(1452.5))[0][1] == "CRITICAL"


def clears(alert_type, obs):
    _, value, limit = thresholds._clear_check(None, 1, alert_type, obs, LIMITS)
    return value is not None and limit is not None and value < limit


def test_rise_alert_clears_only_when_the_rise_is_slow(previous):
    previous(reading(1450.0, 24))
    assert clears("RAPID_RISE", reading(1451.0)) and clears("RISING_LEVEL", reading(1449.0))
    assert not clears("RAPID_RISE", reading(1459.0))
    previous(None)
    assert not clears("RAPID_RISE", reading(1451.0))  # nothing to compare with


def test_stale_alert_clears_when_a_new_reading_arrives():
    now = datetime.now(timezone.utc)
    assert clears("DATA_STALE", reading(1450.0, 30, now))
    assert not clears("DATA_STALE", reading(1450.0, 92, now))


def test_other_alert_types_stay_open():
    assert not clears("ML_WATER_STRESS", reading(1450.0))
