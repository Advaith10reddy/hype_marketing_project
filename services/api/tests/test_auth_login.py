"""Database-backed sign-in.

The two properties worth protecting here are that a token names a user but never *authorises* one —
role and organization are re-read from the database on every request — and that a failed login says
nothing about whether the account exists.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import UnauthorizedError
from app.core.passwords import hash_password, needs_rehash, verify_password
from app.core.tokens import ALGORITHM, decode_access_token, issue_access_token
from app.models import Organization, User, UserRole
from tests.conftest import DEMO_EMAIL, DEMO_PASSWORD


async def login(client: AsyncClient, email: str, password: str):
    return await client.post("/auth/login", json={"email": email, "password": password})


# --- The happy path -------------------------------------------------------


async def test_login_returns_a_token_and_the_user(
    client: AsyncClient, admin_user: User, organization: Organization
) -> None:
    response = await login(client, DEMO_EMAIL, DEMO_PASSWORD)

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == get_settings().auth_access_token_ttl_seconds
    assert body["user"] == {
        "id": str(admin_user.id),
        "email": DEMO_EMAIL,
        "display_name": "Demo Admin",
        "role": UserRole.DEV_ADMIN.value,
        "organization_id": str(organization.id),
    }
    assert body["access_token"]


async def test_the_token_from_login_authenticates_me(
    client: AsyncClient, admin_user: User, organization: Organization
) -> None:
    """The whole loop the dashboards run: log in, then call /me with the token."""
    token = (await login(client, DEMO_EMAIL, DEMO_PASSWORD)).json()["access_token"]

    response = await client.get("/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(admin_user.id)
    assert body["role"] == UserRole.DEV_ADMIN.value
    assert body["organization_id"] == str(organization.id)
    assert body["organization"]["name"] == "Demo Liquor & Wine"


async def test_the_email_lookup_is_case_and_whitespace_insensitive(
    client: AsyncClient, admin_user: User
) -> None:
    response = await login(client, f"  {DEMO_EMAIL.upper()}  ", DEMO_PASSWORD)

    assert response.status_code == 200


# --- Rejections -----------------------------------------------------------


async def test_a_wrong_password_is_refused(client: AsyncClient, admin_user: User) -> None:
    response = await login(client, DEMO_EMAIL, "not-the-password")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_an_unknown_email_is_indistinguishable_from_a_wrong_password(
    client: AsyncClient, admin_user: User
) -> None:
    """Anything that separates these two is an account-enumeration oracle."""
    unknown = await login(client, "nobody@example.com", DEMO_PASSWORD)
    wrong = await login(client, DEMO_EMAIL, "not-the-password")

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


async def test_an_account_without_a_password_cannot_sign_in(
    client: AsyncClient, session: AsyncSession, organization: Organization
) -> None:
    """Rows provisioned before password auth existed have no hash. They must not be a way in."""
    session.add(
        User(
            organization_id=organization.id,
            email="legacy@example.com",
            role=UserRole.DEV_REVIEWER,
            password_hash=None,
        )
    )
    await session.commit()

    response = await login(client, "legacy@example.com", "")

    assert response.status_code == 422  # empty password fails validation before any lookup

    response = await login(client, "legacy@example.com", "anything-at-all")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_a_deactivated_user_is_told_why(
    client: AsyncClient, session: AsyncSession, admin_user: User
) -> None:
    """Handover deactivates agency accounts. The password was right, so this leaks nothing."""
    admin_user.is_active = False
    await session.commit()

    response = await login(client, DEMO_EMAIL, DEMO_PASSWORD)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "user_inactive"


# --- Token handling -------------------------------------------------------


async def test_me_rejects_a_token_signed_with_another_secret(
    client: AsyncClient, admin_user: User, settings: Settings
) -> None:
    forged = jwt.encode(
        {
            "sub": str(admin_user.id),
            "typ": "access",
            "iss": settings.auth_token_issuer,
            "aud": settings.auth_token_audience,
            "iat": int(datetime.now(tz=UTC).timestamp()),
            "exp": int((datetime.now(tz=UTC) + timedelta(hours=1)).timestamp()),
        },
        "a-different-secret-entirely-not-the-real-one",
        algorithm=ALGORITHM,
    )

    response = await client.get("/me", headers={"Authorization": f"Bearer {forged}"})

    assert response.status_code == 401


async def test_an_expired_token_is_refused(
    client: AsyncClient, admin_user: User, settings: Settings
) -> None:
    expired = issue_access_token(
        settings,
        user_id=admin_user.id,
        email=admin_user.email,
        role=admin_user.role.value,
        organization_id=admin_user.organization_id,
        now=datetime.now(tz=UTC) - timedelta(days=30),
    )

    response = await client.get("/me", headers={"Authorization": f"Bearer {expired.token}"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "token_expired"


async def test_a_token_naming_a_deleted_user_is_refused(
    client: AsyncClient, settings: Settings
) -> None:
    orphan = issue_access_token(
        settings,
        user_id=uuid.uuid4(),
        email="ghost@example.com",
        role=UserRole.DEV_ADMIN.value,
        organization_id=uuid.uuid4(),
    )

    response = await client.get("/me", headers={"Authorization": f"Bearer {orphan.token}"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "user_not_provisioned"


async def test_the_claims_never_override_the_database(
    client: AsyncClient, session: AsyncSession, admin_user: User, settings: Settings
) -> None:
    """A token minted while the user was an admin must not survive their demotion.

    This is the property the external-provider flow had and that removing it would have quietly
    lost: the token is an identity assertion, not a capability.
    """
    elevated = issue_access_token(
        settings,
        user_id=admin_user.id,
        email=admin_user.email,
        role=UserRole.DEV_ADMIN.value,
        organization_id=admin_user.organization_id,
    )

    admin_user.role = UserRole.CLIENT_VIEWER
    await session.commit()

    response = await client.get("/me", headers={"Authorization": f"Bearer {elevated.token}"})

    assert response.status_code == 200
    assert response.json()["role"] == UserRole.CLIENT_VIEWER.value


async def test_a_token_of_the_wrong_type_is_refused(admin_user: User, settings: Settings) -> None:
    """`typ` stops a token signed for some other purpose being replayed as an access token."""
    other_purpose = jwt.encode(
        {
            "sub": str(admin_user.id),
            "typ": "password_reset",
            "iss": settings.auth_token_issuer,
            "aud": settings.auth_token_audience,
            "iat": int(datetime.now(tz=UTC).timestamp()),
            "exp": int((datetime.now(tz=UTC) + timedelta(hours=1)).timestamp()),
        },
        settings.auth_token_secret.get_secret_value(),
        algorithm=ALGORITHM,
    )

    with pytest.raises(UnauthorizedError):
        decode_access_token(other_purpose, settings)


async def test_issued_tokens_round_trip_with_their_claims(
    admin_user: User, settings: Settings
) -> None:
    issued = issue_access_token(
        settings,
        user_id=admin_user.id,
        email=admin_user.email,
        role=admin_user.role.value,
        organization_id=admin_user.organization_id,
    )
    claims = decode_access_token(issued.token, settings)

    assert claims.user_id == admin_user.id
    assert claims.email == admin_user.email
    assert claims.role == admin_user.role.value
    assert claims.organization_id == admin_user.organization_id
    assert claims.expires_at - claims.issued_at == timedelta(
        seconds=settings.auth_access_token_ttl_seconds
    )


# --- Logout ---------------------------------------------------------------


async def test_logout_succeeds_without_a_token(client: AsyncClient) -> None:
    """Signing out with an already-expired token must not fail — the client just clears it."""
    response = await client.post("/auth/logout")

    assert response.status_code == 200
    assert response.json()["status"] == "signed_out"


# --- Hashing --------------------------------------------------------------


def test_a_hash_is_salted_and_verifiable() -> None:
    first = hash_password(DEMO_PASSWORD)
    second = hash_password(DEMO_PASSWORD)

    assert first != second  # per-hash salt
    assert first.startswith("$argon2id$")
    assert verify_password(DEMO_PASSWORD, first)
    assert not verify_password("something-else", first)


def test_verifying_against_no_hash_is_false_but_still_does_the_work() -> None:
    assert verify_password(DEMO_PASSWORD, None) is False


def test_a_current_hash_does_not_need_rehashing() -> None:
    assert needs_rehash(hash_password(DEMO_PASSWORD)) is False
    assert needs_rehash("not-a-hash") is True
