"""Authentication and org scoping.

The frontend's auth provider issues the JWT; this service verifies it against the provider's JWKS and then
resolves our own `users` row. **The database is the source of truth for role and organization** — never the
token claims. That keeps role changes (and the handover reassignment of `dev_*` roles to client staff)
instant and auditable, and means a stale token can't carry stale privileges.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.jwks import JwksClient
from app.core.logging import organization_id_var, user_id_var
from app.modules.users.models import CLIENT_ROLES, DEV_ROLES, User, UserRole

logger = logging.getLogger(__name__)

DEV_TOKEN_PREFIX = "dev:"  # noqa: S105 — a token *prefix*, not a credential

# auto_error=False so a missing header produces our JSON error shape, not FastAPI's.
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller. Every org-scoped query filters on `organization_id` from here —
    never from a client-supplied value."""

    user_id: UUID
    organization_id: UUID | None
    role: UserRole
    email: str
    auth_provider_id: str | None

    @property
    def is_dev(self) -> bool:
        return self.role in DEV_ROLES

    @property
    def is_client(self) -> bool:
        return self.role in CLIENT_ROLES


@lru_cache(maxsize=1)
def get_jwks_client() -> JwksClient:
    settings = get_settings()
    if not settings.auth_jwks_url:
        raise UnauthorizedError("Authentication is not configured on this service")
    return JwksClient(settings.auth_jwks_url, cache_seconds=settings.auth_jwks_cache_seconds)


async def verify_token(token: str, settings: Settings) -> dict[str, Any]:
    """Verify signature, issuer, audience, and expiry. Returns the claims."""
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Malformed authentication token") from exc
    if not kid:
        raise UnauthorizedError("Authentication token has no key id")

    signing_key = await get_jwks_client().get_signing_key(kid)
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            key=signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=settings.auth_audience,
            issuer=settings.auth_issuer,
            leeway=settings.auth_leeway_seconds,
            options={"require": ["exp", "iss", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Authentication token has expired") from exc
    except jwt.PyJWTError as exc:
        # Deliberately vague to the caller; the reason is in the logs.
        logger.info("token_rejected", extra={"reason": type(exc).__name__})
        raise UnauthorizedError("Authentication token is invalid") from exc
    return claims


async def resolve_user(session: AsyncSession, *, subject: str, email: str | None) -> User:
    """Map an auth-provider subject to our `users` row.

    First sign-in binds the subject to a pre-provisioned row matched by email. Users are provisioned by
    an admin (or the seed script), never auto-created — this is a regulated-category control room, so
    "anyone with a valid token gets in" is not acceptable.
    """
    user = (
        await session.execute(select(User).where(User.auth_provider_id == subject))
    ).scalar_one_or_none()

    if user is None and email:
        user = (
            await session.execute(select(User).where(User.email == email.lower()))
        ).scalar_one_or_none()
        if user is not None and user.auth_provider_id is None:
            user.auth_provider_id = subject
            await session.commit()
            logger.info("user_linked_to_auth_provider", extra={"user_id": str(user.id)})

    if user is None:
        raise ForbiddenError(
            "This account has not been provisioned for PourCast",
            code="user_not_provisioned",
        )
    if not user.is_active:
        raise ForbiddenError("This account has been deactivated", code="user_inactive")
    return user


async def get_current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing bearer token")

    token = credentials.credentials

    if token.startswith(DEV_TOKEN_PREFIX):
        # Local-only: `Bearer dev:<auth_provider_id>`. Requires ENV=local AND AUTH_DEV_BYPASS.
        if not settings.dev_bypass_enabled:
            raise UnauthorizedError("Authentication token is invalid")
        subject = token.removeprefix(DEV_TOKEN_PREFIX)
        email = None
        logger.warning("dev_auth_bypass_used", extra={"subject": subject})
    else:
        claims = await verify_token(token, settings)
        subject = str(claims["sub"])
        raw_email = claims.get("email")
        email = str(raw_email).lower() if raw_email else None

    user = await resolve_user(session, subject=subject, email=email)

    principal = Principal(
        user_id=user.id,
        organization_id=user.organization_id,
        role=user.role,
        email=user.email,
        auth_provider_id=user.auth_provider_id,
    )
    request.state.principal = principal
    user_id_var.set(str(principal.user_id))
    organization_id_var.set(str(principal.organization_id) if principal.organization_id else None)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]


def require_roles(*roles: UserRole) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: `Depends(require_roles(UserRole.DEV_ADMIN))`."""
    allowed = frozenset(roles)

    async def _dependency(principal: CurrentPrincipal) -> Principal:
        if principal.role not in allowed:
            raise ForbiddenError("Your role does not permit this action")
        return principal

    return _dependency


def resolve_organization_id(principal: Principal, requested: UUID | None = None) -> UUID:
    """Return the org a request may operate on.

    Org-bound users are pinned to their own org regardless of what they ask for. Only cross-org
    super-admins (`organization_id is null`) may name one, and they must name it explicitly.
    """
    if principal.organization_id is not None:
        if requested is not None and requested != principal.organization_id:
            raise ForbiddenError("Request is scoped to a different organization")
        return principal.organization_id
    if requested is None:
        raise ForbiddenError("This account spans organizations; specify an organization_id")
    return requested
