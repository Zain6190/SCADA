# presentation/http/routers/auth.py
# Authentication + user administration against PostgreSQL (shared.users +
# RBAC). Ported from packages/backend auth endpoints; tokens are issued via
# infrastructure.auth.jwt (PyJWT), passwords verified with bcrypt.
import re
from datetime import UTC, datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from infrastructure.audit import log_security_event, write_audit
from infrastructure.auth.jwt import create_token
from infrastructure.auth.rbac import (
    decode_user_id,
    get_active_scopes_bulk,
    get_permissions,
    get_permissions_bulk,
    get_region_scope,
    region_scope_from_scopes,
    get_user_roles,
    oauth2_scheme,
    require_admin,
    require_permissions,
)
from infrastructure.auth.schemas import (
    OperatorUpdateRequest,
    UserUpdateRequest,
    _ACCESS_STATUSES,
    _PASSWORD_MIN,
)
from infrastructure.auth.security import get_password_hash, verify_password
from infrastructure.db.engine import get_session
from infrastructure.db.models import (
    Asset,
    AuditLog,
    Permission,
    Region,
    Role,
    RolePermission,
    User,
    UserRole,
    UserRegionScope,
)
from presentation.http.rate_limit import limiter

router = APIRouter(prefix="/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


# ---------------------------------------------------------------------------
# Access lifecycle (Phase 2)
# ---------------------------------------------------------------------------
# PENDING/REJECTED -> the user has not been granted portal access yet.
# ACTIVE/APPROVED  -> access granted; may sign in.
# SUSPENDED/REVOKED / is_active=False -> account locked; may not sign in.
NON_ACCESS_STATUSES = {"PENDING", "REJECTED"}
DISABLED_STATUSES = {"SUSPENDED", "REVOKED"}

# The detail string the frontend uses to pick its status screen.
DETAIL_ACCESS_PENDING = "access-pending"
DETAIL_ACCOUNT_DISABLED = "account-disabled"

# Roles that a user may never be assigned. SYSTEM_ADMIN / root escalation is
# reserved for pre-provisioned bootstrap accounts managed outside this endpoint.
_FORBIDDEN_ROLES = {"system_admin", "superuser", "root"}


def _check_access_allowed(user: User) -> None:
    """Raise 403 for accounts that must not authenticate, with a machine-
    readable detail string that the frontend maps to a status screen."""
    access = (user.access_status or "ACTIVE").upper()
    if not user.is_active or access in DISABLED_STATUSES:
        log_security_event(
            action="AUTH_FAILED_ACCOUNT_DISABLED",
            user_id=user.id,
            details={"access_status": access},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=DETAIL_ACCOUNT_DISABLED
        )
    if access in NON_ACCESS_STATUSES:
        log_security_event(
            action="AUTH_FAILED_ACCESS_PENDING",
            user_id=user.id,
            details={"access_status": access},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=DETAIL_ACCESS_PENDING
        )


def _user_payload(
    user: User,
    db,
    *,
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    scope: dict | None = None,
) -> dict:
    """Serialise a user with role names + permissions + geographic scope.

    roles / permissions / scope may be passed pre-loaded (list_users batches
    them); otherwise each is queried for this single user.
    """
    if roles is None:
        roles = db.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user.id)
        ).scalars().all()
    if scope is None:
        scope = get_region_scope(user.id, db)
    if permissions is None:
        permissions = get_permissions(user.id, db)
    return {
        "id": user.id,
        "username": user.email.split("@")[0],
        "email": user.email,
        "full_name": user.name,
        "role": roles[0] if roles else "viewer",
        "roles": roles,
        "team": None,
        "is_active": user.is_active,
        "access_status": (user.access_status or "ACTIVE").upper(),
        "access_requested_at": (
            user.access_requested_at.isoformat() if user.access_requested_at else None
        ),
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "permissions": permissions,
        "region_scope": scope,
        "region_ids": scope["region_ids"],
    }


