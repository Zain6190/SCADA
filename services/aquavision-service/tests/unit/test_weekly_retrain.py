import pytest

from scheduler import main as sched


@pytest.mark.parametrize("value,jobs", [(None, 0), ("false", 0), ("true", 2)])
def test_installed_models_are_not_replaced_unless_asked(monkeypatch, value, jobs):
    monkeypatch.setattr(sched, "schedule", sched.schedule.Scheduler())
    monkeypatch.delenv("WEEKLY_RETRAIN", raising=False)
    if value:
        monkeypatch.setenv("WEEKLY_RETRAIN", value)
    assert sched.schedule_weekly_retrain() is bool(jobs)
    assert len(sched.schedule.jobs) == jobs
