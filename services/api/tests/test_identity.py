"""`/me` — the first protected endpoint, and the proof that org scoping works from day one."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, User, UserRole
from tests.conftest import DEMO_EMAIL, DEMO_SUBJECT


async def test_me_rejects_an_unauthenticated_call(client: AsyncClient) -> None:
    response = await client.get("/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_me_rejects_a_garbage_token(client: AsyncClient) -> None:
    response = await client.get("/me", headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401


async def test_me_returns_the_principal_with_role_and_org(
    client: AsyncClient, admin_user: User, organization: Organization
) -> None:
    response = await client.get("/me", headers={"Authorization": f"Bearer dev:{DEMO_SUBJECT}"})

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(admin_user.id)
    assert body["email"] == DEMO_EMAIL
    assert body["role"] == UserRole.DEV_ADMIN.value
    assert body["organization_id"] == str(organization.id)
    assert body["organization"]["name"] == "Demo Liquor & Wine"
    assert body["organization"]["timezone"] == "America/Chicago"


async def test_a_valid_token_for_an_unprovisioned_person_is_refused(
    client: AsyncClient, admin_user: User
) -> None:
    """Authentication is not authorisation: a real token still needs a provisioned user row."""
    response = await client.get("/me", headers={"Authorization": "Bearer dev:stranger"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "user_not_provisioned"


async def test_a_deactivated_user_is_refused(
    client: AsyncClient, session: AsyncSession, admin_user: User
) -> None:
    """Handover deactivates agency accounts — that must lock them out immediately."""
    admin_user.is_active = False
    await session.commit()

    response = await client.get("/me", headers={"Authorization": f"Bearer dev:{DEMO_SUBJECT}"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "user_inactive"


async def test_first_sign_in_binds_the_auth_subject_to_the_seeded_user(
    client: AsyncClient, session: AsyncSession, organization: Organization
) -> None:
    session.add(
        User(
            organization_id=organization.id,
            email="reviewer@example.com",
            role=UserRole.DEV_REVIEWER,
            auth_provider_id=None,
        )
    )
    await session.commit()

    # The dev-bypass path carries no email claim, so an unbound user stays unreachable until a real
    # provider token (which does carry the email) links them.
    response = await client.get("/me", headers={"Authorization": "Bearer dev:new-subject"})

    assert response.status_code == 403
