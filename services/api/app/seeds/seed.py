"""Idempotent seed: one organization, its settings, and a first `dev_admin`.

Seeds are scripts, not migrations (`02-DATA-MODEL.md` § Migration discipline). Re-running is safe: it
updates the settings row and leaves existing users alone.

    python -m app.seeds.seed --org-name "Demo Liquor & Wine" --admin-email you@example.com

The admin's `auth_provider_id` can be left unset — the first sign-in binds it by matching the email.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_sessionmaker
from app.core.logging import configure_logging
from app.models import Organization, OrganizationStatus, OrgSettings, User, UserRole
from app.modules.calendars.service import seed_holidays, seed_themes

logger = logging.getLogger("app.seed")

# Compliance text is configuration, not code, so the client can tune it without a redeploy
# (03-COMPLIANCE-AND-GUARDRAILS.md). These are the starting values, not the law.
DEFAULT_COMPLIANCE_STRINGS: dict[str, object] = {
    "age_disclaimer": "21+ only.",
    "responsibility_line": "Please drink responsibly.",
    "required_hashtags": ["#DrinkResponsibly", "#21Plus"],
}

# Times are in the organization's timezone; the scheduler converts to UTC at queue time.
DEFAULT_POSTING_WINDOWS: dict[str, object] = {
    "instagram": ["11:30", "17:30"],
    "facebook": ["12:00", "18:00"],
    "tiktok": ["16:00", "19:30"],
}

# Phase 2 owns the real weights; seeded empty so nothing silently depends on placeholder numbers.
DEFAULT_SCORING_WEIGHTS: dict[str, object] = {}

DEFAULT_HASHTAGS: list[str] = ["#DrinkResponsibly", "#21Plus"]


async def seed(
    session: AsyncSession,
    *,
    org_name: str,
    timezone: str,
    city: str | None,
    state: str | None,
    admin_email: str,
    admin_name: str,
    admin_subject: str | None,
    client_email: str | None = None,
    client_name: str = "Demo Store Owner",
    client_subject: str | None = None,
) -> None:
    org = (
        await session.execute(select(Organization).where(Organization.name == org_name))
    ).scalar_one_or_none()

    if org is None:
        org = Organization(
            name=org_name,
            legal_name=org_name,
            timezone=timezone,
            city=city,
            state=state,
            country="US",
            status=OrganizationStatus.ACTIVE,
        )
        session.add(org)
        await session.flush()
        logger.info("seed_organization_created", extra={"organization_id": str(org.id)})
    else:
        logger.info("seed_organization_exists", extra={"organization_id": str(org.id)})

    settings_row = (
        await session.execute(select(OrgSettings).where(OrgSettings.organization_id == org.id))
    ).scalar_one_or_none()

    if settings_row is None:
        session.add(
            OrgSettings(
                organization_id=org.id,
                posting_windows=DEFAULT_POSTING_WINDOWS,
                scoring_weights=DEFAULT_SCORING_WEIGHTS,
                compliance_strings=DEFAULT_COMPLIANCE_STRINGS,
                client_approval_required=False,
                default_hashtags=DEFAULT_HASHTAGS,
            )
        )
        logger.info("seed_org_settings_created")
    else:
        # Backfill only what is missing, so client edits are never overwritten by a re-run.
        if not settings_row.compliance_strings:
            settings_row.compliance_strings = DEFAULT_COMPLIANCE_STRINGS
        if not settings_row.posting_windows:
            settings_row.posting_windows = DEFAULT_POSTING_WINDOWS
        if not settings_row.default_hashtags:
            settings_row.default_hashtags = DEFAULT_HASHTAGS
        logger.info("seed_org_settings_exists")

    admin = (
        await session.execute(select(User).where(User.email == admin_email.lower()))
    ).scalar_one_or_none()

    if admin is None:
        session.add(
            User(
                organization_id=org.id,
                email=admin_email.lower(),
                display_name=admin_name,
                role=UserRole.DEV_ADMIN,
                auth_provider_id=admin_subject,
                is_active=True,
            )
        )
        logger.info("seed_admin_created", extra={"email": admin_email.lower()})
    else:
        logger.info("seed_admin_exists", extra={"email": admin_email.lower()})

    # A client-role user so the client dashboard can be exercised too. The two apps admit different
    # roles, so one account cannot demonstrate both.
    if client_email:
        client_user = (
            await session.execute(select(User).where(User.email == client_email.lower()))
        ).scalar_one_or_none()

        if client_user is None:
            session.add(
                User(
                    organization_id=org.id,
                    email=client_email.lower(),
                    display_name=client_name,
                    role=UserRole.CLIENT_ADMIN,
                    auth_provider_id=client_subject,
                    is_active=True,
                )
            )
            logger.info("seed_client_user_created", extra={"email": client_email.lower()})
        else:
            logger.info("seed_client_user_exists", extra={"email": client_email.lower()})

    await session.commit()

    # Phase 1 calendars. Both are idempotent and never overwrite a client's edits.
    themes_created = await seed_themes(session, org.id)
    logger.info("seed_themes_complete", extra={"themes_created": themes_created})

    holidays = await seed_holidays(session)
    logger.info(
        "seed_holidays_complete",
        extra={"holidays_created": holidays.created, "holidays_existing": holidays.existing},
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed the PourCast core tables")
    parser.add_argument("--org-name", default=os.getenv("SEED_ORG_NAME", "Demo Liquor & Wine"))
    parser.add_argument("--timezone", default=os.getenv("SEED_ORG_TIMEZONE", "America/Chicago"))
    parser.add_argument("--city", default=os.getenv("SEED_ORG_CITY", "Austin"))
    parser.add_argument("--state", default=os.getenv("SEED_ORG_STATE", "TX"))
    parser.add_argument("--admin-email", default=os.getenv("SEED_ADMIN_EMAIL", "admin@example.com"))
    parser.add_argument("--admin-name", default=os.getenv("SEED_ADMIN_NAME", "Demo Admin"))
    parser.add_argument(
        "--admin-subject",
        default=os.getenv("SEED_ADMIN_AUTH_PROVIDER_ID", "demo-admin"),
        help="Auth provider subject. Local dev uses it as `Bearer dev:<subject>`.",
    )
    parser.add_argument(
        "--client-email",
        default=os.getenv("SEED_CLIENT_EMAIL", "owner@example.com"),
        help="Demo client_admin account, so the client dashboard is exercisable. Empty to skip.",
    )
    parser.add_argument("--client-name", default=os.getenv("SEED_CLIENT_NAME", "Demo Store Owner"))
    parser.add_argument(
        "--client-subject", default=os.getenv("SEED_CLIENT_AUTH_PROVIDER_ID", "demo-client")
    )
    return parser.parse_args()


async def main() -> None:
    configure_logging()
    args = parse_args()
    async with get_sessionmaker()() as session:
        await seed(
            session,
            org_name=args.org_name,
            timezone=args.timezone,
            city=args.city,
            state=args.state,
            admin_email=args.admin_email,
            admin_name=args.admin_name,
            admin_subject=args.admin_subject or None,
            client_email=args.client_email or None,
            client_name=args.client_name,
            client_subject=args.client_subject or None,
        )
    logger.info("seed_complete")


if __name__ == "__main__":
    asyncio.run(main())
