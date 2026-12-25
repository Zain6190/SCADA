"""Advisory locks must be released on the connection that took them.

Regression: the lock was taken through the job's Session, which returns its
connection to the pool on commit, so pg_advisory_unlock ran on a different
connection, returned false, and left the lock stuck on an idle pooled one.
"""
import infrastructure.db.engine as db_engine
import scheduler.main as sched


class FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class FakeConn:
    def __init__(self, lock_ok=True, unlock_ok=True):
        self.lock_ok = lock_ok
        self.unlock_ok = unlock_ok
        self.sql = []
        self.closed = False
        self.invalidated = False

    def execute(self, stmt, params=None):
        q = str(stmt)
        self.sql.append(q)
        if "pg_try_advisory_lock" in q:
            return FakeResult(self.lock_ok)
        if "pg_advisory_unlock" in q:
            return FakeResult(self.unlock_ok)
        return FakeResult(None)

    def commit(self):
        pass

    def invalidate(self):
        self.invalidated = True

    def close(self):
        self.closed = True


class FakeEngine:
    def __init__(self, conns):
        self._conns = list(conns)
        self.handed_out = []

    def connect(self):
        c = self._conns.pop(0)
        self.handed_out.append(c)
        return c


def _use_engine(monkeypatch, *conns):
    eng = FakeEngine(conns)
    monkeypatch.setattr(db_engine, "engine", eng)
    monkeypatch.setattr(sched, "_lock_conns", {})
    return eng


def test_unlock_runs_on_the_locking_connection(monkeypatch):
    lock_conn = FakeConn()
    _use_engine(monkeypatch, lock_conn)
    job_session = FakeConn()  # the job's own session: must never carry the lock

    assert sched.acquire_pipeline_lock(job_session, "FFD") is True
    sched.release_pipeline_lock(job_session, "FFD")

    assert any("pg_try_advisory_lock" in q for q in lock_conn.sql)
    assert any("pg_advisory_unlock" in q for q in lock_conn.sql)
    assert not any("advisory" in q for q in job_session.sql)
    assert lock_conn.closed and not lock_conn.invalidated


def test_not_acquired_closes_connection_and_release_is_noop(monkeypatch):
    busy = FakeConn(lock_ok=False)
    _use_engine(monkeypatch, busy)

    assert sched.acquire_pipeline_lock(None, "FFD") is False
    assert busy.closed
    sched.release_pipeline_lock(None, "FFD")  # must not unlock anything
    assert not any("pg_advisory_unlock" in q for q in busy.sql)


def test_unconfirmed_unlock_discards_the_connection(monkeypatch):
    lock_conn = FakeConn(unlock_ok=False)
    _use_engine(monkeypatch, lock_conn)

    assert sched.acquire_pipeline_lock(None, "IRSA") is True
    sched.release_pipeline_lock(None, "IRSA")

    # not returned to the pool with the lock still on it
    assert lock_conn.invalidated and lock_conn.closed
