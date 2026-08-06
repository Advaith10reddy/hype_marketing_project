"""Publishing.

This is the only irreversible operation in the system: a duplicate or non-compliant post is visible to
the client's customers and cannot be taken back cleanly. So the tests concentrate on the guards —
idempotency, approval state, media rights, rate limits, and the circuit breaker.

No test touches a real platform API (`PHASE-4`: sandbox/test only, and CI never publishes).
"""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError
from app.models import (
    AssetSource,
    AuditAction,
    AuditLog,
    MediaUpload,
    Organization,
    OrgSettings,
    Platform,
    PlatformAccount,
    PlatformAccountStatus,
    PlatformCredential,
    PostDraft,
    PublishJob,
    PublishJobStatus,
    PublishMode,
    RightsStatus,
    TokenType,
)
from app.modules.assets.schemas import AssetRegister
from app.modules.assets.service import register_asset
from app.modules.compliance import service as compliance_service
from app.modules.generation.enums import PostType
from app.modules.generation.models import ComplianceStatus, DraftStatus
from app.modules.integrations.meta import MetaAuthError, MetaRateLimitError, classify_error
from app.modules.integrations.tiktok import CreatorInfo, PrivacyLevel
from app.modules.publishing import rate_limit, service
from app.modules.publishing.publishers import FakePublisher
from app.modules.publishing.service import PublishBlocked
from tests.factories import make_product

TARGET = date(2026, 5, 4)
COMPLIANT = "A fine bottle for the weekend.\n\n21+ only. Please drink responsibly."


def settings() -> Settings:
    return Settings(env="local", publish_dry_run_default=False)


@pytest.fixture
async def org_settings(session: AsyncSession, organization: Organization) -> OrgSettings:
    row = OrgSettings(
        organization_id=organization.id,
        posting_windows={"instagram": ["17:30"]},
        scoring_weights={},
        compliance_strings={
            "age_disclaimer": "21+ only.",
            "responsibility_line": "Please drink responsibly.",
            "required_hashtags": ["#DrinkResponsibly"],
        },
        default_hashtags=["#DrinkResponsibly"],
    )
    session.add(row)
    await session.commit()
    return row


@pytest.fixture
async def account(session: AsyncSession, organization: Organization) -> PlatformAccount:
    row = PlatformAccount(
        organization_id=organization.id,
        platform=Platform.INSTAGRAM,
        external_account_id="17841400000000000",
        handle="demo_liquor",
        status=PlatformAccountStatus.CONNECTED,
        # Explicitly live, because the safe default is a dry run.
        dry_run=False,
    )
    session.add(row)
    await session.flush()
    session.add(
        PlatformCredential(
            platform_account_id=row.id,
            token_type=TokenType.SYSTEM_USER,
            access_token_encrypted="a-real-looking-token",
            scopes=["instagram_content_publish"],
        )
    )
    await session.commit()
    await session.refresh(row)
    return row


#: Several tests build more than one draft, and products are unique per (org, sku).
_sku_counter = itertools.count(1)


async def make_approved_draft(
    session: AsyncSession,
    organization: Organization,
    *,
    platforms: list[str] | None = None,
    post_type: PostType = PostType.SINGLE_IMAGE,
    cleared: bool = True,
) -> PostDraft:
    product = await make_product(
        session, organization.id, sku=f"SKU-{post_type.value}-{next(_sku_counter)}"
    )
    asset = await register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/bottle.jpg",
            product_id=product.id,
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.CLEARED if cleared else RightsStatus.UNVERIFIED,
        ),
    )

    draft = PostDraft(
        organization_id=organization.id,
        target_date=TARGET,
        product_id=product.id,
        post_type=post_type,
        caption=COMPLIANT,
        hashtags=["#DrinkResponsibly"],
        target_platforms=platforms or ["instagram"],
        asset_ids=[str(asset.id)],
        needs_manual_asset=False,
        status=DraftStatus.APPROVED,
        compliance_status=ComplianceStatus.PASSED,
    )
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    await compliance_service.run_check(session, draft)
    return draft


# --- Job creation -----------------------------------------------------------


