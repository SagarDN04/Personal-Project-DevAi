"""Authentication and Organization schemas for DevPilot AI."""

from typing import List, Optional

from pydantic import BaseModel, Field


class UserRegisterRequest(BaseModel):
    """Payload to register a new DevPilot AI user."""

    email: str = Field(..., min_length=3, max_length=255)
    username: str = Field(..., min_length=2, max_length=100)
    password: str = Field(..., min_length=6, max_length=256)


class UserLoginRequest(BaseModel):
    """Payload to authenticate an existing user."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=256)


class OrganizationInfo(BaseModel):
    """Organization summary attached to a user profile."""

    organization_id: str
    name: str
    slug: str
    role: str = "member"


class UserProfileResponse(BaseModel):
    """Authenticated user identity profile."""

    user_id: str
    email: str
    username: str
    organizations: List[OrganizationInfo] = Field(default_factory=list)


class AuthTokenResponse(BaseModel):
    """Bearer token response returned on register or login."""

    access_token: str
    token_type: str = "bearer"
    user: UserProfileResponse


class CreateOrganizationRequest(BaseModel):
    """Payload to create a shared organization namespace."""

    name: str = Field(..., min_length=2, max_length=160)


class AddOrganizationMemberRequest(BaseModel):
    """Payload to invite/add an existing user to an organization."""

    email: str = Field(..., min_length=3, max_length=255)
    role: str = Field(default="member", pattern="^(owner|admin|member)$")
