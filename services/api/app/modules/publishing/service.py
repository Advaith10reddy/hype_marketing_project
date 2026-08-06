"""Publishing orchestration: turning approved drafts into live posts, safely.

The invariants, in order of how much damage breaking them would do:

1. **Only an approved, compliant draft publishes.** Re-checked here even though Phase 3 already
   enforced it, because this is the last point before something becomes public and irreversible.
2. **Never double-post.** A job that already has an `external_post_id` is finished, full stop. Retries,
   duplicate task deliveries, and a human clicking twice all hit the same guard.
3. **Media must be publicly reachable** before the platform is called — the APIs pull from URLs.
4. **Failures are informative.** A terminal failure records what happened so a human can act, and
   repeated auth failures pause the account rather than hammering it.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.modules.assets.models import Asset, RightsStatus
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditAction
from app.modules.compliance import service as compliance_service
from app.modules.generation.models import ComplianceStatus, DraftStatus, PostDraft
from app.modules.integrations.meta import MetaAuthError, MetaClient, MetaRateLimitError
from app.modules.integrations.models import (
    Platform,
    PlatformAccount,
    PlatformAccountStatus,
    PlatformCredential,
)
from app.modules.integrations.tiktok import TikTokAuthError, TikTokClient, TikTokRateLimitError
from app.modules.organizations.models import Organization, OrgSettings
from app.modules.publishing import rate_limit
from app.modules.publishing.models import (
    RETRYABLE_STATUSES,
    MediaUpload,
    PublishJob,
    PublishJobStatus,
    PublishMode,
)
from app.modules.publishing.publishers import (
    FacebookPublisher,
    InstagramPublisher,
    Publisher,
    PublishRequest,
    TikTokPublisher,
)

logger = logging.getLogger(__name__)

#: Default posting time when the org has no window configured, in the store's own timezone.
DEFAULT_POSTING_TIME = time(17, 30)

#: Auth failures in a row before the account is paused rather than retried.
CIRCUIT_BREAKER_THRESHOLD = 3


class PublishBlocked(ValidationFailedError):
    code = "publish_blocked"


@dataclass(slots=True)
class DispatchResult:
    considered: int
    published: int
    throttled: int
    failed: int
    job_ids: list[str]


# --- Job creation -----------------------------------------------------------


def _idempotency_key(draft_id: uuid.UUID, platform: Platform, scheduled_for: datetime) -> str:
    """One logical job per draft, platform, and slot.

    Including the slot means deliberately rescheduling creates a new job, while a retry of the same
    scheduled send does not.
    """
    return f"{draft_id}:{platform.value}:{scheduled_for.isoformat(timespec='minutes')}"


def resolve_posting_time(
    settings_row: OrgSettings | None, platform: Platform, target_date: Any, timezone: str
) -> datetime:
    """Turn a target date plus the org's posting window into a UTC instant.

    Posting windows are stored in the store's local time because that is how a shopkeeper thinks about
    them; UTC conversion happens here, once (CONVENTIONS.md).
    """
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        logger.warning("invalid_timezone_using_utc", extra={"timezone": timezone})
        zone = ZoneInfo("UTC")

    chosen = DEFAULT_POSTING_TIME
    windows = (settings_row.posting_windows or {}) if settings_row else {}
    raw = windows.get(platform.value) or windows.get("default")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if isinstance(raw, str):
        try:
            hour, minute = (int(part) for part in raw.split(":")[:2])
            chosen = time(hour, minute)
        except (ValueError, TypeError):
            logger.warning("invalid_posting_window", extra={"value": str(raw)})

    return datetime.combine(target_date, chosen, tzinfo=zone).astimezone(UTC)


async def create_jobs_for_draft(
    session: AsyncSession,
    draft: PostDraft,
    settings: Settings,
    *,
    scheduled_for: datetime | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> list[PublishJob]:
    """One job per target platform for an approved draft.

    Refuses anything not approved: the whole point of the approval queue is that this cannot be
    skipped.
    """
    if draft.status not in {DraftStatus.APPROVED, DraftStatus.SCHEDULED}:
        raise PublishBlocked(
            f"Only an approved draft can be published; this one is '{draft.status.value}'",
            code="draft_not_approved",
        )
    if draft.compliance_status is not ComplianceStatus.PASSED:
        raise PublishBlocked(
            "This draft has not passed the compliance check", code="compliance_failed"
        )

    organization = (
        await session.execute(select(Organization).where(Organization.id == draft.organization_id))
    ).scalar_one()
    settings_row = (
        await session.execute(
            select(OrgSettings).where(OrgSettings.organization_id == draft.organization_id)
        )
    ).scalar_one_or_none()

    accounts = {
        account.platform: account
        for account in (
            await session.execute(
                select(PlatformAccount).where(
                    PlatformAccount.organization_id == draft.organization_id
                )
            )
        )
        .scalars()
        .all()
    }

    created: list[PublishJob] = []
    for raw_platform in draft.target_platforms or []:
        try:
            platform = Platform(str(raw_platform))
        except ValueError:
            logger.warning("draft_has_unknown_platform", extra={"platform": str(raw_platform)})
            continue

        when = (
            scheduled_for
            or draft.scheduled_for
            or resolve_posting_time(
                settings_row, platform, draft.target_date, organization.timezone
            )
        )
        key = _idempotency_key(draft.id, platform, when)

        existing = (
            await session.execute(
                select(PublishJob).where(
                    PublishJob.organization_id == draft.organization_id,
                    PublishJob.idempotency_key == key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            created.append(existing)
            continue

        account = accounts.get(platform)
        job = PublishJob(
            organization_id=draft.organization_id,
            post_draft_id=draft.id,
            platform=platform,
            platform_account_id=account.id if account else None,
            scheduled_for=when,
            status=PublishJobStatus.QUEUED,
            # TikTok defaults to inbox unless the account has passed the audit.
            mode=_default_mode(platform, account),
            dry_run=account.dry_run if account else settings.publish_dry_run_default,
            idempotency_key=key,
        )
        session.add(job)
        created.append(job)

    draft.status = DraftStatus.SCHEDULED
    if scheduled_for is not None:
        draft.scheduled_for = scheduled_for

    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_SCHEDULED,
        actor_user_id=actor_user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={
            "platforms": [job.platform.value for job in created],
            "jobs": len(created),
        },
    )
    await session.commit()
    for job in created:
        await session.refresh(job)

    logger.info(
        "publish_jobs_created",
        extra={"draft_id": str(draft.id), "jobs": len(created)},
    )
    return created


def _default_mode(platform: Platform, account: PlatformAccount | None) -> PublishMode:
    if platform is not Platform.TIKTOK:
        return PublishMode.DIRECT
    return PublishMode.DIRECT if account and account.can_direct_post else PublishMode.INBOX


# --- Media hosting ----------------------------------------------------------


async def resolve_media_urls(session: AsyncSession, job: PublishJob, draft: PostDraft) -> list[str]:
    """The public URLs the platform will fetch, in the draft's order.

    Only cleared assets resolve. This is the last of several places that rule is enforced, and the
    only one where breaking it would put unlicensed media in front of the public.
    """
    asset_ids: list[uuid.UUID] = []
    for raw in draft.asset_ids or []:
        try:
            asset_ids.append(uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            continue

    if not asset_ids:
        raise PublishBlocked("This draft has no media attached", code="no_media")

    rows = (
        (
            await session.execute(
                select(Asset).where(
                    Asset.organization_id == job.organization_id,
                    Asset.id.in_(asset_ids),
                    Asset.rights_status == RightsStatus.CLEARED,
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {asset.id: asset for asset in rows}
    ordered = [by_id[asset_id] for asset_id in asset_ids if asset_id in by_id]

    if len(ordered) != len(asset_ids):
        raise PublishBlocked(
            "Some attached media is not cleared for publication", code="media_not_cleared"
        )

    urls: list[str] = []
    for position, asset in enumerate(ordered):
        if not asset.storage_url.startswith(("http://", "https://")):
            raise PublishBlocked(
                f"Asset {asset.id} has no publicly reachable URL", code="media_not_public"
            )
        urls.append(asset.storage_url)
        session.add(
            MediaUpload(
                organization_id=job.organization_id,
                asset_id=asset.id,
                publish_job_id=job.id,
                cdn_url=asset.storage_url,
                position=position,
            )
        )

    return urls


# --- Publisher construction -------------------------------------------------


async def _access_token(session: AsyncSession, account: PlatformAccount) -> str:
    credential = (
        await session.execute(
            select(PlatformCredential)
            .where(PlatformCredential.platform_account_id == account.id)
            .order_by(PlatformCredential.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if credential is None:
        raise PublishBlocked(
            f"No stored credential for the {account.platform.value} account",
            code="missing_credential",
        )
    if credential.expires_at is not None and credential.expires_at < datetime.now(tz=UTC):
        raise PublishBlocked(
            f"The {account.platform.value} token expired on {credential.expires_at:%Y-%m-%d}",
            code="token_expired",
        )
    return credential.access_token_encrypted


async def build_publisher(
    session: AsyncSession, account: PlatformAccount, settings: Settings
) -> Publisher:
    token = await _access_token(session, account)

    if account.platform is Platform.INSTAGRAM:
        return InstagramPublisher(MetaClient(token, api_version=settings.meta_api_version))
    if account.platform is Platform.FACEBOOK:
        return FacebookPublisher(MetaClient(token, api_version=settings.meta_api_version))
    return TikTokPublisher(
        TikTokClient(token, base_url=settings.tiktok_api_base),
        can_direct_post=account.can_direct_post,
    )


# --- Execution --------------------------------------------------------------


async def execute_job(
    session: AsyncSession,
    job: PublishJob,
    settings: Settings,
    *,
    publisher: Publisher | None = None,
    now: datetime | None = None,
) -> PublishJob:
    """Run one publish job. Idempotent, guarded, and audited."""
    now = now or datetime.now(tz=UTC)

    # Guard 1: already done. This is what makes a duplicate task delivery harmless.
    if job.already_published:
        logger.info("publish_job_already_published", extra={"job_id": str(job.id)})
        return job
    if job.status is PublishJobStatus.CANCELLED:
        return job

    draft = (
        await session.execute(select(PostDraft).where(PostDraft.id == job.post_draft_id))
    ).scalar_one_or_none()
    if draft is None:
        return await _fail(session, job, "The draft no longer exists", terminal=True)

    # Guard 2: the draft must still be approved and compliant. Someone may have rejected it, or edited
    # it into non-compliance, between scheduling and now.
    if draft.status not in {DraftStatus.SCHEDULED, DraftStatus.APPROVED}:
        return await _fail(
            session,
            job,
            f"The draft is '{draft.status.value}', not approved",
            terminal=True,
        )

    report = await compliance_service.run_check(session, draft, commit=False)
    if not report.passed:
        return await _fail(
            session,
            job,
            "The draft no longer passes the compliance check",
            terminal=True,
            detail={"failures": [check.rule for check in report.blocking_failures]},
        )

    account = None
    if job.platform_account_id is not None:
        account = (
            await session.execute(
                select(PlatformAccount).where(PlatformAccount.id == job.platform_account_id)
            )
        ).scalar_one_or_none()

    if account is None:
        return await _fail(
            session,
            job,
            f"No {job.platform.value} account is connected",
            terminal=True,
        )
    if account.status is not PlatformAccountStatus.CONNECTED:
        return await _throttle(
            session,
            job,
            f"The {job.platform.value} account is marked '{account.status.value}'",
        )

    # Guard 3: our own rate-limit accounting, so we decline locally instead of being throttled.
    verdict = await rate_limit.check(
        session,
        job.platform_account_id,
        daily_limit=settings.meta_daily_post_limit,
        hourly_limit=settings.meta_hourly_post_limit,
        now=now,
    )
    if not verdict.allowed:
        return await _throttle(session, job, verdict.reason or "Rate limited")

    job.status = PublishJobStatus.PROCESSING
    job.attempts += 1
    await session.commit()

    try:
        media_urls = await resolve_media_urls(session, job, draft)
        active_publisher = publisher or await build_publisher(session, account, settings)

        outcome = await active_publisher.publish(
            PublishRequest(
                external_account_id=account.external_account_id,
                caption=draft.caption,
                media_urls=media_urls,
                post_type=draft.post_type,
                first_comment=draft.first_comment,
                existing_child_ids=[str(item) for item in (job.external_child_ids or [])],
                existing_container_id=job.external_container_id,
                mode=job.mode,
                dry_run=job.dry_run,
            )
        )
    except (MetaAuthError, TikTokAuthError) as exc:
        await _register_auth_failure(session, account, exc.message)
        return await _fail(session, job, exc.message, terminal=False, detail={"kind": "auth"})
    except (MetaRateLimitError, TikTokRateLimitError) as exc:
        return await _throttle(session, job, exc.message)
    except PublishBlocked as exc:
        return await _fail(session, job, exc.message, terminal=True, detail={"code": exc.code})
    except Exception as exc:
        logger.exception("publish_job_failed", extra={"job_id": str(job.id)})
        terminal = job.attempts >= settings.publish_max_attempts
        return await _fail(session, job, str(exc), terminal=terminal)

    # Save whatever progress the platform gave us, so a retry can resume rather than restart.
    if outcome.container_id:
        job.external_container_id = outcome.container_id
    if outcome.child_ids:
        job.external_child_ids = outcome.child_ids

    if outcome.is_live:
        job.external_post_id = outcome.external_post_id
        job.permalink = outcome.permalink
        job.status = PublishJobStatus.PUBLISHED
        job.published_at = now
        job.last_error = {}
        draft.status = DraftStatus.PUBLISHED

        audit_service.record(
            session,
            organization_id=job.organization_id,
            action=AuditAction.POST_PUBLISHED,
            entity_type="publish_job",
            entity_id=job.id,
            detail={
                "platform": job.platform.value,
                "external_post_id": job.external_post_id,
                "permalink": job.permalink,
            },
        )
    else:
        # Dry run, or a TikTok inbox upload: real work happened but nothing is public.
        job.status = PublishJobStatus.CONTAINER_CREATED
        job.last_error = {"note": outcome.note} if outcome.note else {}

    await session.commit()
    await session.refresh(job)

    logger.info(
        "publish_job_complete",
        extra={
            "job_id": str(job.id),
            "platform": job.platform.value,
            "status": job.status.value,
            "dry_run": job.dry_run,
        },
    )
    return job


async def _fail(
    session: AsyncSession,
    job: PublishJob,
    message: str,
    *,
    terminal: bool,
    detail: dict[str, Any] | None = None,
) -> PublishJob:
    job.status = PublishJobStatus.FAILED if terminal else PublishJobStatus.QUEUED
    job.last_error = {
        "message": message,
        "terminal": terminal,
        "attempts": job.attempts,
        **(detail or {}),
    }
    await session.commit()
    await session.refresh(job)
    logger.warning(
        "publish_job_error",
        extra={"job_id": str(job.id), "terminal": terminal, "error_message": message},
    )
    return job


async def _throttle(session: AsyncSession, job: PublishJob, reason: str) -> PublishJob:
    """Hold the job rather than failing it: nothing is wrong with the content."""
    job.status = PublishJobStatus.THROTTLED
    job.last_error = {"message": reason, "throttled": True}
    await session.commit()
    await session.refresh(job)
    return job


async def _register_auth_failure(
    session: AsyncSession, account: PlatformAccount, message: str
) -> None:
    """Circuit breaker: repeated auth failures pause the account instead of hammering the platform.

    A bad token does not fix itself, and a stream of rejected calls is what gets an app's access
    reviewed.
    """
    recent_failures = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PublishJob)
                .where(
                    PublishJob.platform_account_id == account.id,
                    PublishJob.status.in_([PublishJobStatus.FAILED, PublishJobStatus.QUEUED]),
                    PublishJob.updated_at >= datetime.now(tz=UTC) - timedelta(hours=1),
                )
            )
        ).scalar_one()
    )

    if recent_failures + 1 >= CIRCUIT_BREAKER_THRESHOLD:
        account.status = PlatformAccountStatus.EXPIRED
        account.status_detail = f"Authentication failing: {message}"
        account.last_checked_at = datetime.now(tz=UTC)
        logger.error(
            "platform_account_paused",
            extra={"account_id": str(account.id), "platform": account.platform.value},
        )
    await session.commit()


# --- Dispatch, retry, cancel ------------------------------------------------


async def due_jobs(
    session: AsyncSession, *, now: datetime | None = None, limit: int = 50
) -> list[PublishJob]:
    """Jobs whose time has come. Throttled jobs are included so they get another chance."""
    now = now or datetime.now(tz=UTC)
    rows = (
        (
            await session.execute(
                select(PublishJob)
                .where(
                    PublishJob.status.in_([PublishJobStatus.QUEUED, PublishJobStatus.THROTTLED]),
                    PublishJob.scheduled_for <= now,
                )
                .order_by(PublishJob.scheduled_for)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


async def dispatch_due(
    session: AsyncSession, settings: Settings, *, now: datetime | None = None
) -> DispatchResult:
    """What the scheduler tick calls. One failing job must not stop the others."""
    jobs = await due_jobs(session, now=now)
    published = throttled = failed = 0

    for job in jobs:
        result = await execute_job(session, job, settings, now=now)
        if result.status is PublishJobStatus.PUBLISHED:
            published += 1
        elif result.status is PublishJobStatus.THROTTLED:
            throttled += 1
        elif result.status is PublishJobStatus.FAILED:
            failed += 1

    return DispatchResult(
        considered=len(jobs),
        published=published,
        throttled=throttled,
        failed=failed,
        job_ids=[str(job.id) for job in jobs],
    )


async def get_job(
    session: AsyncSession, organization_id: uuid.UUID, job_id: uuid.UUID
) -> PublishJob:
    job = (
        await session.execute(
            select(PublishJob).where(
                PublishJob.id == job_id, PublishJob.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise NotFoundError("Publish job not found")
    return job


async def retry_job(session: AsyncSession, job: PublishJob) -> PublishJob:
    if job.already_published:
        raise ConflictError(
            "This job already published; retrying would create a duplicate post",
            code="already_published",
        )
    if job.status not in RETRYABLE_STATUSES:
        raise ConflictError(
            f"A job with status '{job.status.value}' cannot be retried",
            code="invalid_status_transition",
        )

    job.status = PublishJobStatus.QUEUED
    job.last_error = {}
    await session.commit()
    await session.refresh(job)
    return job


async def cancel_job(session: AsyncSession, job: PublishJob) -> PublishJob:
    if job.already_published:
        raise ConflictError("This job already published and cannot be cancelled")

    job.status = PublishJobStatus.CANCELLED
    await session.commit()
    await session.refresh(job)
    return job


async def list_jobs(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    status: PublishJobStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PublishJob], int]:
    conditions = [PublishJob.organization_id == organization_id]
    if status is not None:
        conditions.append(PublishJob.status == status)

    total = int(
        (
            await session.execute(select(func.count()).select_from(PublishJob).where(*conditions))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(PublishJob)
                .where(*conditions)
                .order_by(PublishJob.scheduled_for.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total
