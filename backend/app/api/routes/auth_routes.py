"""Authentication and organization management API routes for DevPilot AI."""

import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import (
    ActorContext,
    create_access_token,
    get_strict_authenticated_actor,
    hash_password,
    verify_password,
)
from app.models.entities import Organization, OrganizationMember, User
from app.schemas.auth_schema import (
    AddOrganizationMemberRequest,
    AuthTokenResponse,
    CreateOrganizationRequest,
    OrganizationInfo,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Authentication & Organizations"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _load_user_profile(user_id: str, settings: Settings) -> UserProfileResponse:
    with get_db_session(settings) as session:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        rows = (
            session.query(OrganizationMember, Organization)
            .join(Organization, OrganizationMember.organization_id == Organization.id)
            .filter(OrganizationMember.user_id == user.id)
            .all()
        )
        orgs = [
            OrganizationInfo(
                organization_id=org.id,
                name=org.name,
                slug=org.slug,
                role=member.role,
            )
            for member, org in rows
        ]
        return UserProfileResponse(
            user_id=user.id,
            email=user.email,
            username=user.username,
            organizations=orgs,
        )


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new DevPilot AI user",
)
async def register_user(
    payload: UserRegisterRequest,
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    email = payload.email.strip().lower()
    username = payload.username.strip()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email format.")
    if not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username is required.")

    user_id = str(uuid.uuid4())
    with get_db_session(settings) as session:
        existing = session.query(User).filter(User.email == email).first()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )
        user = User(
            id=user_id,
            email=email,
            username=username,
            password_hash=hash_password(payload.password),
            is_active=True,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(user)

    token = create_access_token(
        user_id=user_id,
        email=email,
        username=username,
        settings=settings,
    )
    return AuthTokenResponse(
        access_token=token,
        user=UserProfileResponse(user_id=user_id, email=email, username=username, organizations=[]),
    )


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user and issue bearer JWT",
)
async def login_user(
    payload: UserLoginRequest,
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    email = payload.email.strip().lower()
    with get_db_session(settings) as session:
        user = session.query(User).filter(User.email == email).first()
        if user is None or not verify_password(payload.password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is disabled.",
            )
        user_id = user.id
        username = user.username

    profile = _load_user_profile(user_id, settings)
    token = create_access_token(
        user_id=user_id,
        email=email,
        username=username,
        settings=settings,
    )
    return AuthTokenResponse(access_token=token, user=profile)


@router.get(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile and organizations",
)
async def get_me(
    actor: ActorContext = Depends(get_strict_authenticated_actor),
    settings: Settings = Depends(get_settings),
) -> UserProfileResponse:
    return _load_user_profile(actor.user_id, settings)


@router.post(
    "/organizations",
    response_model=OrganizationInfo,
    status_code=status.HTTP_201_CREATED,
    summary="Create an authorized organization for shared repository collaboration",
)
async def create_organization(
    payload: CreateOrganizationRequest,
    actor: ActorContext = Depends(get_strict_authenticated_actor),
    settings: Settings = Depends(get_settings),
) -> OrganizationInfo:
    name = payload.name.strip()
    slug_base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "org"
    org_id = str(uuid.uuid4())
    slug = f"{slug_base}-{org_id[:6]}"

    with get_db_session(settings) as session:
        org = Organization(
            id=org_id,
            name=name,
            slug=slug,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        member = OrganizationMember(
            organization_id=org_id,
            user_id=actor.user_id,
            role="owner",
            joined_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(org)
        session.add(member)

    return OrganizationInfo(organization_id=org_id, name=name, slug=slug, role="owner")


@router.post(
    "/organizations/{organization_id}/members",
    response_model=OrganizationInfo,
    status_code=status.HTTP_200_OK,
    summary="Add a user to an organization (requires owner/admin role)",
)
async def add_organization_member(
    organization_id: str,
    payload: AddOrganizationMemberRequest,
    actor: ActorContext = Depends(get_strict_authenticated_actor),
    settings: Settings = Depends(get_settings),
) -> OrganizationInfo:
    email = payload.email.strip().lower()
    with get_db_session(settings) as session:
        org = session.get(Organization, organization_id)
        if org is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found.")

        caller_membership = (
            session.query(OrganizationMember)
            .filter(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == actor.user_id,
            )
            .first()
        )
        if caller_membership is None or caller_membership.role not in {"owner", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only organization owners or admins can add members.",
            )

        target_user = session.query(User).filter(User.email == email).first()
        if target_user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

        existing = (
            session.query(OrganizationMember)
            .filter(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == target_user.id,
            )
            .first()
        )
        if existing is None:
            session.add(
                OrganizationMember(
                    organization_id=organization_id,
                    user_id=target_user.id,
                    role=payload.role,
                    joined_at=datetime.now(timezone.utc).isoformat(),
                )
            )
        else:
            existing.role = payload.role

        return OrganizationInfo(
            organization_id=org.id,
            name=org.name,
            slug=org.slug,
            role=payload.role,
        )
