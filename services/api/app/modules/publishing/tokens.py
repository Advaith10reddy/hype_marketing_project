"""Token health.

A silently expired token is the failure mode that hurts most: posts stop going out and nothing
obviously breaks until someone notices the feed has gone quiet. So a scheduled job validates every
connected account and flips `platform_account.status` the moment something is wrong, which surfaces in
the dashboard's health panel.

Meta's System User tokens do not expire, which is exactly why `04-EXTERNAL-INTEGRATIONS.md` prefers
them — and why they also survive handover.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.integrations.meta import MetaClient, MetaError
from app.modules.integrations.models import (
    Platform,
    PlatformAccount,
    PlatformAccountStatus,
    PlatformCredential,
)

logger = logging.getLogger(__name__)

#: Warn this far ahead of expiry so there is time to act.
EXPIRY_WARNING_WINDOW = timedelta(days=7)


@dataclass(slots=True)
class AccountHealth:
    account: PlatformAccount
    status: PlatformAccountStatus
    detail: str | None
    expires_at: datetime | None


async def check_account(
    session: AsyncSession, account: PlatformAccount, settings: Settings
) -> AccountHealth:
    """Validate one account's stored credential."""
    credential = (
        await session.execute(
            select(PlatformCredential)
            .where(PlatformCredential.platform_account_id == account.id)
            .order_by(PlatformCredential.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    now = datetime.now(tz=UTC)

    if credential is None:
        return AccountHealth(account, PlatformAccountStatus.ERROR, "No stored credential", None)

    if credential.expires_at is not None:
        if credential.expires_at <= now:
            return AccountHealth(
                account,
                PlatformAccountStatus.EXPIRED,
                f"Token expired on {credential.expires_at:%Y-%m-%d}",
                credential.expires_at,
            )
        if credential.expires_at - now <= EXPIRY_WARNING_WINDOW:
            days = (credential.expires_at - now).days
            logger.warning(
                "platform_token_expiring_soon",
                extra={"account_id": str(account.id), "days_remaining": days},
            )

    # Meta can tell us authoritatively; TikTok has no equivalent cheap check, so we trust the
    # recorded expiry there and let a failed publish flip the status.
    if account.platform in {Platform.INSTAGRAM, Platform.FACEBOOK}:
        try:
            data = await MetaClient(
                credential.access_token_encrypted, api_version=settings.meta_api_version
            ).debug_token()
        except MetaError as exc:
            return AccountHealth(
                account, PlatformAccountStatus.ERROR, exc.message, credential.expires_at
            )

        if not data.get("is_valid", True):
            return AccountHealth(
                account,
                PlatformAccountStatus.EXPIRED,
                str(data.get("error", {}).get("message") or "Meta reports the token is invalid"),
                credential.expires_at,
            )

    return AccountHealth(account, PlatformAccountStatus.CONNECTED, None, credential.expires_at)


async def refresh_all(session: AsyncSession, settings: Settings) -> list[AccountHealth]:
    """What the scheduled token job calls. One bad account must not hide the others."""
    accounts = (await session.execute(select(PlatformAccount))).scalars().all()

    results: list[AccountHealth] = []
    for account in accounts:
        try:
            health = await check_account(session, account, settings)
        except Exception as exc:
            logger.exception("token_health_check_failed", extra={"account_id": str(account.id)})
            health = AccountHealth(account, PlatformAccountStatus.ERROR, str(exc), None)

        if account.status is not health.status or account.status_detail != health.detail:
            logger.info(
                "platform_account_status_changed",
                extra={
                    "account_id": str(account.id),
                    "from": account.status.value,
                    "to": health.status.value,
                },
            )
        account.status = health.status
        account.status_detail = health.detail
        account.last_checked_at = datetime.now(tz=UTC)
        results.append(health)

    await session.commit()
    return results