def _perform_login(request: Request, username: str, password: str, db) -> LoginResponse:
    ident = username.strip().lower()
    if "@" in ident:
        stmt = select(User).where(func.lower(User.email) == ident)
    else:
        escaped = (
            ident.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        stmt = select(User).where(
            func.lower(User.email).like(escaped + "@%", escape="\\")
        )
    user = db.execute(stmt.order_by(User.id).limit(1)).scalars().first()
    if user is None or not verify_password(password, user.password_hash):
        log_security_event(
            action="AUTH_FAILED_LOGIN",
            user_id=user.id if user else None,
            details={"email": username},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _check_access_allowed(user)

    user.last_login_at = datetime.now(UTC)
    db.commit()
    db.refresh(user)

    write_audit(
        action="LOGIN_SUCCESS",
        module="auth",
        user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        result="success",
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={"username": username},
    )

    payload = _user_payload(user, db)
    roles = payload["roles"]
    token = create_token(
        user_id=str(user.id),
        username=payload["username"],
        role=payload["role"],
        roles=roles,
        extra={"email": user.email, "permissions": payload["permissions"]},
    )
    return LoginResponse(access_token=token, user=payload)


@router.post("/login", response_model=LoginResponse)
@limiter.limit("5/minute")
def login(request: Request, body: LoginRequest, db=Depends(get_session)):
    """Login against PostgreSQL, returns a JWT carrying the user id (sub).

    Accepts a full email or the email prefix ("admin" matches
    admin@ibcp.gov.pk). Rate limited: 5 attempts per minute per IP.
    """
    return _perform_login(request, body.username, body.password, db)


@router.post("/token", response_model=LoginResponse)
@limiter.limit("5/minute")
def token(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db=Depends(get_session),
):
    """OAuth2 password-flow login (form-encoded) — powers Swagger UI Authorize."""
    return _perform_login(request, form.username, form.password, db)


@router.get("/me")
def get_me(token: str = Depends(oauth2_scheme), db=Depends(get_session)):
    """Current user info + permissions from roles (fresh from the DB)."""
    user_id = decode_user_id(token)
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found")
    _check_access_allowed(user)
    return _user_payload(user, db)


# ---------------------------------------------------------------------------
# Admin user provisioning (Phase 2: portal access architecture)
# ---------------------------------------------------------------------------
def _role_id(db, role_name: str, label: str = "Role") -> int:
    role = db.execute(select(Role).where(Role.name == role_name)).scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=400, detail=f"{label} does not exist: {role_name}")
    return role.id


def _replace_user_scope(db, admin: User, target: User, scope: dict) -> None:
    """Replace a user's geographic scope rows with the submitted value.

    scope: {scope_type, region_id|asset_id, expires_at}
    A NATIONAL scope clears region/asset targets. Passing scope=None removes
    all scope rows (fail-closed: the user then has NO geo access).
    """
    old = list(db.execute(
        select(UserRegionScope).where(UserRegionScope.user_id == target.id)
    ).scalars().all())
    for s in old:
        db.delete(s)
    db.flush()

    if not scope or scope.get("scope_type") is None:
        return
    scope_type = scope.get("scope_type", "NATIONAL").upper()
    if scope_type not in ("NATIONAL", "PROVINCE", "DISTRICT", "ASSET"):
        raise HTTPException(status_code=400, detail=f"Invalid scope_type: {scope_type}")

    region_id = scope.get("region_id")
    asset_id = scope.get("asset_id")
    if scope_type == "NATIONAL":
        region_id = asset_id = None
    elif scope_type == "ASSET":
        if not asset_id:
            raise HTTPException(status_code=400, detail="ASSET scope requires an asset_id")
        region_id = None
    else:
        if not region_id:
            raise HTTPException(status_code=400, detail=f"{scope_type} scope requires a region_id")
        asset_id = None

    new = UserRegionScope(
        user_id=target.id,
        scope_type=scope_type,
        region_id=region_id,
        asset_id=asset_id,
        granted_by=admin.id,
        is_active=True,
        expires_at=scope.get("expires_at"),
    )
    db.add(new)
    db.flush()


def _parse_expiry(value) -> Optional[datetime]:
    """Accept an ISO-8601 expiry string or None. Validates the format."""
    if value in (None, "", "null"):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid expiry: {value!r}")


def _password_errors(password: str) -> List[str]:
    errors = []
    if len(password) < _PASSWORD_MIN:
        errors.append(f"password must be at least {_PASSWORD_MIN} characters")
    if not re.search(r"[A-Z]", password):
        errors.append("password must contain at least one uppercase letter")
    if not re.search(r"[a-z]", password):
        errors.append("password must contain at least one lowercase letter")
    if not re.search(r"\d", password):
        errors.append("password must contain at least one digit")
    return errors


@router.post("/admin/users", response_model=dict, status_code=201)
@limiter.limit("10/minute")
def create_user(
    request: Request,
    payload: dict,
    admin: User = Depends(require_admin),
    db=Depends(get_session),
):
    """Atomic (single-transaction) user provisioning for the admin workflow."""
    full_name = (payload.get("full_name") or "").strip()
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    role_name = payload.get("role") or "viewer"
    access_status = (payload.get("access_status") or "ACTIVE").upper()

    errors = []
    if len(full_name) < 1:
        errors.append("full_name is required")
    if "@" not in email or "." not in email.split("@")[-1]:
        errors.append("valid email address is required")
    errors.extend(_password_errors(password))
    if access_status not in _ACCESS_STATUSES:
        errors.append(f"invalid access_status: {access_status}")
    if errors:
        raise HTTPException(status_code=422, detail=errors)

    if role_name.lower() in _FORBIDDEN_ROLES:
        raise HTTPException(status_code=400, detail=f"Role '{role_name}' cannot be assigned")

    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Email already exists")

    role_id = _role_id(db, role_name)

    user = User(
        name=full_name,
        email=email,
        password_hash=get_password_hash(password),
        is_active=True,
        access_status=access_status,
        access_requested_at=datetime.now(UTC) if access_status in ("PENDING", "APPROVED") else None,
    )
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=role_id))

    scope = payload.get("scope")
    if scope and scope.get("scope_type"):
        scope_data = {k: v for k, v in scope.items() if k != "expires_at"}
        scope_data["expires_at"] = _parse_expiry(scope.get("expires_at"))
        _replace_user_scope(db, admin, user, scope_data)
    for asset_id in payload.get("asset_ids") or []:
        if db.get(Asset, asset_id) is None:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"Asset does not exist: {asset_id}")
        db.add(UserRegionScope(
            user_id=user.id,
            scope_type="ASSET",
            asset_id=asset_id,
            granted_by=admin.id,
            is_active=True,
            expires_at=_parse_expiry(scope.get("expires_at")) if scope else None,
        ))

    db.commit()
    db.refresh(user)
    created = _user_payload(user, db)
    write_audit(
        action="USER_CREATED",
        module="auth",
        user_id=admin.id,
        role="admin",
        resource_type="user",
        resource_id=str(user.id),
        after_value={"email": email, "role": role_name, "access_status": access_status},
        result="success",
    )
    return {"message": "User created", "user": created}


