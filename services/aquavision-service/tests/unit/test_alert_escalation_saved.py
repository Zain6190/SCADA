"""Auto-escalation must reach the database, not only the log.

Uses a real (SQLite) database: a mocked session cannot show that the change
is lost when the session closes without a commit.
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from infrastructure.db.models import WaterAlertAuditLog, WaterOperationalAlert
from infrastructure.thresholds import engine as thresholds


@compiles(JSONB, "sqlite")
def _jsonb(element, compiler, **kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _bigint(element, compiler, **kw):
    return "INTEGER"  # needed for SQLite autoincrement


@pytest.fixture
def make_session(tmp_path):
    db = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}").execution_options(
        schema_translate_map={"aquavision": None}
    )
    for model in (WaterOperationalAlert, WaterAlertAuditLog):
        model.__table__.create(db)
    factory = sessionmaker(bind=db, autoflush=False)
    yield factory
    db.dispose()


def run_cycle(factory):
    """Same session handling as evaluate_all_assets: open a session, escalate, close."""
    session = factory()
    try:
        return len(thresholds._check_escalation(session))
    finally:
        session.close()


def add_alert(factory, severity, hours_old, status="NEW"):
    with factory() as s:
        alert = WaterOperationalAlert(
            asset_id=1, alert_type="RISING_LEVEL", severity=severity, message="m",
            status=status, created_at=datetime.utcnow() - timedelta(hours=hours_old),
        )
        s.add(alert)
        s.commit()
        return alert.id


def read(factory, alert_id):
    with factory() as s:
        alert = s.get(WaterOperationalAlert, alert_id)
        audits = s.execute(select(WaterAlertAuditLog.action)).scalars().all()
        return alert.status, alert.escalated_at, audits


def test_escalation_survives_session_close(make_session):
    alert_id = add_alert(make_session, "WARNING", 7)
    assert run_cycle(make_session) == 1
    status, escalated_at, audits = read(make_session, alert_id)
    assert status == "ESCALATED"
    assert escalated_at is not None
    assert audits == ["ESCALATED"]
    # Second cycle: already escalated, so no repeat and no second audit row.
    assert run_cycle(make_session) == 0
    assert read(make_session, alert_id)[2] == ["ESCALATED"]


@pytest.mark.parametrize("severity", ["WATCH", "Watch", "ADVISORY"])
def test_informational_alerts_stay_new_for_auto_close(make_session, severity):
    alert_id = add_alert(make_session, severity, 30)
    assert run_cycle(make_session) == 0
    assert read(make_session, alert_id) == ("NEW", None, [])


def test_recent_and_acknowledged_alerts_untouched(make_session):
    recent = add_alert(make_session, "WARNING", 1)
    acked = add_alert(make_session, "WARNING", 30, status="ACKNOWLEDGED")
    assert run_cycle(make_session) == 0
    assert read(make_session, recent)[0] == "NEW"
    assert read(make_session, acked)[0] == "ACKNOWLEDGED"