async def test_an_approved_draft_produces_one_job_per_platform(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    """The headline acceptance criterion."""
    draft = await make_approved_draft(
        session, organization, platforms=["instagram", "facebook", "tiktok"]
    )

    jobs = await service.create_jobs_for_draft(session, draft, settings())

    assert {job.platform for job in jobs} == {
        Platform.INSTAGRAM,
        Platform.FACEBOOK,
        Platform.TIKTOK,
    }
    assert draft.status is DraftStatus.SCHEDULED


async def test_an_unapproved_draft_cannot_be_scheduled_for_publishing(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    """No auto-publish without approval. Ever."""
    draft = await make_approved_draft(session, organization)
    draft.status = DraftStatus.PENDING_DEV_REVIEW
    await session.commit()

    with pytest.raises(PublishBlocked) as exc:
        await service.create_jobs_for_draft(session, draft, settings())

    assert exc.value.code == "draft_not_approved"


async def test_a_non_compliant_draft_cannot_be_scheduled_for_publishing(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    draft = await make_approved_draft(session, organization)
    draft.compliance_status = ComplianceStatus.FAILED
    await session.commit()

    with pytest.raises(PublishBlocked):
        await service.create_jobs_for_draft(session, draft, settings())


async def test_creating_jobs_twice_does_not_duplicate_them(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    """A human clicking Publish twice must not produce two posts."""
    draft = await make_approved_draft(session, organization)

    first = await service.create_jobs_for_draft(session, draft, settings())
    second = await service.create_jobs_for_draft(session, draft, settings())

    assert [job.id for job in first] == [job.id for job in second]
    total = (await session.execute(select(func.count()).select_from(PublishJob))).scalar_one()
    assert total == 1


async def test_tiktok_defaults_to_inbox_until_the_account_is_audited(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    """TikTok's second audit gates public posting; inbox is the shipping default."""
    session.add(
        PlatformAccount(
            organization_id=organization.id,
            platform=Platform.TIKTOK,
            external_account_id="tiktok-open-id",
            status=PlatformAccountStatus.CONNECTED,
            can_direct_post=False,
        )
    )
    await session.commit()
    draft = await make_approved_draft(session, organization, platforms=["tiktok"])

    jobs = await service.create_jobs_for_draft(session, draft, settings())

    assert jobs[0].mode is PublishMode.INBOX


async def test_the_posting_window_is_converted_from_store_time_to_utc(
    session: AsyncSession, organization: Organization, org_settings: OrgSettings
) -> None:
    """17:30 in Austin is not 17:30 UTC, and posting at the wrong hour wastes the post."""
    draft = await make_approved_draft(session, organization)

    jobs = await service.create_jobs_for_draft(session, draft, settings())

    # America/Chicago in May is UTC-5, so 17:30 local is 22:30 UTC. (SQLite drops the offset on the
    # round trip, so compare the wall-clock value rather than the tzinfo — Postgres keeps it.)
    scheduled = jobs[0].scheduled_for
    assert (scheduled.hour, scheduled.minute) == (22, 30)


# --- Execution and idempotency ---------------------------------------------


async def test_a_successful_publish_records_the_post_id_and_permalink(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    result = await service.execute_job(
        session, job, settings(), publisher=FakePublisher(post_id="ig-123")
    )

    assert result.status is PublishJobStatus.PUBLISHED
    assert result.external_post_id == "ig-123"
    assert result.permalink is not None
    assert result.published_at is not None
    await session.refresh(draft)
    assert draft.status is DraftStatus.PUBLISHED


async def test_re_running_a_published_job_does_not_publish_again(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """The acceptance criterion that matters most — duplicate delivery must be harmless."""
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    publisher = FakePublisher(post_id="ig-123")

    await service.execute_job(session, job, settings(), publisher=publisher)
    await service.execute_job(session, job, settings(), publisher=publisher)

    # The publisher was called exactly once.
    assert len(publisher.requests) == 1


async def test_a_job_refuses_to_publish_a_draft_that_was_since_rejected(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """Someone may reject a draft between scheduling and sending."""
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    draft.status = DraftStatus.REJECTED
    await session.commit()

    publisher = FakePublisher()
    result = await service.execute_job(session, job, settings(), publisher=publisher)

    assert result.status is PublishJobStatus.FAILED
    assert publisher.requests == []


async def test_a_job_refuses_to_publish_a_draft_edited_into_non_compliance(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """The last line of defence: compliance is re-checked at publish time."""
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    draft.caption = "Let's get wasted.\n\n21+ only. Please drink responsibly."
    await session.commit()

    publisher = FakePublisher()
    result = await service.execute_job(session, job, settings(), publisher=publisher)

    assert result.status is PublishJobStatus.FAILED
    assert publisher.requests == []
    assert "compliance" in result.last_error["message"].lower()


async def test_uncleared_media_stops_the_publish(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization, cleared=False)
    # Force past the earlier gates so the media check is what fails.
    draft.compliance_status = ComplianceStatus.PASSED
    await session.commit()
    job = PublishJob(
        organization_id=organization.id,
        post_draft_id=draft.id,
        platform=Platform.INSTAGRAM,
        platform_account_id=account.id,
        scheduled_for=datetime.now(tz=UTC),
        idempotency_key="manual-1",
    )
    session.add(job)
    await session.commit()

    publisher = FakePublisher()
    result = await service.execute_job(session, job, settings(), publisher=publisher)

    assert result.status is PublishJobStatus.FAILED
    assert publisher.requests == []


async def test_media_urls_are_recorded_for_the_publish(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """When a post renders wrong, the first question is which file the platform fetched."""
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    await service.execute_job(session, job, settings(), publisher=FakePublisher())

    uploads = (await session.execute(select(MediaUpload))).scalars().all()
    assert len(uploads) == 1
    assert uploads[0].cdn_url == "https://cdn.test/bottle.jpg"


async def test_a_dry_run_does_everything_except_publish(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """The controlled go-live path: prove the pipeline before anything is public."""
    account.dry_run = True
    await session.commit()
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    result = await service.execute_job(session, job, settings(), publisher=FakePublisher())

    assert job.dry_run is True
    assert result.status is PublishJobStatus.CONTAINER_CREATED
    assert result.external_post_id is None
    await session.refresh(draft)
    assert draft.status is not DraftStatus.PUBLISHED


async def test_publishing_is_audited(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    await service.execute_job(session, job, settings(), publisher=FakePublisher(post_id="ig-9"))

    entries = (await session.execute(select(AuditLog))).scalars().all()
    published = [entry for entry in entries if entry.action is AuditAction.POST_PUBLISHED]
    assert len(published) == 1
    assert published[0].detail["external_post_id"] == "ig-9"


# --- Failure handling -------------------------------------------------------


async def test_a_transient_failure_re_queues_rather_than_failing_terminally(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    result = await service.execute_job(
        session, job, settings(), publisher=FakePublisher(raises=RuntimeError("network blip"))
    )

    assert result.status is PublishJobStatus.QUEUED
    assert result.attempts == 1
    assert result.last_error["terminal"] is False


async def test_repeated_failures_eventually_become_terminal(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    config = Settings(env="local", publish_dry_run_default=False, publish_max_attempts=2)
    publisher = FakePublisher(raises=RuntimeError("still broken"))

    await service.execute_job(session, job, config, publisher=publisher)
    result = await service.execute_job(session, job, config, publisher=publisher)

    assert result.status is PublishJobStatus.FAILED
    assert result.last_error["terminal"] is True


async def test_a_rate_limit_throttles_rather_than_fails(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """Nothing is wrong with the content, so the job waits instead of being marked broken."""
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]

    result = await service.execute_job(
        session,
        job,
        settings(),
        publisher=FakePublisher(raises=MetaRateLimitError("slow down")),
    )

    assert result.status is PublishJobStatus.THROTTLED


async def test_local_rate_limit_accounting_declines_before_calling_the_platform(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """We count our own posts rather than discovering Meta's ceiling by hitting it."""
    now = datetime.now(tz=UTC)
    for index in range(3):
        session.add(
            PublishJob(
                organization_id=organization.id,
                post_draft_id=(await make_approved_draft(session, organization)).id,
                platform=Platform.INSTAGRAM,
                platform_account_id=account.id,
                scheduled_for=now,
                status=PublishJobStatus.PUBLISHED,
                published_at=now - timedelta(minutes=index + 1),
                external_post_id=f"old-{index}",
                idempotency_key=f"old-{index}",
            )
        )
    await session.commit()

    verdict = await rate_limit.check(session, account.id, daily_limit=100, hourly_limit=3, now=now)

    assert verdict.allowed is False
    assert verdict.retry_after_seconds is not None


async def test_an_auth_failure_eventually_pauses_the_account(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    """A bad token does not fix itself, and a stream of rejected calls gets an app reviewed."""
    for index in range(service.CIRCUIT_BREAKER_THRESHOLD):
        draft = await make_approved_draft(session, organization)
        draft.target_platforms = ["instagram"]
        await session.commit()
        job = PublishJob(
            organization_id=organization.id,
            post_draft_id=draft.id,
            platform=Platform.INSTAGRAM,
            platform_account_id=account.id,
            scheduled_for=datetime.now(tz=UTC),
            idempotency_key=f"auth-fail-{index}",
        )
        session.add(job)
        await session.commit()
        await service.execute_job(
            session,
            job,
            settings(),
            publisher=FakePublisher(raises=MetaAuthError("token invalid")),
        )

    await session.refresh(account)
    assert account.status is PlatformAccountStatus.EXPIRED
    assert account.status_detail is not None


async def test_a_job_on_a_paused_account_is_held_not_failed(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    account.status = PlatformAccountStatus.EXPIRED
    await session.commit()

    result = await service.execute_job(session, job, settings(), publisher=FakePublisher())

    assert result.status is PublishJobStatus.THROTTLED


# --- Retry and cancel -------------------------------------------------------


async def test_a_published_job_cannot_be_retried(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    await service.execute_job(session, job, settings(), publisher=FakePublisher())

    with pytest.raises(ConflictError):
        await service.retry_job(session, job)


async def test_a_failed_job_can_be_retried(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    job.status = PublishJobStatus.FAILED
    await session.commit()

    result = await service.retry_job(session, job)

    assert result.status is PublishJobStatus.QUEUED


async def test_a_published_job_cannot_be_cancelled(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    draft = await make_approved_draft(session, organization)
    job = (await service.create_jobs_for_draft(session, draft, settings()))[0]
    await service.execute_job(session, job, settings(), publisher=FakePublisher())

    with pytest.raises(ConflictError):
        await service.cancel_job(session, job)


# --- Dispatch ---------------------------------------------------------------


async def test_dispatch_only_picks_up_jobs_that_are_due(
    session: AsyncSession,
    organization: Organization,
    org_settings: OrgSettings,
    account: PlatformAccount,
) -> None:
    now = datetime.now(tz=UTC)
    due_draft = await make_approved_draft(session, organization)
    await service.create_jobs_for_draft(
        session, due_draft, settings(), scheduled_for=now - timedelta(minutes=5)
    )
    future_draft = await make_approved_draft(session, organization, platforms=["facebook"])
    await service.create_jobs_for_draft(
        session, future_draft, settings(), scheduled_for=now + timedelta(days=2)
    )

    jobs = await service.due_jobs(session, now=now)

    assert len(jobs) == 1
    assert jobs[0].post_draft_id == due_draft.id


# --- Platform error classification -----------------------------------------


def test_meta_errors_are_classified_so_the_worker_can_react_differently() -> None:
    auth = classify_error({"error": {"code": 190, "message": "bad token"}}, 400)
    throttle = classify_error({"error": {"code": 4, "message": "too many"}}, 400)
    generic = classify_error({"error": {"code": 999, "message": "who knows"}}, 500)

    assert isinstance(auth, MetaAuthError)
    assert isinstance(throttle, MetaRateLimitError)
    assert type(generic).__name__ == "MetaError"


def test_a_429_is_treated_as_a_rate_limit_whatever_the_code() -> None:
    assert isinstance(classify_error({}, 429), MetaRateLimitError)


# --- TikTok privacy levels --------------------------------------------------


def test_tiktok_privacy_falls_back_to_what_the_creator_allows() -> None:
    """Sending a privacy level the account does not offer is an error, so never assume PUBLIC."""
    public = CreatorInfo(nickname="a", privacy_level_options=["PUBLIC_TO_EVERYONE", "SELF_ONLY"])
    restricted = CreatorInfo(nickname="b", privacy_level_options=["SELF_ONLY"])
    followers = CreatorInfo(nickname="c", privacy_level_options=["FOLLOWER_OF_CREATOR"])

    assert public.best_public_level() is PrivacyLevel.PUBLIC
    assert restricted.best_public_level() is PrivacyLevel.SELF_ONLY
    assert followers.best_public_level() is PrivacyLevel.FOLLOWERS