@router.get("/roles", response_model=List[dict])
def list_roles(admin: User = Depends(require_admin), db=Depends(get_session)):
    """Roles with their permission names. Powers the admin's role dropdown and
    the live permission preview in the user-lifecycle form. Admin only."""
    rows = db.execute(
        select(Role).order_by(Role.name)
    ).scalars().all()
    return [
        {
            "name": r.name,
            "description": r.description,
            "permissions": list(db.execute(
                select(Permission.name)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == r.id)
                .order_by(Permission.name)
            ).scalars().all()),
        }
        for r in rows
    ]


class AuditEntryResponse(BaseModel):
    id: int
    timestamp: datetime
    action: str
    module: Optional[str] = None
    actor: Optional[str] = None
    user_id: Optional[int] = None
    role: Optional[str] = None
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    result: Optional[str] = None
    ip_address: Optional[str] = None
    details: Optional[dict] = None


@router.get("/audit", response_model=List[AuditEntryResponse])
def list_audit_log(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    module: Optional[str] = Query(None),
    admin: User = Depends(require_admin),
    db=Depends(get_session),
):
    """Newest-first system audit trail with actor emails. Admin only."""
    stmt = select(AuditLog, User.email).outerjoin(User, AuditLog.user_id == User.id)
    if module:
        stmt = stmt.where(AuditLog.module == module)
    rows = db.execute(
        stmt.order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [
        AuditEntryResponse(
            id=entry.id,
            timestamp=entry.timestamp,
            action=entry.action,
            module=entry.module,
            actor=email,
            user_id=entry.user_id,
            role=entry.role,
            resource_type=entry.resource_type,
            resource_id=entry.resource_id,
            result=entry.result,
            ip_address=entry.ip_address,
            details=entry.details,
        )
        for entry, email in rows
    ]


@router.get("/users", response_model=List[dict])
def list_users(admin: User = Depends(require_admin), db=Depends(get_session)):
    """List every user with roles, access status and geo scope. Admin only."""
    users = db.execute(
        select(User).order_by(User.created_at.desc())
    ).scalars().all()
    # Batch roles / permissions / scopes: one query each instead of ~6 round
    # trips per user (39 users took ~35 s against the remote database).
    ids = [u.id for u in users]
    roles_by_user: dict[int, list[str]] = {uid: [] for uid in ids}
    if ids:
        for uid, name in db.execute(
            select(UserRole.user_id, Role.name)
            .join(Role, UserRole.role_id == Role.id)
            .where(UserRole.user_id.in_(ids))
        ).all():
            roles_by_user[uid].append(name)
    perms_by_user = get_permissions_bulk(ids, db)
    scopes_by_user = get_active_scopes_bulk(ids, db)
    return [
        _user_payload(
            u,
            db,
            roles=roles_by_user.get(u.id, []),
            permissions=perms_by_user.get(u.id, []),
            scope=region_scope_from_scopes(scopes_by_user.get(u.id, []), db),
        )
        for u in users
    ]


def _user_before(user: User, db) -> dict:
    roles = db.execute(
        select(Role.name)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
    ).scalars().all()
    return {
        "role": roles[0] if roles else "viewer",
        "is_active": user.is_active,
        "access_status": (user.access_status or "ACTIVE").upper(),
        "region_scope": get_region_scope(user.id, db),
    }


def _user_after(user: User, db) -> dict:
    return _user_before(user, db)


@router.patch("/users/{user_id}", response_model=dict)
def update_user(
    user_id: int,
    patch: UserUpdateRequest,
    admin: User = Depends(require_admin),
    db=Depends(get_session),
):
    """Update a user's role, access lifecycle, active flag or region scope.
    Admin only. Never allows assigning system_admin/superuser/root."""
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    before = _user_before(target, db)

    role_name = patch.role
    if role_name is not None:
        if role_name.lower() in _FORBIDDEN_ROLES:
            raise HTTPException(status_code=400, detail=f"Role '{role_name}' cannot be assigned")
        for ur in db.execute(select(UserRole).where(UserRole.user_id == target.id)).scalars():
            db.delete(ur)
        db.flush()
        db.add(UserRole(user_id=target.id, role_id=_role_id(db, role_name)))

    if patch.is_active is not None:
        target.is_active = patch.is_active

    if patch.access_status is not None:
        access_status = patch.access_status.upper()
        if access_status not in _ACCESS_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid access_status: {access_status}")
        target.access_status = access_status

    if patch.scope:
        _replace_user_scope(
            db, admin, target,
            {**patch.scope.model_dump(), "expires_at": _parse_expiry(patch.scope.expires_at)},
        )

    db.commit()
    db.refresh(target)

    after = _user_after(target, db)
    write_audit(
        action="USER_UPDATED",
        module="auth",
        user_id=admin.id,
        role="admin",
        resource_type="user",
        resource_id=str(user_id),
        before_value=before,
        after_value=after,
        result="success",
    )
    return {"message": "User updated", "user": after}


# ---------------------------------------------------------------------------
# Supervisor delegation (MANAGE_OPERATORS) - District Supervisor -> Operator
# ---------------------------------------------------------------------------
# A supervisor may create / approve accounts ONLY inside the geographic scope
# they already hold (server clamps the new user's region to actor.region_ids),
# and may assign ONLY these delegated roles - never admin / supervisor.
_DELEGATED_ROLES = {
    "field_officer", "viewer",
    "aquavision_analyst", "crop_analyst", "geo_analyst",
}

# Dependency: requires the MANAGE_OPERATORS permission AND a valid geo scope
# (fail-closed: a supervisor with an expired scope cannot create accounts).
MANAGE_OPERATORS = require_permissions("MANAGE_OPERATORS")


def _actor_role(actor: dict, db) -> str:
    roles = get_user_roles(actor["user_id"], db)
    return roles[0] if roles else "supervisor"


def _supervisor_can_manage(actor: dict, user_id: int, db) -> bool:
    """Can this actor create/approve/update the given user?

    A restricted supervisor manages users whose active scope overlaps their
    own region_ids. A NATIONAL (unrestricted) actor manages everyone with an
    active scope.
    """
    scope = actor["region_scope"]
    target = get_region_scope(user_id, db)
    if not target["access"]:
        return False
    if scope["restricted"]:
        target_ids = set(target["region_ids"] or [])
        actor_ids = set(scope["region_ids"] or [])
        return bool(target_ids & actor_ids)
    return True


def _assert_operator_in_team(actor: dict, user_id: int, db) -> None:
    if not _supervisor_can_manage(actor, user_id, db):
        log_security_event(
            action="ACCESS_DENIED_OUT_OF_SCOPE",
            user_id=actor["user_id"],
            details={"resource_type": "operator_account", "user_id": user_id},
        )
        raise HTTPException(status_code=403, detail="User is outside your managed region")


@router.get("/operator-roles", response_model=List[dict])
def list_operator_roles(actor: dict = Depends(MANAGE_OPERATORS), db=Depends(get_session)):
    """Delegable roles (with their permissions) for the supervisor form.
    Never exposes admin / supervisor / system roles."""
    names = sorted(_DELEGATED_ROLES)
    rows = db.execute(
        select(Role).where(Role.name.in_(names)).order_by(Role.name)
    ).scalars().all()
    return [
        {
            "name": r.name,
            "description": r.description,
            "permissions": list(db.execute(
                select(Permission.name)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == r.id)
                .order_by(Permission.name)
            ).scalars().all()),
        }
        for r in rows
    ]


