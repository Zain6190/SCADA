"""Soft OT control-plane RBAC: POST /ot/{tick,anchor,hmi/setpoint,hmi/fault}
must require AQUAVISION_ACKNOWLEDGE_ALERT (operator tier and above) plus an
active geographic scope, while read endpoints stay open. Mirrors the
APPROVE_GUARD pattern in presentation/http/routers/registry.py."""
import asyncio
import sys
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[2]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from infrastructure.auth import rbac
from infrastructure.auth.jwt import create_token
from infrastructure.db.engine import get_session
from infrastructure.db.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRegionScope,
    UserRole,
)
from presentation.http.routers import ot

GUARDED_POSTS = ("/ot/tick", "/ot/anchor", "/ot/hmi/setpoint", "/ot/hmi/fault", "/ot/replay/rewind")
READ_GETS = ("/ot/devices", "/ot/tags", "/ot/commands", "/ot/process-view", "/ot/status")

PERMISSIONS = {
    1: "AQUAVISION_ACKNOWLEDGE_ALERT",
    2: "AQUAVISION_READ",
    3: "AQUAVISION_ANALYZE",
    4: "AQUAVISION_EXPORT",
}
ROLES = {
    1: "admin",
    2: "water_supervisor",
    3: "field_officer",
    4: "aquavision_analyst",
    5: "viewer",
}
ROLE_PERMS = {
    1: {1, 2},
    2: {1, 2},
    3: {1, 2},
    4: {2, 3, 4},
    5: {2},
}
REQUEST_BODY = {
    "/ot/tick": None,
    "/ot/anchor": None,
    "/ot/hmi/setpoint": {"asset_id": 1, "value": 50},
    "/ot/hmi/fault": {"asset_id": 1, "kind": "comms_down"},
    "/ot/replay/rewind": None,
}


def _uid(role_id: int) -> int:
    return 100 + role_id


def _make_session(*, grants: bool = True):
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    with engine.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS shared"))
    for table in (
        User.__table__,
        Role.__table__,
        Permission.__table__,
        UserRole.__table__,
        RolePermission.__table__,
        UserRegionScope.__table__,
    ):
        table.create(bind=engine)
    session = sessionmaker(bind=engine)()
    for pid, name in PERMISSIONS.items():
        session.add(Permission(id=pid, name=name))
    for rid, name in ROLES.items():
        session.add(Role(id=rid, name=name))
    for rid, pids in ROLE_PERMS.items():
        for pid in pids:
            session.add(RolePermission(role_id=rid, permission_id=pid))
    for rid, rname in ROLES.items():
        uid = _uid(rid)
        session.add(User(id=uid, name=rname, email=f"{rname}@rbac.test", password_hash="x"))
        session.add(UserRole(user_id=uid, role_id=rid))
        if grants:
            session.add(UserRegionScope(id=uid, user_id=uid, scope_type="NATIONAL", is_active=True))
    session.commit()
    return session


def _token(role_name: str) -> str:
    uid = _uid(next(rid for rid, name in ROLES.items() if name == role_name))
    return create_token(str(uid), role_name, role_name, [role_name])


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: None)
    session = _make_session()
    app = FastAPI()
    app.include_router(ot.router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def test_command_posts_declare_guard():
    routes = {r.path: r for r in ot.router.routes}
    for path in GUARDED_POSTS:
        route = routes[path]
        assert "POST" in route.methods, path
        assert any(d.dependency is ot.OT_COMMAND_GUARD for d in route.dependencies), path


def test_reads_stay_open():
    routes = {r.path: r for r in ot.router.routes}
    for path in READ_GETS:
        assert not any(d.dependency is ot.OT_COMMAND_GUARD for d in routes[path].dependencies), path


def test_no_token_returns_401(client):
    for path in GUARDED_POSTS:
        resp = client.post(path, json=REQUEST_BODY[path])
        assert resp.status_code == 401, path


def test_viewer_denied_403(client):
    headers = {"Authorization": f"Bearer {_token('viewer')}"}
    for path in GUARDED_POSTS:
        resp = client.post(path, json=REQUEST_BODY[path], headers=headers)
        assert resp.status_code == 403, path


def test_analyst_denied_403(client):
    headers = {"Authorization": f"Bearer {_token('aquavision_analyst')}"}
    for path in GUARDED_POSTS:
        resp = client.post(path, json=REQUEST_BODY[path], headers=headers)
        assert resp.status_code == 403, path


def test_operator_tier_passes_guard(monkeypatch):
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: None)
    session = _make_session()
    for role_name in ("admin", "water_supervisor", "field_officer"):
        out = asyncio.run(ot.OT_COMMAND_GUARD(token=_token(role_name), db=session))
        assert out["permissions"]
        assert "AQUAVISION_ACKNOWLEDGE_ALERT" in out["permissions"]
        assert out["region_scope"]["access"] is True


def test_missing_permission_is_403(monkeypatch):
    events = []
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: events.append(kwargs))
    session = _make_session()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ot.OT_COMMAND_GUARD(token=_token("viewer"), db=session))
    assert exc.value.status_code == 403
    assert events and events[0]["action"] == "ACCESS_DENIED_MISSING_PERMISSION"


def test_missing_geo_scope_is_403_fail_closed(monkeypatch):
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: None)
    session = _make_session(grants=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ot.OT_COMMAND_GUARD(token=_token("field_officer"), db=session))
    assert exc.value.status_code == 403
    assert "geographic scope" in exc.value.detail
