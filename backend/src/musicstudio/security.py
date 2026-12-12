"""Central deny-by-default authentication and workspace authorization."""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.config import settings
from musicstudio.db import session
from musicstudio.models import AuditLog, Invitation, LoginSession, Membership, User, Workspace

router = APIRouter(prefix="/api/v1")
DB = Annotated[Session, Depends(session)]
WRITE_ROLES = {"owner", "administrator", "producer"}
ADMIN_ROLES = {"owner", "administrator"}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def csrf_token(raw: str) -> str:
    return hmac.new(settings().session_secret.encode(), raw.encode(), hashlib.sha256).hexdigest()


def provision(db: Session, provider: str, subject: str, name: str, email: str = "", verified: bool = False):
    # Serialize first-login provisioning for a provider subject, including concurrent callbacks.
    from sqlalchemy import text

    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": provider + ":" + subject})
    user = db.scalar(select(User).where(User.provider_subject == provider + ":" + subject))
    if user:
        if user.status != "active":
            raise HTTPException(403, "Account is inactive")
        return user
    user = User(
        provider=provider,
        provider_subject=provider + ":" + subject,
        display_name=name[:160],
        email=email[:255].lower(),
        email_verified=verified,
    )
    db.add(user)
    db.flush()
    workspace = Workspace(name=f"{user.display_name} studio"[:160], owner_user_id=user.id)
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.add(
        AuditLog(
            action="user.provisioned",
            entity_id=user.id,
            workspace_id=workspace.id,
            created_by_user_id=user.id,
        )
    )
    db.commit()
    return user


@dataclass(frozen=True)
class Identity:
    user_id: uuid.UUID
    session_id: uuid.UUID | None
    raw_session: str | None
    service: bool = False


@dataclass(frozen=True)
class Access:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: str

    def require(self, roles=WRITE_ROLES):
        if self.role not in roles:
            raise HTTPException(403, "Your workspace role does not allow this operation")


def identity(request: Request, db: DB) -> Identity:
    authorization = request.headers.get("authorization", "")
    config = settings()
    # Explicit local development identity; this code path is forbidden outside local mode.
    if (
        config.environment == "local"
        and config.auth_mode == "local"
        and authorization
        and secrets.compare_digest(authorization.encode(), ("Bearer " + config.api_token).encode())
    ):
        user = provision(db, "local", "owner", "Studio producer")
        return Identity(user.id, None, None, True)
    raw = request.cookies.get("musicstudio_session")
    bearer = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    service = bool(bearer)
    if service:
        raw = bearer
    if not raw or len(raw) > 200:
        raise HTTPException(401, "Sign in to your studio")
    login = db.scalar(
        select(LoginSession)
        .join(User)
        .where(
            LoginSession.token_hash == digest(raw),
            LoginSession.revoked_at.is_(None),
            LoginSession.expires_at > datetime.now(timezone.utc),
            User.status == "active",
        )
    )
    if not login or (service and not login.is_service):
        raise HTTPException(401, "Session expired or revoked")
    if not service and request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(supplied, csrf_token(raw)):
            raise HTTPException(403, "CSRF validation failed")
        origin = request.headers.get("origin")
        if origin and origin != config.public_url.rstrip("/"):
            raise HTTPException(403, "Untrusted request origin")
    return Identity(login.user_id, login.id, raw, service)


Current = Annotated[Identity, Depends(identity)]


def workspace_access(
    db: DB, current: Current, x_workspace_id: Annotated[uuid.UUID | None, Header()] = None
) -> Access:
    query = select(Membership).where(Membership.user_id == current.user_id)
    if x_workspace_id:
        query = query.where(Membership.workspace_id == x_workspace_id)
    else:
        query = query.join(Workspace).order_by(Workspace.created_at, Workspace.id)
    membership = db.scalar(query)
    if not membership:
        raise HTTPException(404, "Workspace not found")
    return Access(current.user_id, membership.workspace_id, membership.role)


Tenant = Annotated[Access, Depends(workspace_access)]


def authorized_job(db: Session, job) -> bool:
    if not job.workspace_id or not job.created_by_user_id:
        return False
    member = db.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.workspace_id == job.workspace_id,
            Membership.user_id == job.created_by_user_id,
            Membership.role.in_(WRITE_ROLES),
            User.status == "active",
        )
    )
    return member is not None


def make_session(db, user_id, response, service=False):
    raw = secrets.token_urlsafe(48)
    login = LoginSession(
        user_id=user_id,
        token_hash=digest(raw),
        is_service=service,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
    )
    db.add(login)
    db.commit()
    if not service:
        response.set_cookie(
            "musicstudio_session",
            raw,
            httponly=True,
            secure=settings().environment != "local",
            samesite="lax",
            max_age=43200,
            path="/",
        )
    return raw


