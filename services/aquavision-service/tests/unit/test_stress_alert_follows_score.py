"""An open water stress alert follows the current score.

Eleven alerts raised on 26 Sep 2026 were still open in December with their
September scores, although four stations had recovered.
"""
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from infrastructure.db.models import WaterAlertAuditLog, WaterOperationalAlert
from ml.models.prediction_v2 import AquaVisionPredictionModel, _compute_water_stress_from_wai


@compiles(JSONB, "sqlite")
def _jsonb(element, compiler, **kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _bigint(element, compiler, **kw):
    return "INTEGER"


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'a.db'}").execution_options(
        schema_translate_map={"aquavision": None}
    )
    for model in (WaterOperationalAlert, WaterAlertAuditLog):
        model.__table__.create(engine)
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


def add(db, score=6.0, status="ESCALATED", alert_type="ML_WATER_STRESS", asset_id=3):
    with db() as s:
        alert = WaterOperationalAlert(
            asset_id=asset_id, alert_type=alert_type, severity="CRITICAL", status=status,
            message="old text", triggered_value=score, created_at=datetime(2026, 9, 26),
        )
        s.add(alert)
        s.commit()
        return alert.id


def forecast(db, score, lead_time=7):
    """One forecast pass, in its own session as the API does it."""
    with db() as s:
        model = AquaVisionPredictionModel.__new__(AquaVisionPredictionModel)
        model.session = s
        model._generate_alerts(3, "Chashma Barrage", lead_time, SimpleNamespace(
            water_stress=_compute_water_stress_from_wai(score),
            flood_risk=SimpleNamespace(value=0, category="No Risk"),
            rainfall=SimpleNamespace(value_mm=0, probability=0),
        ))


def alerts(db):
    with db() as s:
        return s.scalars(select(WaterOperationalAlert).order_by(WaterOperationalAlert.id)).all()


def actions(db):
    with db() as s:
        return [e.action for e in s.scalars(select(WaterAlertAuditLog).order_by(WaterAlertAuditLog.id))]


def test_recovered_station_closes_its_alert(db):
    add(db)
    forecast(db, 66)
    [alert] = alerts(db)
    assert alert.status == "RESOLVED" and alert.resolved_at is not None
    assert float(alert.triggered_value) == 6 and alert.message == "old text"  # history stays as raised
    assert actions(db) == ["AUTO_CLEARED"]


def test_still_critical_shows_the_current_score_once(db):
    add(db)
    for lead_time in (3, 7, 14):
        forecast(db, 36, lead_time)
    [alert] = alerts(db)
    assert alert.status == "ESCALATED" and alert.severity == "CRITICAL"
    assert float(alert.triggered_value) == 36 and "36/100" in alert.message
    assert actions(db) == ["SCORE_UPDATED"]


@pytest.mark.parametrize("score,status", [(40, "ESCALATED"), (41, "RESOLVED")])
def test_limit_matches_the_one_that_raises_the_alert(db, score, status):
    add(db)
    forecast(db, score)
    assert [a.status for a in alerts(db)] == [status]


def test_no_score_changes_nothing(db):
    add(db)
    forecast(db, None)
    assert [a.status for a in alerts(db)] == ["ESCALATED"] and actions(db) == []


def test_other_alerts_are_not_touched(db):
    add(db, alert_type="RAPID_RISE")
    add(db, asset_id=4)
    add(db, status="RESOLVED")
    forecast(db, 66)
    assert [a.status for a in alerts(db)] == ["ESCALATED", "ESCALATED", "RESOLVED"] and actions(db) == []


def test_new_low_score_after_recovery_raises_a_new_alert(db):
    add(db)
    forecast(db, 66)
    forecast(db, 30)
    assert [a.status for a in alerts(db)] == ["RESOLVED", "NEW"]