@router.post("/operators", response_model=dict, status_code=201)
@limiter.limit("10/minute")
def create_operator(
    request: Request,
    payload: dict,
    actor: dict = Depends(MANAGE_OPERATORS),
    db=Depends(get_session),
):
    """Create a field operator inside the supervisor's OWN geographic scope."""
    full_name = (payload.get("full_name") or "").strip()
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    role_name = (payload.get("role") or "field_officer").lower()
    access_status = (payload.get("access_status") or "ACTIVE").upper()
    region_id = payload.get("region_id")

    errors = []
    if len(full_name) < 1:
        errors.append("full_name is required")
    if "@" not in email or "." not in email.split("@")[-1]:
        errors.append("valid email address is required")
    errors.extend(_password_errors(password))
    if not region_id:
        errors.append("region_id is required")
    if errors:
        raise HTTPException(status_code=422, detail=errors)

    if role_name not in _DELEGATED_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"Role '{role_name}' cannot be delegated by a supervisor",
        )
    if access_status not in {"ACTIVE", "APPROVED", "PENDING", "SUSPENDED", "REVOKED"}:
        raise HTTPException(status_code=400, detail=f"Invalid access_status: {access_status}")

    scope = actor["region_scope"]
    region_label = db.execute(
        select(Region.name).where(Region.id == region_id)
    ).scalar_one_or_none()
    if region_label is None:
        raise HTTPException(status_code=400, detail=f"Region does not exist: {region_id}")
    if scope["restricted"] and region_id not in (scope["region_ids"] or []):
        log_security_event(
            action="ACCESS_DENIED_OUT_OF_SCOPE",
            user_id=actor["user_id"],
            details={"resource_type": "operator_region", "region_id": region_id},
        )
        raise HTTPException(status_code=403, detail="Region is outside your access scope")

    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Email already exists")

    role_id = _role_id(db, role_name)
    user = User(
        name=full_name,
        email=email,
        password_hash=get_password_hash(password),
        is_active=True,
        access_status=access_status,
        access_requested_at=datetime.now(UTC) if access_status in ("PENDING", "APPROVED") else None,
    )
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=role_id))
    db.add(UserRegionScope(
        user_id=user.id,
        scope_type="DISTRICT",
        region_id=region_id,
        granted_by=actor["user_id"],
        is_active=True,
        expires_at=_parse_expiry(payload.get("expires_at")),
    ))

    db.commit()
    db.refresh(user)
    created = _user_payload(user, db)
    write_audit(
        action="USER_CREATED",
        module="auth",
        user_id=actor["user_id"],
        role=_actor_role(actor, db),
        resource_type="user",
        resource_id=str(user.id),
        after_value={"email": email, "role": role_name, "access_status": access_status,
                     "region_id": region_id},
        result="success",
    )
    return {"message": "User created", "user": created}