@router.get("/auth/config")
def auth_config():
    config = settings()
    from musicstudio.providers import google_credentials

    try:
        client_id, client_secret = google_credentials()
    except RuntimeError:
        client_id, client_secret = "", ""
    return {
        "local_login": config.environment == "local" and config.auth_mode == "local",
        "google_enabled": bool(client_id and client_secret),
    }


class LocalLogin(BaseModel):
    token: str = Field(min_length=1, max_length=200)


@router.post("/auth/local")
def local_login(data: LocalLogin, db: DB, request: Request, response: Response):
    config = settings()
    if config.environment != "local" or config.auth_mode != "local":
        raise HTTPException(404, "Not found")
    from redis import Redis

    limiter = Redis.from_url(config.redis_url, socket_timeout=2)
    key = "login-attempts:" + digest(request.client.host if request.client else "unknown")
    count = limiter.incr(key)
    if count == 1:
        limiter.expire(key, 60)
    if count > 10:
        raise HTTPException(429, "Too many login attempts; retry in a minute")
    if not secrets.compare_digest(data.token.encode(), config.api_token.encode()):
        raise HTTPException(401, "Invalid local access token")
    user = provision(db, "local", "owner", "Studio producer")
    make_session(db, user.id, response)
    return {"status": "signed_in"}


def google_client():
    from authlib.integrations.starlette_client import OAuth

    from musicstudio.providers import google_credentials

    try:
        client_id, client_secret = google_credentials()
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None
    if not client_id or not client_secret:
        raise HTTPException(503, "Configure Google OAuth client credentials on the backend")
    oauth = OAuth()
    return oauth.register(
        "google",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )


@router.get("/auth/google/start")
async def google_start(request: Request):
    return await google_client().authorize_redirect(
        request, settings().public_url.rstrip("/") + "/api/v1/auth/google/callback"
    )


@router.get("/auth/google/callback")
async def google_callback(request: Request, db: DB):
    from authlib.integrations.base_client.errors import OAuthError
    from joserfc.errors import JoseError

    try:
        # Authlib validates state, nonce, issuer, audience, signature and expiration against discovery/JWKS.
        token = await google_client().authorize_access_token(request)
        claims = token.get("userinfo")
        if (
            not claims
            or not claims.get("sub")
            or claims.get("iss") not in {"https://accounts.google.com", "accounts.google.com"}
        ):
            raise HTTPException(401, "Invalid Google identity")
        user = provision(
            db,
            "google",
            claims["sub"],
            claims.get("name", "Studio user"),
            claims.get("email", ""),
            bool(claims.get("email_verified")),
        )
        response = RedirectResponse("/", status_code=303)
        make_session(db, user.id, response)
        request.session.clear()
        return response
    except (OAuthError, JoseError, ValueError):
        request.session.clear()
        raise HTTPException(401, "Google sign-in failed; start sign-in again") from None


@router.get("/auth/me")
@router.get("/users/me")
def me(db: DB, current: Current):
    user = db.get(User, current.user_id)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "email": user.email,
        "provider": user.provider,
        "platform_admin": user.platform_admin,
        "csrf_token": csrf_token(current.raw_session) if current.raw_session else "",
        "service_identity": current.service,
    }


@router.post("/auth/logout")
def logout(db: DB, current: Current, response: Response):
    if current.session_id:
        db.get(LoginSession, current.session_id).revoked_at = datetime.now(timezone.utc)
        db.commit()
    response.delete_cookie("musicstudio_session", path="/")
    return {"status": "signed_out"}


@router.get("/auth/sessions")
def sessions(db: DB, current: Current):
    rows = db.scalars(
        select(LoginSession)
        .where(LoginSession.user_id == current.user_id)
        .order_by(LoginSession.created_at.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": str(s.id),
            "expires_at": s.expires_at,
            "revoked": s.revoked_at is not None,
            "service": s.is_service,
            "current": s.id == current.session_id,
        }
        for s in rows
    ]


@router.delete("/auth/sessions/{session_id}")
def revoke(session_id: uuid.UUID, db: DB, current: Current):
    login = db.scalar(
        select(LoginSession).where(LoginSession.id == session_id, LoginSession.user_id == current.user_id)
    )
    if not login:
        raise HTTPException(404, "Session not found")
    login.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "revoked"}


