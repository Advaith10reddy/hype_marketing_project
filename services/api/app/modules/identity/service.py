from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import Settings
from app.core.errors import UnauthorizedError
from app.core.passwords import hash_password, needs_rehash, verify_password
from app.core.tokens import issue_access_token
from app.modules.identity.schemas import (
    AuthenticatedUser,
    LoginResponse,
    MeResponse,
    OrganizationSummary,
)
from app.modules.organizations.models import Organization
from app.modules.users.models import User

logger = logging.getLogger(__name__)

#: One message for every failure mode below. A caller must not be able to tell "no such account" from
#: "wrong password" from "no password set" — that difference is an account-enumeration oracle, and for
#: a licensed retailer's control room the list of who has access is itself worth protecting.
INVALID_CREDENTIALS = "Email or password is incorrect"


async def authenticate(
    session: AsyncSession, *, email: str, password: str, settings: Settings
) -> LoginResponse:
    """Verify an email/password pair and mint an access token.

    Every rejection path costs one password verification (`verify_password` hashes against a dummy
    when there is nothing to compare), so the response time does not reveal whether the account
    exists.
    """
    user = (
        await session.execute(select(User).where(User.email == email.strip().lower()))
    ).scalar_one_or_none()

    password_matches = verify_password(password, user.password_hash if user else None)

    if user is None or not password_matches:
        logger.info("login_rejected", extra={"reason": "invalid_credentials"})
        raise UnauthorizedError(INVALID_CREDENTIALS, code="invalid_credentials")

    if not user.is_active:
        # Distinct from the credential failure on purpose: the password was right, so this is not an
        # enumeration leak — it is the deactivated person needing to know why they are locked out.
        logger.info("login_rejected", extra={"reason": "user_inactive", "user_id": str(user.id)})
        raise UnauthorizedError("This account has been deactivated", code="user_inactive")

    # Opportunistic upgrade: if the stored hash predates the current Argon2 parameters, a successful
    # login is the only moment we hold the plaintext and can rewrite it.
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        logger.info("password_hash_upgraded", extra={"user_id": str(user.id)})

    token = issue_access_token(
        settings,
        user_id=user.id,
        email=user.email,
        role=user.role.value,
        organization_id=user.organization_id,
    )
    await session.commit()

    logger.info("login_succeeded", extra={"user_id": str(user.id), "role": user.role.value})
    return LoginResponse(
        access_token=token.token,
        token_type="bearer",  # noqa: S106 — the scheme name, not a credential
        expires_in=token.expires_in,
        user=AuthenticatedUser(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            organization_id=user.organization_id,
        ),
    )


async def build_me_response(session: AsyncSession, principal: Principal) -> MeResponse:
    user = (await session.execute(select(User).where(User.id == principal.user_id))).scalar_one()

    organization: OrganizationSummary | None = None
    if user.organization_id is not None:
        org = (
            await session.execute(
                select(Organization).where(Organization.id == user.organization_id)
            )
        ).scalar_one_or_none()
        if org is not None:
            organization = OrganizationSummary.model_validate(org)

    return MeResponse(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        organization_id=user.organization_id,
        organization=organization,
    )