@router.get("/operators", response_model=List[dict])
def list_operators(actor: dict = Depends(MANAGE_OPERATORS), db=Depends(get_session)):
    """The supervisor's team: delegated-role users whose scope overlaps the
    caller's own scope (or everyone, for a NATIONAL supervisor)."""
    users = db.execute(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name.in_(sorted(_DELEGATED_ROLES)))
        .order_by(User.created_at.desc())
    ).scalars().all()

    team = [u for u in users if _supervisor_can_manage(actor, u.id, db)]
    return [_user_payload(u, db) for u in team]


@router.patch("/operators/{user_id}", response_model=dict)
def update_operator(
    user_id: int,
    patch: OperatorUpdateRequest,
    actor: dict = Depends(MANAGE_OPERATORS),
    db=Depends(get_session),
):
    """Supervisor edits / approves / suspends one of their own operators.
    Region boundaries are enforced like create (no out-of-scope management)."""
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    _assert_operator_in_team(actor, user_id, db)

    before = _user_before(target, db)

    role_name = patch.role
    if role_name is not None:
        role_name = role_name.lower()
        if role_name not in _DELEGATED_ROLES:
            raise HTTPException(status_code=400, detail=f"Role '{role_name}' cannot be delegated")
        for ur in db.execute(select(UserRole).where(UserRole.user_id == target.id)).scalars():
            db.delete(ur)
        db.flush()
        db.add(UserRole(user_id=target.id, role_id=_role_id(db, role_name)))

    if patch.is_active is not None:
        target.is_active = patch.is_active

    if patch.access_status is not None:
        access_status = patch.access_status.upper()
        if access_status not in {"ACTIVE", "APPROVED", "PENDING", "SUSPENDED", "REVOKED"}:
            raise HTTPException(status_code=400, detail=f"Invalid access_status: {access_status}")
        target.access_status = access_status

    db.commit()
    db.refresh(target)

    after = _user_after(target, db)
    write_audit(
        action="USER_UPDATED",
        module="auth",
        user_id=actor["user_id"],
        role=_actor_role(actor, db),
        resource_type="user",
        resource_id=str(user_id),
        before_value=before,
        after_value=after,
        result="success",
    )
    return {"message": "User updated", "user": after}
