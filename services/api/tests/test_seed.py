"""The seed is a script, not a migration, so it must be safe to run on every deploy."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, OrgSettings, User, UserRole
from app.seeds.seed import (
    DEFAULT_ORG_CITY,
    DEFAULT_ORG_NAME,
    DEFAULT_ORG_STATE,
    DEFAULT_ORG_TIMEZONE,
    seed,
)

SEED_ARGS = {
    "org_name": "Demo Liquor & Wine",
    "timezone": "America/Chicago",
    "city": "Austin",
    "state": "TX",
    "admin_email": "Admin@Example.com",
    "admin_name": "Demo Admin",
    "admin_subject": "demo-admin",
}


async def test_seed_creates_org_settings_and_admin(session: AsyncSession) -> None:
    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]

    org = (await session.execute(select(Organization))).scalar_one()
    assert org.timezone == "America/Chicago"
    assert org.country == "US"

    settings_row = (await session.execute(select(OrgSettings))).scalar_one()
    assert settings_row.organization_id == org.id
    assert "21+" in str(settings_row.compliance_strings["age_disclaimer"])
    assert "#DrinkResponsibly" in settings_row.default_hashtags
    # Human approval is the product, not a default someone can flip off by accident.
    assert settings_row.client_approval_required is False

    admin = (await session.execute(select(User))).scalar_one()
    assert admin.email == "admin@example.com"
    assert admin.role is UserRole.DEV_ADMIN
    assert admin.organization_id == org.id


async def test_seed_can_add_a_client_role_user(session: AsyncSession) -> None:
    """The two dashboards admit different roles, so demoing both needs two accounts."""
    args = {**SEED_ARGS, "client_email": "Owner@Example.com", "client_subject": "demo-client"}

    await seed(session, **args)  # type: ignore[arg-type]
    await seed(session, **args)  # type: ignore[arg-type]

    owner = (
        await session.execute(select(User).where(User.email == "owner@example.com"))
    ).scalar_one()
    assert owner.role is UserRole.CLIENT_ADMIN
    assert owner.auth_provider_id == "demo-client"

    count = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    assert count == 2


async def test_seed_is_idempotent(session: AsyncSession) -> None:
    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]
    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]

    for model in (Organization, OrgSettings, User):
        count = (await session.execute(select(func.count()).select_from(model))).scalar_one()
        assert count == 1


async def test_default_seed_migrates_the_legacy_demo_store_identity(
    session: AsyncSession,
) -> None:
    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]

    await seed(
        session,
        **{
            **SEED_ARGS,
            "org_name": DEFAULT_ORG_NAME,
            "timezone": DEFAULT_ORG_TIMEZONE,
            "city": DEFAULT_ORG_CITY,
            "state": DEFAULT_ORG_STATE,
        },
    )  # type: ignore[arg-type]

    org = (await session.execute(select(Organization))).scalar_one()
    assert org.name == "Westford Wines and Spirits"
    assert (org.city, org.state, org.timezone) == (
        "Westford",
        "MA",
        "America/New_York",
    )


async def test_reseeding_does_not_overwrite_client_edits(session: AsyncSession) -> None:
    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]

    settings_row = (await session.execute(select(OrgSettings))).scalar_one()
    settings_row.compliance_strings = {"age_disclaimer": "21+ only. Drink responsibly, y'all."}
    settings_row.default_hashtags = ["#ATXWine"]
    await session.commit()

    await seed(session, **SEED_ARGS)  # type: ignore[arg-type]

    settings_row = (await session.execute(select(OrgSettings))).scalar_one()
    assert settings_row.compliance_strings == {
        "age_disclaimer": "21+ only. Drink responsibly, y'all."
    }
    assert settings_row.default_hashtags == ["#ATXWine"]