@router.get("/workspaces")
def workspaces(db: DB, current: Current):
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership)
        .where(Membership.user_id == current.user_id)
        .order_by(Workspace.created_at, Workspace.id)
    ).all()
    return [{"id": str(w.id), "name": w.name, "type": w.workspace_type, "role": role} for w, role in rows]


class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)


@router.post("/workspaces", status_code=201)
def workspace_create(data: WorkspaceInput, db: DB, current: Current):
    if not data.name.strip():
        raise HTTPException(422, "Workspace name cannot be blank")
    workspace = Workspace(name=data.name.strip(), workspace_type="team", owner_user_id=current.user_id)
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=current.user_id, role="owner"))
    db.add(
        AuditLog(
            action="workspace.created",
            entity_id=workspace.id,
            workspace_id=workspace.id,
            created_by_user_id=current.user_id,
        )
    )
    db.commit()
    return {"id": str(workspace.id), "name": workspace.name, "role": "owner"}


def access_to(db, current, workspace_id):
    member = db.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id, Membership.user_id == current.user_id
        )
    )
    if not member:
        raise HTTPException(404, "Workspace not found")
    return Access(current.user_id, workspace_id, member.role)


@router.get("/workspaces/{workspace_id}/members")
def members(workspace_id: uuid.UUID, db: DB, current: Current):
    access_to(db, current, workspace_id)
    rows = db.execute(
        select(Membership, User).join(User).where(Membership.workspace_id == workspace_id)
    ).all()
    return [
        {"id": str(m.id), "user_id": str(u.id), "name": u.display_name, "email": u.email, "role": m.role}
        for m, u in rows
    ]


class RoleInput(BaseModel):
    role: Literal["administrator", "producer", "reviewer", "viewer"]


class InviteInput(RoleInput):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


@router.post("/workspaces/{workspace_id}/invitations", status_code=201)
def invite(workspace_id: uuid.UUID, data: InviteInput, db: DB, current: Current):
    access_to(db, current, workspace_id).require(ADMIN_ROLES)
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        workspace_id=workspace_id,
        invited_email=data.email.lower(),
        role=data.role,
        token_hash=digest(token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(invitation)
    db.add(
        AuditLog(
            action="invitation.created",
            entity_id=workspace_id,
            workspace_id=workspace_id,
            created_by_user_id=current.user_id,
        )
    )
    db.commit()
    # Display once for the owner to share. No email is sent automatically.
    return {"id": str(invitation.id), "token": token, "expires_at": invitation.expires_at}


@router.get("/workspaces/{workspace_id}/invitations")
def invitations(workspace_id: uuid.UUID, db: DB, current: Current):
    access_to(db, current, workspace_id).require(ADMIN_ROLES)
    rows = db.scalars(select(Invitation).where(Invitation.workspace_id == workspace_id).limit(100)).all()
    return [
        {
            "id": str(i.id),
            "email": i.invited_email,
            "role": i.role,
            "expires_at": i.expires_at,
            "accepted": i.accepted_at is not None,
        }
        for i in rows
    ]


class AcceptInput(BaseModel):
    token: str = Field(min_length=20, max_length=200)


@router.post("/invitations/accept")
def accept(data: AcceptInput, db: DB, current: Current):
    user = db.get(User, current.user_id)
    invitation = db.scalar(
        select(Invitation).where(Invitation.token_hash == digest(data.token)).with_for_update()
    )
    if (
        not invitation
        or invitation.accepted_at
        or invitation.expires_at <= datetime.now(timezone.utc)
        or not user.email_verified
        or user.email.lower() != invitation.invited_email
    ):
        raise HTTPException(404, "Invitation not found or not authorized for this verified email")
    member = db.scalar(
        select(Membership).where(
            Membership.workspace_id == invitation.workspace_id, Membership.user_id == user.id
        )
    )
    if not member:
        db.add(Membership(workspace_id=invitation.workspace_id, user_id=user.id, role=invitation.role))
    invitation.accepted_at = datetime.now(timezone.utc)
    db.add(
        AuditLog(
            action="invitation.accepted",
            entity_id=invitation.id,
            workspace_id=invitation.workspace_id,
            created_by_user_id=user.id,
        )
    )
    db.commit()
    return {"workspace_id": str(invitation.workspace_id)}


@router.patch("/workspaces/{workspace_id}/members/{member_id}")
def member_role(workspace_id: uuid.UUID, member_id: uuid.UUID, data: RoleInput, db: DB, current: Current):
    access_to(db, current, workspace_id).require(ADMIN_ROLES)
    member = db.scalar(
        select(Membership)
        .where(Membership.id == member_id, Membership.workspace_id == workspace_id)
        .with_for_update()
    )
    if not member:
        raise HTTPException(404, "Member not found")
    if member.role == "owner":
        raise HTTPException(409, "Owner role requires an explicit ownership transfer")
    member.role = data.role
    db.add(
        AuditLog(
            action="member.role_changed",
            entity_id=member_id,
            workspace_id=workspace_id,
            created_by_user_id=current.user_id,
        )
    )
    db.commit()
    return {"status": "updated"}


@router.delete("/workspaces/{workspace_id}/members/{member_id}")
def member_remove(workspace_id: uuid.UUID, member_id: uuid.UUID, db: DB, current: Current):
    access_to(db, current, workspace_id).require(ADMIN_ROLES)
    member = db.scalar(
        select(Membership)
        .where(Membership.id == member_id, Membership.workspace_id == workspace_id)
        .with_for_update()
    )
    if not member:
        raise HTTPException(404, "Member not found")
    if member.role == "owner":
        raise HTTPException(409, "Workspace owner cannot be removed")
    db.delete(member)
    db.add(
        AuditLog(
            action="member.removed",
            entity_id=member_id,
            workspace_id=workspace_id,
            created_by_user_id=current.user_id,
        )
    )
    db.commit()
    return {"status": "removed"}


@router.get("/admin/users")
def admin_users(db: DB, current: Current, offset: int = 0):
    if not db.get(User, current.user_id).platform_admin:
        raise HTTPException(403, "Explicit platform administrator role required")
    rows = db.scalars(select(User).order_by(User.created_at).offset(max(0, offset)).limit(50)).all()
    return [{"id": str(u.id), "name": u.display_name, "status": u.status} for u in rows]


@router.get("/audit")
def audit(db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.workspace_id == access.workspace_id)
        .order_by(AuditLog.created_at.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": str(a.id),
            "action": a.action,
            "resource_id": str(a.entity_id),
            "actor": str(a.created_by_user_id),
            "created_at": a.created_at,
        }
        for a in rows
    ]


