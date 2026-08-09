"""Worker endpoints — the targets of Cloud Tasks and Cloud Scheduler.

Every route here is OIDC-protected and idempotent. Phases 2/4/5/6 add the generate, publish,
insight-collection, and optimization workers alongside the wiring check.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.worker_auth import VerifiedWorkerCall
from app.modules.analytics import service as analytics_service
from app.modules.analytics.schemas import ClassificationResponse, CollectionResponse
from app.modules.assets.storage import get_storage
from app.modules.calendars import service as calendars_service
from app.modules.calendars.schemas import EventRefreshResult
from app.modules.generation import service as generation_service
from app.modules.generation.enums import PostType
from app.modules.generation.models import DraftOrigin, PostDraft
from app.modules.integrations.configuration import effective_ai_settings
from app.modules.integrations.llm import LLMError, get_llm_client
from app.modules.integrations.renderer import NullCreativeRenderer, get_creative_renderer
from app.modules.optimization import service as optimization_service
from app.modules.optimization.schemas import (
    OptimizationResponse,
    OptimizationRunEntry,
    ReplyDraftResponse,
    RollupResponse,
)
from app.modules.organizations.models import Organization, OrganizationStatus
from app.modules.publishing import service as publishing_service
from app.modules.publishing import tokens as token_service
from app.modules.publishing.schemas import (
    DispatchResponse,
    TokenHealthEntry,
    TokenHealthResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/workers", tags=["workers"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class DemoWorkerResponse(BaseModel):
    status: str
    caller: str | None
    idempotency_key: str | None
    received_at: datetime


class EventsRefreshResponse(BaseModel):
    status: str
    organizations: int
    results: list[EventRefreshResult]
    received_at: datetime


class PlanDayOutcome(BaseModel):
    organization_id: str
    drafts_created: int
    draft_ids: list[str]
    error: str | None = None


class PlanDayResponse(BaseModel):
    status: str
    organizations: int
    outcomes: list[PlanDayOutcome]
    received_at: datetime


@router.post("/demo", response_model=DemoWorkerResponse, summary="Scheduler/Tasks wiring check")
async def demo_worker(
    claims: VerifiedWorkerCall,
    idempotency_key: Annotated[str | None, Header(alias="X-Idempotency-Key")] = None,
) -> DemoWorkerResponse:
    caller = claims.get("email")
    logger.info(
        "worker_demo_invoked",
        extra={"caller": caller, "idempotency_key": idempotency_key},
    )
    return DemoWorkerResponse(
        status="ok",
        caller=caller,
        idempotency_key=idempotency_key,
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/refresh-events",
    response_model=EventsRefreshResponse,
    summary="Daily local-events refresh",
    description=(
        "Pulls a rolling window of nearby events for every active organization and upserts them, "
        "deduped on (source, external_id). Safe to run repeatedly."
    ),
)
async def refresh_events_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> EventsRefreshResponse:
    results = await calendars_service.refresh_events_for_all_orgs(session, settings)
    logger.info(
        "worker_refresh_events_complete",
        extra={"caller": claims.get("email"), "organizations": len(results)},
    )
    return EventsRefreshResponse(
        status="ok",
        organizations=len(results),
        results=results,
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/plan-day",
    response_model=PlanDayResponse,
    summary="Daily 'plan the day' generation",
    description=(
        "Scores the catalogue and generates the configured number of auto drafts per organization. "
        "Drafts land unapproved and compliance-unchecked; nothing here can reach a platform."
    ),
)
async def plan_day_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
    target_date: Annotated[date | None, Query(description="Defaults to today + lead days")] = None,
) -> PlanDayResponse:
    from sqlalchemy import select

    day = target_date or (
        datetime.now(tz=UTC).date() + timedelta(days=settings.daily_draft_lead_days)
    )

    organizations = (
        (
            await session.execute(
                select(Organization).where(Organization.status == OrganizationStatus.ACTIVE)
            )
        )
        .scalars()
        .all()
    )

    outcomes: list[PlanDayOutcome] = []
    for organization in organizations:
        draft_ids: list[str] = []
        error: str | None = None
        # One organization failing must not stop the others — this is a shared daily job.
        runtime_settings = await effective_ai_settings(session, organization.id, settings)
        llm = get_llm_client(runtime_settings, session=session, organization_id=organization.id)
        candidate_renderer = get_creative_renderer(
            runtime_settings, session=session, organization_id=organization.id
        )
        renderer = (
            None if isinstance(candidate_renderer, NullCreativeRenderer) else candidate_renderer
        )
        existing_daily = await _auto_drafts_for_day(session, organization.id, day)
        existing_keys = {draft.automation_key for draft in existing_daily if draft.automation_key}
        daily_target = max(settings.daily_draft_count, 0)
        existing_weekly_videos = await _weekly_video_count(session, organization.id, day)
        needs_weekly_video = (
            day.weekday() >= settings.weekly_video_weekday
            and existing_weekly_videos < max(settings.weekly_video_count, 0)
        )
        planned_weekly_videos = 0
        for slot in range(1, daily_target + 1):
            if len(existing_daily) + len(draft_ids) >= daily_target:
                break
            automation_key = f"auto:{day.isoformat()}:slot:{slot}"
            if automation_key in existing_keys:
                continue
            weekly_video_target = max(settings.weekly_video_count, 0)
            weekly_video_met = existing_weekly_videos + planned_weekly_videos >= weekly_video_target
            if needs_weekly_video:
                post_type = PostType.VIDEO
            elif weekly_video_target > 0 and weekly_video_met:
                post_type = PostType.SINGLE_IMAGE
            else:
                post_type = None
            try:
                draft = await generation_service.create_auto_draft(
                    session,
                    organization,
                    llm,
                    day,
                    post_type=post_type,
                    automation_key=automation_key,
                    renderer=renderer,
                    storage=get_storage() if renderer is not None else None,
                    bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
                )
                draft_ids.append(str(draft.id))
                if post_type is PostType.VIDEO:
                    planned_weekly_videos += 1
                    needs_weekly_video = False
            except LLMError as exc:
                error = exc.message
                logger.error(
                    "plan_day_generation_failed",
                    extra={"organization_id": str(organization.id), "error_message": exc.message},
                )
                break
            except IntegrityError:
                await session.rollback()
                logger.info(
                    "plan_day_slot_already_created",
                    extra={"organization_id": str(organization.id), "key": automation_key},
                )
        outcomes.append(
            PlanDayOutcome(
                organization_id=str(organization.id),
                drafts_created=len(draft_ids),
                draft_ids=draft_ids,
                error=error,
            )
        )

    logger.info(
        "worker_plan_day_complete",
        extra={
            "caller": claims.get("email"),
            "organizations": len(outcomes),
            "target_date": day.isoformat(),
        },
    )
    return PlanDayResponse(
        status="ok",
        organizations=len(outcomes),
        outcomes=outcomes,
        received_at=datetime.now(tz=UTC),
    )


async def _auto_drafts_for_day(
    session: AsyncSession, organization_id: UUID, target_date: date
) -> list[PostDraft]:
    from sqlalchemy import select

    return list(
        (
            await session.execute(
                select(PostDraft).where(
                    PostDraft.organization_id == organization_id,
                    PostDraft.origin == DraftOrigin.AUTO,
                    PostDraft.target_date == target_date,
                )
            )
        )
        .scalars()
        .all()
    )


async def _weekly_video_count(
    session: AsyncSession, organization_id: UUID, target_date: date
) -> int:
    from sqlalchemy import select

    week_start = target_date - timedelta(days=target_date.weekday())
    week_end = week_start + timedelta(days=6)
    rows = (
        (
            await session.execute(
                select(PostDraft.id).where(
                    PostDraft.organization_id == organization_id,
                    PostDraft.origin == DraftOrigin.AUTO,
                    PostDraft.target_date >= week_start,
                    PostDraft.target_date <= week_end,
                    PostDraft.post_type.in_([PostType.VIDEO, PostType.REEL]),
                )
            )
        )
        .scalars()
        .all()
    )
    return len(rows)


@router.post(
    "/dispatch-due-jobs",
    response_model=DispatchResponse,
    summary="Publish everything that is due",
    description=(
        "The scheduler tick. Each job is guarded independently: the draft must still be approved and "
        "compliant, the account healthy, and the rate limit clear. Re-running never double-posts."
    ),
)
async def dispatch_due_jobs(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> DispatchResponse:
    result = await publishing_service.dispatch_due(session, settings)
    logger.info(
        "worker_dispatch_complete",
        extra={
            "caller": claims.get("email"),
            "considered": result.considered,
            "published": result.published,
            "throttled": result.throttled,
            "failed": result.failed,
        },
    )
    return DispatchResponse(
        status="ok",
        considered=result.considered,
        published=result.published,
        throttled=result.throttled,
        failed=result.failed,
        received_at=datetime.now(tz=UTC),
    )


async def _active_organizations(session: AsyncSession) -> list[Organization]:
    from sqlalchemy import select

    return list(
        (
            await session.execute(
                select(Organization).where(Organization.status == OrganizationStatus.ACTIVE)
            )
        )
        .scalars()
        .all()
    )


@router.post(
    "/collect-insights",
    response_model=CollectionResponse,
    summary="Measure published posts and follower counts",
    description=(
        "Appends a new measurement rather than overwriting: a post's numbers keep changing, and the "
        "history is what makes the trend visible."
    ),
)
async def collect_insights_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> CollectionResponse:
    considered = snapshots = followers = 0
    errors: list[str] = []

    for organization in await _active_organizations(session):
        summary = await analytics_service.collect_insights(session, organization.id, settings)
        considered += summary.posts_considered
        snapshots += summary.snapshots_written
        followers += summary.followers_written
        errors.extend(summary.errors[:3])

    logger.info(
        "worker_collect_insights_complete",
        extra={"caller": claims.get("email"), "snapshots": snapshots},
    )
    return CollectionResponse(
        status="ok",
        posts_considered=considered,
        snapshots_written=snapshots,
        comments_written=0,
        followers_written=followers,
        errors=errors[:10],
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/collect-comments",
    response_model=CollectionResponse,
    summary="Pull comments from published posts",
)
async def collect_comments_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> CollectionResponse:
    considered = comments = 0
    errors: list[str] = []

    for organization in await _active_organizations(session):
        summary = await analytics_service.collect_comments(session, organization.id, settings)
        considered += summary.posts_considered
        comments += summary.comments_written
        errors.extend(summary.errors[:3])

    logger.info(
        "worker_collect_comments_complete",
        extra={"caller": claims.get("email"), "comments": comments},
    )
    return CollectionResponse(
        status="ok",
        posts_considered=considered,
        snapshots_written=0,
        comments_written=comments,
        followers_written=0,
        errors=errors[:10],
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/analyze-comments",
    response_model=ClassificationResponse,
    summary="Classify unclassified comments",
    description=(
        "Comment text is untrusted input: it is fenced as data and the classifier can only emit two "
        "labels from a fixed set."
    ),
)
async def analyze_comments_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> ClassificationResponse:
    classified = 0

    for organization in await _active_organizations(session):
        runtime_settings = await effective_ai_settings(session, organization.id, settings)
        llm = get_llm_client(runtime_settings, session=session, organization_id=organization.id)
        classified += await analytics_service.classify_comments(session, organization.id, llm)

    logger.info(
        "worker_analyze_comments_complete",
        extra={"caller": claims.get("email"), "classified": classified},
    )
    return ClassificationResponse(
        status="ok", classified=classified, received_at=datetime.now(tz=UTC)
    )


@router.post(
    "/compute-rollups",
    response_model=RollupResponse,
    summary="Aggregate measured posts into performance signals",
    description=(
        "Recomputes the rolling window from `post_insights`. Replaces the window's rows rather than "
        "appending: the insight history is already immutable, and two sources of truth would drift."
    ),
)
async def compute_rollups_worker(
    claims: VerifiedWorkerCall,
    session: Session,
) -> RollupResponse:
    organizations = await _active_organizations(session)
    rows = 0
    for organization in organizations:
        stored = await optimization_service.compute_and_store_rollups(session, organization)
        rows += len(stored)

    logger.info(
        "worker_compute_rollups_complete",
        extra={"caller": claims.get("email"), "rows": rows},
    )
    return RollupResponse(
        status="ok",
        organizations=len(organizations),
        rows_written=rows,
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/apply-optimization",
    response_model=OptimizationResponse,
    summary="Refresh the scoring adjustments and prompt guidance",
    description=(
        "Derives bounded, explainable adjustments from the rollups and refreshes the learned generation "
        "guidance. Adjustments are capped at ±15%, require a minimum sample, and can be switched off by "
        "a human. Nothing here can override compliance, the product cooldown, or human approval."
    ),
)
async def apply_optimization_worker(
    claims: VerifiedWorkerCall,
    session: Session,
) -> OptimizationResponse:
    organizations = await _active_organizations(session)
    outcomes: list[OptimizationRunEntry] = []
    notes: list[str] = []

    for organization in organizations:
        result = await optimization_service.apply_optimization(session, organization)
        outcomes.append(
            OptimizationRunEntry(
                organization_id=organization.id,
                rollups_written=result.rollups_written,
                adjustments_active=result.adjustments_active,
                adjustments_neutralised=result.adjustments_neutralised,
                prompt_version=result.prompt_version,
            )
        )
        for note in result.notes:
            if note not in notes:
                notes.append(note)

    logger.info(
        "worker_apply_optimization_complete",
        extra={"caller": claims.get("email"), "organizations": len(outcomes)},
    )
    return OptimizationResponse(
        status="ok",
        organizations=len(outcomes),
        outcomes=outcomes,
        notes=notes,
        received_at=datetime.now(tz=UTC),
    )


@router.post(
    "/draft-replies",
    response_model=ReplyDraftResponse,
    summary="Draft suggested replies for comments that need one",
    description=(
        "Suggestions only. Every reply still needs a human to approve and send it, and the comment text "
        "is fenced as untrusted data before the model ever sees it."
    ),
)
async def draft_replies_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> ReplyDraftResponse:
    suggested = 0

    for organization in await _active_organizations(session):
        runtime_settings = await effective_ai_settings(session, organization.id, settings)
        llm = get_llm_client(runtime_settings, session=session, organization_id=organization.id)
        suggested += await optimization_service.suggest_replies_for_pending(
            session, organization, llm
        )

    logger.info(
        "worker_draft_replies_complete",
        extra={"caller": claims.get("email"), "suggested": suggested},
    )
    return ReplyDraftResponse(status="ok", suggested=suggested, received_at=datetime.now(tz=UTC))


@router.post(
    "/refresh-tokens",
    response_model=TokenHealthResponse,
    summary="Validate every connected platform account",
    description=(
        "Flips `platform_account.status` when a token has expired or gone bad, so a quiet feed shows "
        "up as an alert rather than a mystery."
    ),
)
async def refresh_tokens_worker(
    claims: VerifiedWorkerCall,
    session: Session,
    settings: SettingsDep,
) -> TokenHealthResponse:
    results = await token_service.refresh_all(session, settings)
    logger.info(
        "worker_token_refresh_complete",
        extra={"caller": claims.get("email"), "accounts": len(results)},
    )
    return TokenHealthResponse(
        status="ok",
        accounts=[
            TokenHealthEntry(
                account_id=health.account.id,
                platform=health.account.platform,
                status=health.status,
                detail=health.detail,
                expires_at=health.expires_at,
            )
            for health in results
        ],
        received_at=datetime.now(tz=UTC),
    )
