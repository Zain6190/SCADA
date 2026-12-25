"""Phase 1: single ingestion owner.

- API background ingestion is off by default (local scheduler owns ingestion).
- pipeline_lock holds the advisory lock on a dedicated connection, checks
  the unlock result, and always closes the connection.
- Run statuses are honest: stored=0 is SKIPPED, 0 models trained is FAILED.
- /health/live reports commit/environment from deploy env vars.
"""
import logging

import pytest

from scheduler.main import (
    count_run_status,
    ingestion_run_status,
    pipeline_lock,
    training_run_status,
)


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class FakeLockConnection:
    """Records lock/unlock SQL; returns queued scalar results in order."""

    def __init__(self, scalars):
        self._scalars = list(scalars)
        self.statements = []
        self.closed = False
        self.committed = False

    def execute(self, stmt, params=None):
        self.statements.append(str(stmt))
        return _Result(self._scalars.pop(0))

    def commit(self):  # must never be called on the lock connection
        self.committed = True

    def close(self):
        self.closed = True


def test_pipeline_lock_acquires_unlocks_and_closes():
    conn = FakeLockConnection([True, True])
    with pipeline_lock("IRSA", connection_factory=lambda: conn) as acquired:
        assert acquired is True
        # Lock still held inside the block: no unlock, no commit, not closed.
        assert len(conn.statements) == 1
        assert "pg_try_advisory_lock" in conn.statements[0]
        assert not conn.closed and not conn.committed
    assert "pg_advisory_unlock" in conn.statements[1]
    assert conn.closed and not conn.committed


def test_pipeline_lock_not_acquired_never_unlocks():
    conn = FakeLockConnection([False])
    with pipeline_lock("FFD", connection_factory=lambda: conn) as acquired:
        assert acquired is False
    assert len(conn.statements) == 1  # no unlock attempt for a lock we don't hold
    assert conn.closed


def test_pipeline_lock_unlocks_on_exception():
    conn = FakeLockConnection([True, True])
    with pytest.raises(RuntimeError):
        with pipeline_lock("ML", connection_factory=lambda: conn):
            raise RuntimeError("job blew up")
    assert "pg_advisory_unlock" in conn.statements[1]
    assert conn.closed


def test_pipeline_lock_failed_unlock_is_logged(caplog):
    conn = FakeLockConnection([True, False])  # unlock: this backend held nothing
    with caplog.at_level(logging.ERROR, logger="scheduler"):
        with pipeline_lock("IRSA", connection_factory=lambda: conn) as acquired:
            assert acquired is True
    assert conn.closed
    assert any("pg_advisory_unlock" in r.message for r in caplog.records)


@pytest.mark.parametrize(
    "result,expected",
    [
        ({"stored": 11, "skipped": 0, "fetch_status": "SUCCESS"}, "SUCCESS"),
        ({"stored": 0, "skipped": 23, "duplicate": True, "fetch_status": "SUCCESS"}, "SKIPPED"),
        ({"stored": 0, "skipped": 0, "fetch_status": "SUCCESS"}, "SKIPPED"),
        ({"error": "boom", "fetch_status": "FAILED"}, "FAILED"),
        ({"stored": 0, "fetch_status": "FAILED", "error": "no bulletin"}, "FAILED"),
    ],
)
def test_ingestion_run_status_is_honest(result, expected):
    status, reason = ingestion_run_status(result)
    assert status == expected
    assert reason  # always a human-readable reason for the run record


@pytest.mark.parametrize(
    "trained,total,expected",
    [(0, 12, "FAILED"), (0, 0, "FAILED"), (5, 12, "PARTIAL_SUCCESS"), (12, 12, "SUCCESS")],
)
def test_training_run_status(trained, total, expected):
    assert training_run_status(trained, total)[0] == expected


@pytest.mark.parametrize("count,expected", [(0, "SKIPPED"), (None, "SKIPPED"), (42, "SUCCESS")])
def test_count_run_status(count, expected):
    assert count_run_status(count, "forecast rows")[0] == expected


def test_api_background_ingestion_defaults_off(monkeypatch):
    monkeypatch.delenv("API_BACKGROUND_INGESTION", raising=False)
    from config.settings import Settings

    assert Settings(_env_file=None).API_BACKGROUND_INGESTION is False


def test_health_live_reports_commit_and_environment(monkeypatch):
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "abc1234")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    from presentation.http.routers.health import liveness

    assert liveness() == {
        "status": "alive",
        "commit": "abc1234",
        "environment": "production",
    }