class DeviceInput(BaseModel):
    device_code: str = Field(min_length=30, max_length=200)


class ApprovalInput(BaseModel):
    user_code: str = Field(min_length=8, max_length=12)


def pairing_store():
    from redis import Redis

    return Redis.from_url(settings().redis_url, socket_timeout=2, decode_responses=True)


@router.post("/auth/cli/start")
def cli_start(request: Request):
    import json

    store = pairing_store()
    rate = "cli-rate:" + digest(request.client.host if request.client else "unknown")
    count = store.incr(rate)
    if count == 1:
        store.expire(rate, 60)
    if count > 10:
        raise HTTPException(429, "Too many pairing requests")
    device = secrets.token_urlsafe(48)
    code = secrets.token_hex(4).upper()
    key = digest(device)
    store.setex("cli-device:" + key, 300, json.dumps({"status": "pending"}))
    store.setex("cli-code:" + digest(code), 300, key)
    return {
        "device_code": device,
        "user_code": code,
        "verification_uri": settings().public_url.rstrip("/") + "/account",
        "expires_in": 300,
        "interval": 3,
    }


@router.post("/auth/cli/approve")
def cli_approve(data: ApprovalInput, db: DB, current: Current):
    import base64
    import json

    from cryptography.fernet import Fernet

    store = pairing_store()
    key = store.getdel("cli-code:" + digest(data.user_code.upper()))
    if not key or not store.exists("cli-device:" + key):
        raise HTTPException(404, "Pairing code expired or already used")
    raw = make_session(db, current.user_id, Response(), True)
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings().session_secret.encode()).digest()))
    store.setex(
        "cli-device:" + key,
        120,
        json.dumps({"status": "approved", "encrypted_token": cipher.encrypt(raw.encode()).decode()}),
    )
    db.add(AuditLog(action="cli.authorized", entity_id=current.user_id, created_by_user_id=current.user_id))
    db.commit()
    return {"status": "approved"}


@router.post("/auth/cli/poll")
def cli_poll(data: DeviceInput):
    import base64
    import json

    from cryptography.fernet import Fernet

    store = pairing_store()
    key = "cli-device:" + digest(data.device_code)
    state = store.get(key)
    if not state:
        raise HTTPException(404, "Pairing expired or consumed")
    result = json.loads(state)
    if result["status"] == "pending":
        return {"status": "pending"}
    # Atomic one-time consumption prevents replay by concurrent pollers.
    consumed = store.getdel(key)
    if not consumed:
        raise HTTPException(404, "Pairing already consumed")
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings().session_secret.encode()).digest()))
    return {
        "status": "approved",
        "token": cipher.decrypt(json.loads(consumed)["encrypted_token"].encode()).decode(),
    }
