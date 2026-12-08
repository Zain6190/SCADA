"""Auth login surface: JSON /auth/login (FE contract) and form-encoded
/auth/token (OAuth2 password flow that powers Swagger UI Authorize). Both
must verify against shared.users, respect access_status, and carry the
role-derived permissions inside the JWT."""
import sys
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[2]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from infrastructure.auth import rbac
from infrastructure.auth.jwt import decode_token
from infrastructure.auth.security import get_password_hash
from infrastructure.db.engine import get_session
from infrastructure.db.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRegionScope,
    UserRole,
)
from infrastructure import audit
from presentation.http.routers import auth as auth_router

PERMISSIONS = {
    1: "AQUAVISION_ACKNOWLEDGE_ALERT",
    2: "AQUAVISION_READ",
}
ROLES = {1: "admin", 2: "viewer"}
ROLE_PERMS = {1: {1, 2}, 2: {2}}
USERS = {1: "admintest", 2: "viewertest"}


def _make_session():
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
    for uid, uname in USERS.items():
        rid = uid
        session.add(
            User(
                id=uid,
                name=uname,
                email=f"{uname}@rbac.test",
                password_hash=get_password_hash("pw123456"),
            )
        )
        session.add(UserRole(user_id=uid, role_id=rid))
        session.add(UserRegionScope(id=uid, user_id=uid, scope_type="NATIONAL", is_active=True))
    session.commit()
    return session


def _client(monkeypatch):
    monkeypatch.setattr(rbac, "log_security_event", lambda **kwargs: None)
    monkeypatch.setattr(audit, "log_security_event", lambda **kwargs: None)
    monkeypatch.setattr(audit, "write_audit", lambda **kwargs: None)
    monkeypatch.setattr(auth_router, "log_security_event", lambda **kwargs: None)
    monkeypatch.setattr(auth_router, "write_audit", lambda **kwargs: None)
    session = _make_session()
    app = FastAPI()
    app.include_router(auth_router.router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def test_scheme_points_at_form_token_url():
    assert auth_router.oauth2_scheme.model.flows.password.tokenUrl == "/auth/token"


def test_json_login_returns_token_with_permissions(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post(
        "/auth/login", json={"username": "admintest", "password": "pw123456"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    claims = decode_token(body["access_token"])
    assert "AQUAVISION_ACKNOWLEDGE_ALERT" in claims["permissions"]
    assert body["user"]["permissions"]


def test_form_login_returns_token_and_viewer_lacks_ack(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post(
        "/auth/token",
        data={"username": "viewertest", "password": "pw123456"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    claims = decode_token(body["access_token"])
    assert "AQUAVISION_READ" in claims["permissions"]
    assert "AQUAVISION_ACKNOWLEDGE_ALERT" not in claims["permissions"]


def test_form_login_wrong_password_401(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post(
        "/auth/token", data={"username": "admintest", "password": "wrong"}
    )
    assert resp.status_code == 401
