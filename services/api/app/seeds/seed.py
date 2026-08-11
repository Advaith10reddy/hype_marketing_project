"""Idempotent seed: one organization, its settings, and a first `dev_admin`.

Seeds are scripts, not migrations (`02-DATA-MODEL.md` § Migration discipline). Re-running is safe: it
updates the settings row and leaves existing users alone.

    python -m app.seeds.seed --org-name "Westford Wines and Spirits" --admin-email you@example.com

Passwords come from the environment, never from source or a default:

    SEED_ADMIN_EMAIL=... SEED_ADMIN_PASSWORD=... python -m app.seeds.seed

With no password set the account is still created — it simply cannot sign in until someone runs
`python -m app.seeds.set_password`. That is the deliberate failure mode: a seeded account with a
known password is a backdoor, and this repository is handed to a client.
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
from app.core.passwords import MIN_PASSWORD_LENGTH, hash_password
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
DEFAULT_ORG_NAME = "Westford Wines and Spirits"
DEFAULT_ORG_TIMEZONE = "America/New_York"
DEFAULT_ORG_CITY = "Westford"
DEFAULT_ORG_STATE = "MA"
LEGACY_DEMO_ORG_NAME = "Demo Liquor & Wine"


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
    admin_password: str | None = None,
    client_email: str | None = None,
    client_name: str = "Demo Store Owner",
    client_subject: str | None = None,
    client_password: str | None = None,
) -> None:
    org = (
        await session.execute(select(Organization).where(Organization.name == org_name))
    ).scalar_one_or_none()

    if org is None and org_name == DEFAULT_ORG_NAME:
        org = (
            await session.execute(
                select(Organization).where(Organization.name == LEGACY_DEMO_ORG_NAME)
            )
        ).scalar_one_or_none()
        if org is not None:
            org.name = org_name
            org.legal_name = org_name
            org.timezone = timezone
            org.city = city
            org.state = state
            logger.info(
                "seed_organization_identity_migrated", extra={"organization_id": str(org.id)}
            )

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
        admin = User(
            organization_id=org.id,
            email=admin_email.lower(),
            display_name=admin_name,
            role=UserRole.DEV_ADMIN,
            auth_provider_id=admin_subject,
            is_active=True,
        )
        session.add(admin)
        logger.info("seed_admin_created", extra={"email": admin_email.lower()})
    else:
        logger.info("seed_admin_exists", extra={"email": admin_email.lower()})

    _apply_password(admin, admin_password, label="admin")

    # A client-role user so the client dashboard can be exercised too. The two apps admit different
    # roles, so one account cannot demonstrate both.
    if client_email:
        client_user = (
            await session.execute(select(User).where(User.email == client_email.lower()))
        ).scalar_one_or_none()

        if client_user is None:
            client_user = User(
                organization_id=org.id,
                email=client_email.lower(),
                display_name=client_name,
                role=UserRole.CLIENT_ADMIN,
                auth_provider_id=client_subject,
                is_active=True,
            )
            session.add(client_user)
            logger.info("seed_client_user_created", extra={"email": client_email.lower()})
        else:
            logger.info("seed_client_user_exists", extra={"email": client_email.lower()})

        _apply_password(client_user, client_password, label="client")

    await session.commit()

    # Phase 1 calendars. Both are idempotent and never overwrite a client's edits.
    themes_created = await seed_themes(session, org.id)
    logger.info("seed_themes_complete", extra={"themes_created": themes_created})

    holidays = await seed_holidays(session)
    logger.info(
        "seed_holidays_complete",
        extra={"holidays_created": holidays.created, "holidays_existing": holidays.existing},
    )


def _apply_password(user: User, password: str | None, *, label: str) -> None:
    """Set the password when one was supplied, and say plainly what happened when it was not.

    Re-running with the same env is how an operator resets a forgotten demo password, so this
    overwrites rather than skipping when a hash already exists.
    """
    if not password:
        if user.password_hash is None:
            logger.warning(
                "seed_password_not_set",
                extra={
                    "account": label,
                    "email": user.email,
                    "hint": f"set SEED_{label.upper()}_PASSWORD, or run app.seeds.set_password",
                },
            )
        return

    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(
            f"The {label} password is shorter than {MIN_PASSWORD_LENGTH} characters. "
            "Refusing to seed a weak credential."
        )

    user.password_hash = hash_password(password)
    logger.info("seed_password_set", extra={"account": label, "email": user.email})


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed the PourCast core tables")
    parser.add_argument(
        "--org-name",
        default=os.getenv("SEED_ORG_NAME", DEFAULT_ORG_NAME),
    )
    parser.add_argument("--timezone", default=os.getenv("SEED_ORG_TIMEZONE", DEFAULT_ORG_TIMEZONE))
    parser.add_argument("--city", default=os.getenv("SEED_ORG_CITY", DEFAULT_ORG_CITY))
    parser.add_argument("--state", default=os.getenv("SEED_ORG_STATE", DEFAULT_ORG_STATE))
    parser.add_argument("--admin-email", default=os.getenv("SEED_ADMIN_EMAIL", "admin@example.com"))
    parser.add_argument("--admin-name", default=os.getenv("SEED_ADMIN_NAME", "Demo Admin"))
    parser.add_argument(
        "--admin-subject",
        default=os.getenv("SEED_ADMIN_AUTH_PROVIDER_ID", "demo-admin"),
        help="Local `Bearer dev:<subject>` bypass identifier. Unrelated to password sign-in.",
    )
    parser.add_argument(
        "--admin-password",
        default=os.getenv("SEED_ADMIN_PASSWORD", ""),
        help="Env only (SEED_ADMIN_PASSWORD). Omit to leave the account unable to sign in.",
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
    parser.add_argument(
        "--client-password",
        default=os.getenv("SEED_CLIENT_PASSWORD", ""),
        help="Env only (SEED_CLIENT_PASSWORD). Omit to leave the account unable to sign in.",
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
            admin_password=args.admin_password or None,
            client_email=args.client_email or None,
            client_name=args.client_name,
            client_subject=args.client_subject or None,
            client_password=args.client_password or None,
        )
    logger.info("seed_complete")


if __name__ == "__main__":
    asyncio.run(main())
