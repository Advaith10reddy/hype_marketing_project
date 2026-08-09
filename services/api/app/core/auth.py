"""Authentication and org scoping.

Identity is database-backed: `POST /auth/login` verifies an email/password pair against the `users`
table and mints an access token this service signs itself (`core/tokens.py`). There is no external
identity provider in the request path.

What did **not** change when Clerk was removed: **the database is the source of truth for role and
organization** — never the token claims. The token names a user; every request re-reads that user's
row. That keeps role changes (and the handover reassignment of `dev_*` roles to client staff) instant
and auditable, and means a token minted before a demotion cannot carry the old privileges.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.logging import organization_id_var, user_id_var
from app.core.tokens import decode_access_token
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
    display_name: str | None = None
    auth_provider_id: str | None = None

    @property
    def is_dev(self) -> bool:
        return self.role in DEV_ROLES

    @property
    def is_client(self) -> bool:
        return self.role in CLIENT_ROLES


def principal_from_user(user: User) -> Principal:
    return Principal(
        user_id=user.id,
        organization_id=user.organization_id,
        role=user.role,
        email=user.email,
        display_name=user.display_name,
        auth_provider_id=user.auth_provider_id,
    )


async def load_active_user(session: AsyncSession, user_id: UUID) -> User:
    """The user a verified token names, or a 403 explaining why they cannot be admitted."""
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        # The token verified, so it was ours — the row is simply gone (deleted after a handover).
        raise ForbiddenError(
            "This account has not been provisioned for PourCast",
            code="user_not_provisioned",
        )
    _assert_active(user)
    return user


async def resolve_dev_subject(session: AsyncSession, subject: str) -> User:
    """Local-only bypass path: map `Bearer dev:<auth_provider_id>` to a provisioned row.

    Users are provisioned by an admin (or the seed script), never auto-created — this is a regulated-
    category control room, so "anyone with a token gets in" is not acceptable.
    """
    user = (
        await session.execute(select(User).where(User.auth_provider_id == subject))
    ).scalar_one_or_none()
    if user is None:
        raise ForbiddenError(
            "This account has not been provisioned for PourCast",
            code="user_not_provisioned",
        )
    _assert_active(user)
    return user


def _assert_active(user: User) -> None:
    if not user.is_active:
        raise ForbiddenError("This account has been deactivated", code="user_inactive")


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
        logger.warning("dev_auth_bypass_used", extra={"subject": subject})
        user = await resolve_dev_subject(session, subject)
    else:
        claims = decode_access_token(token, settings)
        user = await load_active_user(session, claims.user_id)

    principal = principal_from_user(user)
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
