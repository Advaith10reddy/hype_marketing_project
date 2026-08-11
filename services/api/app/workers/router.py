"""Worker endpoints — the targets of Cloud Tasks and Cloud Scheduler.

Every route here is OIDC-protected and idempotent. Phases 2/4/5/6 add the generate, publish,
insight-collection, and optimization workers alongside the wiring check.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.errors import ValidationFailedError
from app.core.worker_auth import VerifiedWorkerCall
from app.modules.analytics import service as analytics_service
from app.modules.analytics.schemas import ClassificationResponse, CollectionResponse
from app.modules.assets.storage import get_storage
from app.modules.calendars import service as calendars_service
from app.modules.calendars.models import EventSafetyStatus, LocalEvent
from app.modules.calendars.schemas import EventRefreshResult
from app.modules.catalog.models import Product, ProductCategory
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
    summary="48-hour local-events refresh",
    description=(
        "Pulls SerpApi Google Events for every active organization at most once per 48 hours, then "
        "hard-filters child-oriented events and deduplicates approved occurrences."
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
        created_on_day = 0
        daily_target = max(settings.daily_draft_count, 0)
        existing_weekly_videos = await _weekly_video_count(session, organization.id, day)
        needs_weekly_video = (
            day.weekday() >= settings.weekly_video_weekday
            and existing_weekly_videos < max(settings.weekly_video_count, 0)
        )
        planned_weekly_videos = 0

        # Reserve the complete event campaign as soon as it enters the window. Planning D0 first and
        # then walking backward guarantees that scarce SKUs go to the closest dates; early slots are
        # the ones skipped when the inventory/cooldown pool is too small.
        upcoming_events = await _marketing_events_for_day(session, organization, day)
        for event in upcoming_events:
            event_date = _event_local_date(event, organization.timezone)
            slot_dates = [
                event_date - timedelta(days=offset)
                for offset in range(4)
                if event_date - timedelta(days=offset) >= day
            ]
            for slot_date in slot_dates:
                automation_key = f"event:{event.id}:{slot_date.isoformat()}"
                slot_existing = await _auto_drafts_for_day(session, organization.id, slot_date)
                slot_keys = {
                    draft.automation_key for draft in slot_existing if draft.automation_key
                }
                if automation_key in slot_keys or len(slot_existing) >= daily_target:
                    continue

                used_products, category_history = await _event_draft_history(
                    session, organization.id, event.id
                )
                category_usage: dict[ProductCategory, int] = {}
                for category in category_history:
                    category_usage[category] = category_usage.get(category, 0) + 1
                try:
                    draft = await generation_service.create_event_auto_draft(
                        session,
                        organization,
                        llm,
                        slot_date,
                        event,
                        automation_key=automation_key,
                        excluded_product_ids=tuple(used_products),
                        category_usage=category_usage,
                        category_history=tuple(category_history),
                        minimum_candidates=1,
                        renderer=renderer,
                        storage=get_storage() if renderer is not None else None,
                        bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
                    )
                    draft_ids.append(str(draft.id))
                    if slot_date == day:
                        created_on_day += 1
                        existing_keys.add(automation_key)
                except ValidationFailedError as exc:
                    logger.info(
                        "event_campaign_slot_skipped",
                        extra={
                            "organization_id": str(organization.id),
                            "event_id": str(event.id),
                            "target_date": slot_date.isoformat(),
                            "reason": exc.message,
                        },
                    )
                    # If the closest remaining slot has no SKU, farther/earlier slots must not steal one.
                    break
                except LLMError as exc:
                    await session.rollback()
                    error = exc.message
                    logger.error(
                        "event_campaign_generation_failed",
                        extra={
                            "organization_id": str(organization.id),
                            "error_message": exc.message,
                        },
                    )
                    break
                except IntegrityError:
                    await session.rollback()
                    logger.info(
                        "event_campaign_slot_already_created",
                        extra={"organization_id": str(organization.id), "key": automation_key},
                    )
            if error is not None:
                break

        for slot in range(1, daily_target + 1):
            if error is not None:
                break
            if len(existing_daily) + created_on_day >= daily_target:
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
                created_on_day += 1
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


def _event_local_date(event: LocalEvent, timezone: str) -> date:
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        zone = ZoneInfo("UTC")
    value = event.starts_at
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(zone).date()


async def _marketing_events_for_day(
    session: AsyncSession, organization: Organization, target_date: date
) -> list[LocalEvent]:
    """Approved events occurring on target day through D+3, sorted closest first."""

    try:
        zone = ZoneInfo(organization.timezone)
    except Exception:
        zone = ZoneInfo("UTC")
    start = datetime.combine(target_date, datetime.min.time(), tzinfo=zone).astimezone(UTC)
    end = datetime.combine(
        target_date + timedelta(days=3), datetime.max.time(), tzinfo=zone
    ).astimezone(UTC)
    return list(
        (
            await session.execute(
                select(LocalEvent)
                .where(
                    LocalEvent.organization_id == organization.id,
                    LocalEvent.starts_at >= start,
                    LocalEvent.starts_at <= end,
                    LocalEvent.active.is_(True),
                    LocalEvent.marketing_eligible.is_(True),
                    LocalEvent.safety_status == EventSafetyStatus.APPROVED,
                )
                .order_by(LocalEvent.starts_at, LocalEvent.id)
            )
        )
        .scalars()
        .all()
    )


async def _event_draft_history(
    session: AsyncSession, organization_id: UUID, event_id: UUID
) -> tuple[set[UUID], list[ProductCategory]]:
    rows = (
        await session.execute(
            select(PostDraft.product_id, Product.category)
            .join(Product, Product.id == PostDraft.product_id)
            .where(
                PostDraft.organization_id == organization_id,
                PostDraft.automation_key.like(f"event:{event_id}:%"),
                PostDraft.product_id.is_not(None),
            )
            # Campaigns are reserved D0, D-1, D-2, D-3. Preserve that priority order so the last
            # two entries are the adjacent slots used by the no-three-categories-in-a-row rule.
            .order_by(PostDraft.target_date.desc(), PostDraft.created_at)
        )
    ).tuples()
    product_ids: set[UUID] = set()
    categories: list[ProductCategory] = []
    for product_id, category in rows:
        if product_id is not None:
            product_ids.add(product_id)
        categories.append(category)
    return product_ids, categories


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
