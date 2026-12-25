"""Stress-alert mutations: POST /water/stress-alerts/{id}/ack|resolve must
require AQUAVISION_ACKNOWLEDGE_ALERT (same guard as the OT command posts and
the operational alert actions), while the GET list stays open."""
import sys
from datetime import date
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[2]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from infrastructure.auth import rbac
from infrastructure.auth.jwt import create_token
from infrastructure.db.engine import get_session
from infrastructure.db.models import (
    Permission,
    Region,
    Role,
    RolePermission,
    User,
    UserRegionScope,
    UserRole,
    WaterAlert,
)
from presentation.http.routers import stress_alerts

GUARDED_POSTS = ("/stress-alerts/{alert_id}/ack", "/stress-alerts/{alert_id}/resolve")
READ_GETS = ("/stress-alerts",)


def _make_session():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    def _register_gis(dbapi_conn, _record):
        dbapi_conn.create_function("AsEWKB", 1, lambda v: v)

    event.listen(engine, "connect", _register_gis)
    with engine.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS shared"))
        conn.execute(text("ATTACH DATABASE ':memory:' AS aquavision"))
        region_cols = ", ".join(f'"{c.name}" TEXT' for c in Region.__table__.columns)
        conn.execute(text(f'CREATE TABLE shared.regions ({region_cols})'))
    for table in (
        User.__table__,
        Role.__table__,
        Permission.__table__,
        UserRole.__table__,
        RolePermission.__table__,
        UserRegionScope.__table__,
        WaterAlert.__table__,
    ):
        table.create(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add(Permission(id=1, name="AQUAVISION_ACKNOWLEDGE_ALERT"))
    session.add(Permission(id=2, name="AQUAVISION_READ"))
    session.add(Role(id=1, name="admin"))
    session.add(Role(id=5, name="viewer"))
    session.add(RolePermission(role_id=1, permission_id=1))
    session.add(RolePermission(role_id=1, permission_id=2))
    session.add(RolePermission(role_id=5, permission_id=2))
    for uid, rname, rid in ((11, "admin", 1), (15, "viewer", 5)):
        session.add(User(id=uid, name=rname, email=f"{rname}@stress.test", password_hash="x"))
        session.add(UserRole(user_id=uid, role_id=rid))
        session.add(UserRegionScope(id=uid, user_id=uid, scope_type="NATIONAL", is_active=True))
    session.add(
        WaterAlert(
            id=1,
            region_id=1,
            week_start_date=date(2026, 9, 20),
            alert_type="WAI_SEVERE",
            severity="Severe",
            status="New",
        )
    )
    session.execute(text("INSERT INTO shared.regions (id, name) VALUES (1, 'Test Region')"))
    session.commit()
    return session


def _token(uid: int, role_name: str) -> str:
    return create_token(str(uid), role_name, role_name, [role_name])


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: None)
    session = _make_session()
    app = FastAPI()
    app.include_router(stress_alerts.router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def test_posts_declare_guard():
    routes = {r.path: r for r in stress_alerts.router.routes}
    for path in GUARDED_POSTS:
        route = routes[path]
        assert "POST" in route.methods, path
        assert any(d.dependency is stress_alerts.STRESS_ACK_GUARD for d in route.dependencies), path


def test_get_stays_open():
    routes = {r.path: r for r in stress_alerts.router.routes}
    for path in READ_GETS:
        assert not any(
            d.dependency is stress_alerts.STRESS_ACK_GUARD for d in routes[path].dependencies
        ), path


def test_no_token_returns_401(client):
    for path in GUARDED_POSTS:
        resp = client.post(path, json={"performed_by": "anon"})
        assert resp.status_code == 401, path


def test_viewer_denied_403(client):
    headers = {"Authorization": f"Bearer {_token(15, 'viewer')}"}
    for path in GUARDED_POSTS:
        resp = client.post(path, json={"performed_by": "viewer"}, headers=headers)
        assert resp.status_code == 403, path


def test_admin_ack_and_resolve_pass(client):
    headers = {"Authorization": f"Bearer {_token(11, 'admin')}"}
    ack = client.post("/stress-alerts/1/ack", json={"performed_by": "admin"}, headers=headers)
    assert ack.status_code == 200
    assert ack.json()["status"] == "Acknowledged"
    res = client.post("/stress-alerts/1/resolve", json={"performed_by": "admin"}, headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == "Resolved"
