"""Request and response schemas for authentication and the authenticated principal."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.organizations.models import OrganizationStatus
from app.modules.users.models import UserRole


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    timezone: str
    status: OrganizationStatus


class MeResponse(BaseModel):
    """What the dashboards render to prove the auth loop works end to end."""

    user_id: UUID
    email: str
    display_name: str | None
    role: UserRole
    organization_id: UUID | None
    organization: OrganizationSummary | None


class LoginRequest(BaseModel):
    # Not `EmailStr`: RFC-strict validation buys nothing here (an address that matches no row fails
    # anyway) and would pull email-validator + dnspython into the deployed image. Emails are stored
    # lowercased, so the lookup key is normalised rather than validated.
    email: str = Field(min_length=3, max_length=320)
    # No max length: `verify_password` bounds the work itself, and a cap would reject long
    # passphrases, which are good passwords.
    password: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return value.strip().lower()


class AuthenticatedUser(BaseModel):
    """The signed-in user, as the frontend stores it alongside the token."""

    id: UUID
    email: str
    display_name: str | None
    role: UserRole
    organization_id: UUID | None


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 — the scheme name, not a credential
    expires_in: int
    user: AuthenticatedUser


class LogoutResponse(BaseModel):
    """Access tokens are stateless, so logout is the client discarding the token.

    The endpoint exists so the frontend has one place to call and so adding server-side revocation
    later is not a breaking change.
    """

    status: str = "signed_out"
