"""Authentication, signed JWT tokens, password hashing, and repository ownership authorization."""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Set

from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.core.database import (
    LOCAL_WORKSPACE_USER_EMAIL,
    LOCAL_WORKSPACE_USER_ID,
    get_db_session,
)
from app.models.entities import (
    AuditLog,
    OrganizationMember,
    RepositoryRecord,
    User,
)
from app.schemas.repository_schema import is_valid_uuid

logger = logging.getLogger(__name__)


class RepositoryAuthorizationError(PermissionError):
    """Raised when a user or agent attempts unauthorized repository access."""


@dataclass(frozen=True)
class ActorContext:
    """Verified identity and organization memberships for a request or agent execution."""

    user_id: str
    email: str
    username: str
    organization_ids: Set[str] = field(default_factory=set)
    is_anonymous: bool = False
    is_authenticated: bool = False


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash in constant time."""
    try:
        scheme, salt_b64, digest_b64 = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(digest_b64.encode())
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def _get_signing_secret(settings: Settings) -> str:
    """Resolve signing key from settings or state-dir secret file (outside WORKSPACE_DIR)."""
    configured = (settings.AUTH_SECRET_KEY or "").strip()
    if configured and configured != "replace_with_a_long_random_secret_in_production":
        return configured

    secret_file = settings.state_dir / ".devpilot_auth_secret"
    if secret_file.is_file():
        existing = secret_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    generated = secrets.token_urlsafe(48)
    try:
        secret_file.write_text(generated, encoding="utf-8")
    except OSError:
        pass
    return generated


def create_access_token(
    *,
    user_id: str,
    email: str,
    username: str,
    settings: Optional[Settings] = None,
    expires_minutes: Optional[int] = None,
) -> str:
    """Create a signed HS256 JWT access token."""
    cfg = settings or get_settings()
    ttl_min = expires_minutes if expires_minutes is not None else cfg.AUTH_TOKEN_EXPIRE_MINUTES
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "email": email,
        "username": username,
        "iat": now,
        "exp": now + ttl_min * 60,
    }
    signing_input = f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode())}.{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode())}"
    sig = hmac.new(
        _get_signing_secret(cfg).encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_b64url_encode(sig)}"


def decode_access_token(token: str, settings: Optional[Settings] = None) -> dict:
    """Verify and decode a signed HS256 JWT access token."""
    cfg = settings or get_settings()
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ValueError("Malformed bearer token.")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}"
    expected_sig = hmac.new(
        _get_signing_secret(cfg).encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    actual_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid token signature.")

    payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    exp = int(payload.get("exp", 0))
    if time.time() > exp:
        raise ValueError("Token has expired.")
    return payload


def load_actor_for_user_id(user_id: str, settings: Settings) -> Optional[ActorContext]:
    """Load ActorContext including active organization memberships from DB."""
    with get_db_session(settings) as session:
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            return None
        memberships = (
            session.query(OrganizationMember.organization_id)
            .filter(OrganizationMember.user_id == user.id)
            .all()
        )
        org_ids = {row[0] for row in memberships}
        return ActorContext(
            user_id=user.id,
            email=user.email,
            username=user.username,
            organization_ids=org_ids,
            is_anonymous=(user.id == LOCAL_WORKSPACE_USER_ID),
            is_authenticated=(user.id != LOCAL_WORKSPACE_USER_ID),
        )


def resolve_actor_from_auth_header(
    authorization_header: Optional[str],
    settings: Settings,
) -> ActorContext:
    """Resolve verified ActorContext from an optional HTTP Authorization header."""
    if authorization_header and authorization_header.strip():
        parts = authorization_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Authorization header format. Expected 'Bearer <token>'.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            payload = decode_access_token(parts[1], settings=settings)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid or expired authentication token: {exc}",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

        user_id = str(payload.get("sub") or "")
        actor = load_actor_for_user_id(user_id, settings)
        if actor is None or user_id == LOCAL_WORKSPACE_USER_ID:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authenticated user account does not exist or is inactive.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return actor

    if not settings.anonymous_local_enabled:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in to access repositories.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return ActorContext(
        user_id=LOCAL_WORKSPACE_USER_ID,
        email=LOCAL_WORKSPACE_USER_EMAIL,
        username="local-workspace",
        organization_ids=set(),
        is_anonymous=True,
        is_authenticated=False,
    )


async def get_current_actor(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ActorContext:
    """FastAPI dependency returning the authenticated user (or local workspace identity in dev)."""
    return resolve_actor_from_auth_header(
        request.headers.get("Authorization"),
        settings=settings,
    )


async def get_strict_authenticated_actor(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ActorContext:
    """FastAPI dependency requiring an explicit Bearer token (even when anonymous local mode is enabled)."""
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return resolve_actor_from_auth_header(auth_header, settings=settings)


def record_audit_event(
    *,
    settings: Settings,
    user_id: str,
    action: str,
    outcome: str,
    repository_id: Optional[str] = None,
    detail: Optional[str] = None,
) -> None:
    """Persist an authorization or repository lifecycle audit event."""
    try:
        with get_db_session(settings) as session:
            session.add(
                AuditLog(
                    user_id=user_id,
                    repository_id=repository_id,
                    action=action,
                    outcome=outcome,
                    detail=detail,
                )
            )
    except Exception as exc:
        logger.debug("Audit log write skipped: %s", exc)


_SAFE_REPO_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def verify_repository_ownership(
    *,
    repository_id: str,
    actor: ActorContext,
    settings: Settings,
    action: str = "access_repository",
) -> Optional[RepositoryRecord]:
    """Enforce ownership or organization membership for a repository.

    - Registered repositories are strictly restricted to their owner user or
      authorized organization members.
    - Unregistered on-disk fixtures (no DB row) are only reachable in local
      anonymous dev/test mode, never by another authenticated user.
    """
    if not repository_id or not _SAFE_REPO_ID_RE.match(repository_id):
        raise ValueError(f"Invalid repository ID format: '{repository_id}'")

    with get_db_session(settings) as session:
        rec = session.get(RepositoryRecord, repository_id)
        if rec is None:
            # Check disk fixture fallback strictly for anonymous local dev/test sessions
            ws_dir = Path(settings.WORKSPACE_DIR).resolve() / repository_id
            if not actor.is_anonymous or not settings.anonymous_local_enabled:
                record_audit_event(
                    settings=settings,
                    user_id=actor.user_id,
                    repository_id=repository_id,
                    action=action,
                    outcome="denied_not_owner",
                    detail="Repository has no ownership record for authenticated actor.",
                )
                if ws_dir.exists():
                    raise RepositoryAuthorizationError(
                        f"Access denied: repository '{repository_id}' is not owned by your account or organization."
                    )
                raise FileNotFoundError(
                    f"Repository workspace '{repository_id}' does not exist."
                )
            return None

        is_owner = rec.owner_user_id == actor.user_id
        is_org_member = bool(rec.organization_id and rec.organization_id in actor.organization_ids)
        if is_owner or is_org_member:
            return rec

        record_audit_event(
            settings=settings,
            user_id=actor.user_id,
            repository_id=repository_id,
            action=action,
            outcome="denied_forbidden",
            detail=f"Actor '{actor.user_id}' attempted unauthorized access to owner '{rec.owner_user_id}'.",
        )
        raise RepositoryAuthorizationError(
            f"Access denied: you do not have permission to access repository '{repository_id}'."
        )


def authorize_route_repository_access(
    *,
    repository_id: str,
    actor: ActorContext,
    settings: Settings,
    action: str = "access_repository",
) -> Optional[RepositoryRecord]:
    """HTTP-aware wrapper translating ownership/validation failures to proper status codes."""
    try:
        return verify_repository_ownership(
            repository_id=repository_id,
            actor=actor,
            settings=settings,
            action=action,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except RepositoryAuthorizationError as exc:
        code = status.HTTP_401_UNAUTHORIZED if actor.is_anonymous else status.HTTP_403_FORBIDDEN
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
