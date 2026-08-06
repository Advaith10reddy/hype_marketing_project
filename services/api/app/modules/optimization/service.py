"""The optimization loop: measure, aggregate, nudge, and assist with replies.

The I/O half of Phase 6 — every judgement lives in `rollups.py`, `adjustments.py`, and `feedback.py`,
which are pure and tested directly.

Three invariants hold everywhere in this file:

1. **Optimization never bypasses a gate.** Compliance, the product cooldown, the cleared-media rule, and
   human approval are all upstream of anything here. A learned factor only reorders candidates that had
   already qualified.
2. **Nothing is sent without a person.** A suggested reply is a draft like any other: checked, approved,
   audited, and sent under an explicit action.
3. **Every nudge can be read back.** `scoring_adjustments` rows carry their own justification and can be
   switched off, so "why is it favouring this" always has an answer in the UI.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.modules.analytics.models import Comment
from app.modules.analytics.service import latest_insight_per_post
from app.modules.approvals.models import GenerationFeedback
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditAction
from app.modules.calendars.models import Theme
from app.modules.catalog.models import Product
from app.modules.compliance.checker import ReplyContent, check_reply
from app.modules.compliance.service import load_config
from app.modules.generation.enums import EngagementType, PostType
from app.modules.generation.models import ComplianceStatus, PostDraft
from app.modules.ingestion.metrics import product_signals
from app.modules.integrations.llm import LLMClient, LLMError
from app.modules.integrations.meta import MetaClient
from app.modules.integrations.models import Platform, PlatformAccount, PlatformCredential
from app.modules.optimization import adjustments as adjustment_rules
from app.modules.optimization import feedback as feedback_rules
from app.modules.optimization import rollups as rollup_rules
from app.modules.optimization.models import (
    CommentReply,
    PerformanceRollup,
    PromptRefinement,
    ReplyStatus,
    RollupDimension,
    ScoringAdjustment,
)
from app.modules.optimization.prompts import (
    REPLY_SYSTEM_PROMPT,
    ReplyContext,
    build_reply_user_content,
)
from app.modules.optimization.senders import MetaReplySender, NullReplySender, ReplySender
from app.modules.organizations.models import Organization
from app.modules.publishing.models import PublishJob, PublishJobStatus

logger = logging.getLogger(__name__)

#: How far back the feedback loop looks. Older reviewer habits are not current reviewer habits.
FEEDBACK_WINDOW_DAYS = 180

#: A factor of exactly 1.0 — what an adjustment becomes when its evidence lapses. Kept rather than
#: deleted so a human's decision to disable it is not silently undone by the next recompute.
NEUTRAL = Decimal("1.000")


@dataclass(slots=True)
class OptimizationResult:
    rollups_written: int
    adjustments_active: int
    adjustments_neutralised: int
    prompt_version: str | None
    notes: list[str] = field(default_factory=list)


# --- Rollups ----------------------------------------------------------------


def _local_hour(moment: datetime, timezone: str) -> int:
    """The hour where the shop is. 'Best time to post' in UTC would be meaningless to the client."""
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        zone = ZoneInfo("UTC")
    aware = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment
    return aware.astimezone(zone).hour


async def build_observations(
    session: AsyncSession,
    organization: Organization,
    *,
    days: int = rollup_rules.DEFAULT_WINDOW_DAYS,
) -> list[rollup_rules.Observation]:
    """Reduce measured posts to the dimensions worth aggregating."""
    since = datetime.now(tz=UTC) - timedelta(days=days)
    insights = await latest_insight_per_post(session, organization.id, since)
    if not insights:
        return []

    draft_ids = {insight.post_draft_id for insight in insights}
    drafts = {
        draft.id: draft
        for draft in (await session.execute(select(PostDraft).where(PostDraft.id.in_(draft_ids))))
        .scalars()
        .all()
    }

    themes = {
        theme.id: theme
        for theme in (
            await session.execute(select(Theme).where(Theme.organization_id == organization.id))
        )
        .scalars()
        .all()
    }

    product_ids = {draft.product_id for draft in drafts.values() if draft.product_id}
    products = {
        product.id: product
        for product in (await session.execute(select(Product).where(Product.id.in_(product_ids))))
        .scalars()
        .all()
    }

    # When each post actually went out, which is the only source for a posting-hour signal — the draft's
    # target date has no time on it, and a scheduled time is an intention rather than a fact.
    published: dict[tuple[uuid.UUID, Platform], datetime] = {}
    for job in (
        (
            await session.execute(
                select(PublishJob).where(
                    PublishJob.organization_id == organization.id,
                    PublishJob.status == PublishJobStatus.PUBLISHED,
                    PublishJob.post_draft_id.in_(draft_ids),
                    PublishJob.published_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    ):
        if job.published_at is not None:
            published[(job.post_draft_id, job.platform)] = job.published_at

    observations: list[rollup_rules.Observation] = []
    for insight in insights:
        draft = drafts.get(insight.post_draft_id)
        if draft is None:
            continue
        theme = themes.get(draft.theme_id) if draft.theme_id else None
        product = products.get(draft.product_id) if draft.product_id else None
        published_at = published.get((insight.post_draft_id, insight.platform))

        observations.append(
            rollup_rules.Observation(
                engagement_rate=insight.engagement_rate,
                reach=insight.reach,
                theme=theme.label if theme else None,
                post_type=draft.post_type.value,
                engagement_type=draft.engagement_type.value,
                product_category=product.category.value if product else None,
                posting_hour=(
                    _local_hour(published_at, organization.timezone)
                    if published_at is not None
                    else None
                ),
            )
        )
    return observations


async def compute_and_store_rollups(
    session: AsyncSession,
    organization: Organization,
    *,
    days: int = rollup_rules.DEFAULT_WINDOW_DAYS,
    today: date | None = None,
) -> list[PerformanceRollup]:
    """Recompute the rolling window and replace its rows.

    Replace rather than append: a rollup is a derived view of `post_insights`, and `post_insights` is
    already the immutable history. Two sources of truth for the same window would drift.
    """
    today = today or datetime.now(tz=UTC).date()
    window_start, window_end = rollup_rules.window_bounds(today, days=days)

    observations = await build_observations(session, organization, days=days)
    rows = rollup_rules.compute_rollups(observations)

    existing = (
        (
            await session.execute(
                select(PerformanceRollup).where(
                    PerformanceRollup.organization_id == organization.id,
                    PerformanceRollup.window_start == window_start,
                    PerformanceRollup.window_end == window_end,
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {(row.dimension, row.dimension_value): row for row in existing}

    stored: list[PerformanceRollup] = []
    for row in rows:
        current = by_key.pop((row.dimension, row.value), None)
        if current is None:
            current = PerformanceRollup(
                organization_id=organization.id,
                dimension=row.dimension,
                dimension_value=row.value,
                window_start=window_start,
                window_end=window_end,
            )
            session.add(current)
        current.avg_engagement_rate = row.avg_engagement_rate
        current.avg_reach = row.avg_reach
        current.sample_size = row.sample_size
        stored.append(current)

    # Anything left over described a dimension value that has dropped out of the window entirely.
    for orphan in by_key.values():
        await session.delete(orphan)

    await session.commit()
    logger.info(
        "rollups_computed",
        extra={
            "organization_id": str(organization.id),
            "rows": len(stored),
            "observations": len(observations),
        },
    )
    return stored


async def load_rollups(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    dimension: RollupDimension | None = None,
) -> list[PerformanceRollup]:
    """The most recently computed window, optionally filtered to one dimension."""
    latest_end = (
        await session.execute(
            select(func.max(PerformanceRollup.window_end)).where(
                PerformanceRollup.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if latest_end is None:
        return []

    conditions = [
        PerformanceRollup.organization_id == organization_id,
        PerformanceRollup.window_end == latest_end,
    ]
    if dimension is not None:
        conditions.append(PerformanceRollup.dimension == dimension)

    return list(
        (
            await session.execute(
                select(PerformanceRollup)
                .where(*conditions)
                .order_by(
                    PerformanceRollup.dimension,
                    PerformanceRollup.avg_engagement_rate.desc().nullslast(),
                )
            )
        )
        .scalars()
        .all()
    )


def to_rollup_rows(models: list[PerformanceRollup]) -> list[rollup_rules.RollupRow]:
    """Persisted rows back into the pure type, so the pure functions never touch the ORM."""
    return [
        rollup_rules.RollupRow(
            dimension=model.dimension,
            value=model.dimension_value,
            sample_size=model.sample_size,
            avg_engagement_rate=model.avg_engagement_rate,
            avg_reach=model.avg_reach,
        )
        for model in models
    ]


# --- Adjustments ------------------------------------------------------------


async def apply_optimization(
    session: AsyncSession,
    organization: Organization,
    *,
    today: date | None = None,
    days: int = rollup_rules.DEFAULT_WINDOW_DAYS,
) -> OptimizationResult:
    """Recompute rollups, refresh the adjustments, and refresh the prompt guidance."""
    today = today or datetime.now(tz=UTC).date()
    stored = await compute_and_store_rollups(session, organization, days=days, today=today)
    rows = to_rollup_rows(stored)
    derived = adjustment_rules.derive_adjustments(rows)

    existing = {
        (row.dimension, row.dimension_value): row
        for row in (
            await session.execute(
                select(ScoringAdjustment).where(
                    ScoringAdjustment.organization_id == organization.id
                )
            )
        )
        .scalars()
        .all()
    }

    window_start, window_end = rollup_rules.window_bounds(today, days=days)
    seen: set[tuple[RollupDimension, str]] = set()

    for adjustment in derived:
        key = (adjustment.dimension, adjustment.value)
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = ScoringAdjustment(
                organization_id=organization.id,
                dimension=adjustment.dimension,
                dimension_value=adjustment.value,
                enabled=True,
            )
            session.add(row)
        row.factor = adjustment.factor
        row.reason = adjustment.reason
        row.sample_size = adjustment.sample_size
        row.window_start = window_start
        row.window_end = window_end

    neutralised = 0
    for key, row in existing.items():
        if key in seen or row.factor == NEUTRAL:
            continue
        # Its evidence has gone — the dimension value dropped out of the window or fell below the
        # sample floor. Neutralise rather than delete, so a human's decision to disable it survives.
        row.factor = NEUTRAL
        row.reason = (
            "No longer enough measured posts in the current window to justify an adjustment, so this "
            "is back to neutral."
        )
        row.sample_size = 0
        row.window_start = window_start
        row.window_end = window_end
        neutralised += 1

    refinement = await refresh_prompt_refinement(session, organization.id, today=today)

    audit_service.record(
        session,
        organization_id=organization.id,
        action=AuditAction.OPTIMIZATION_APPLIED,
        entity_type="optimization",
        detail={
            "rollup_rows": len(stored),
            "adjustments": [adjustment.as_dict() for adjustment in derived],
            "neutralised": neutralised,
            "prompt_version": refinement.version if refinement else None,
            "window": [window_start.isoformat(), window_end.isoformat()],
        },
    )
    await session.commit()

    notes = [adjustment_rules.sample_floor_note()]
    if not derived:
        notes.append(
            "Nothing has enough measured posts behind it yet, so no adjustments are active. The "
            "scoring engine is running on its configured weights alone."
        )

    logger.info(
        "optimization_applied",
        extra={
            "organization_id": str(organization.id),
            "adjustments": len(derived),
            "neutralised": neutralised,
        },
    )
    return OptimizationResult(
        rollups_written=len(stored),
        adjustments_active=len(derived),
        adjustments_neutralised=neutralised,
        prompt_version=refinement.version if refinement else None,
        notes=notes,
    )


async def list_adjustments(
    session: AsyncSession, organization_id: uuid.UUID
) -> list[ScoringAdjustment]:
    return list(
        (
            await session.execute(
                select(ScoringAdjustment)
                .where(ScoringAdjustment.organization_id == organization_id)
                .order_by(ScoringAdjustment.dimension, ScoringAdjustment.factor.desc())
            )
        )
        .scalars()
        .all()
    )


async def set_adjustment_enabled(
    session: AsyncSession,
    organization_id: uuid.UUID,
    adjustment_id: uuid.UUID,
    *,
    enabled: bool,
    actor_user_id: uuid.UUID | None,
) -> ScoringAdjustment:
    """A human overriding the machine. Recorded as an override, not a silent config change."""
    row = (
        await session.execute(
            select(ScoringAdjustment).where(
                ScoringAdjustment.id == adjustment_id,
                ScoringAdjustment.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Scoring adjustment not found")

    row.enabled = enabled
    row.overridden_at = datetime.now(tz=UTC)
    row.overridden_by_user_id = actor_user_id

    audit_service.record(
        session,
        organization_id=organization_id,
        action=AuditAction.ADJUSTMENT_OVERRIDDEN,
        actor_user_id=actor_user_id,
        entity_type="scoring_adjustment",
        entity_id=row.id,
        detail={
            "dimension": row.dimension.value,
            "value": row.dimension_value,
            "enabled": enabled,
            "factor": str(row.factor),
        },
    )
    await session.commit()
    await session.refresh(row)
    return row


async def active_adjustments(
    session: AsyncSession, organization_id: uuid.UUID
) -> list[ScoringAdjustment]:
    return [
        row
        for row in await list_adjustments(session, organization_id)
        if row.enabled and row.factor != NEUTRAL
    ]


async def load_category_factors(
    session: AsyncSession, organization_id: uuid.UUID
) -> tuple[dict[str, float], dict[str, str]]:
    """Product-category factors and their justifications, for the scoring engine."""
    factors: dict[str, float] = {}
    notes: dict[str, str] = {}
    for row in await active_adjustments(session, organization_id):
        if row.dimension is RollupDimension.PRODUCT_CATEGORY:
            factors[row.dimension_value] = float(row.factor)
            notes[row.dimension_value] = row.reason
    return factors, notes


async def preferred_shape(
    session: AsyncSession, organization_id: uuid.UUID
) -> tuple[PostType | None, EngagementType | None]:
    """The best-performing post type and engagement mechanic, where one is clearly ahead.

    A choice, not a weight: you post one format at a time, so a multiplier would mean nothing here.
    """
    rows = await active_adjustments(session, organization_id)
    best_type: PostType | None = None
    best_engagement: EngagementType | None = None

    for row in sorted(rows, key=lambda item: item.factor, reverse=True):
        if row.factor <= 1:
            continue
        if best_type is None and row.dimension is RollupDimension.POST_TYPE:
            try:
                best_type = PostType(row.dimension_value)
            except ValueError:
                logger.info("unknown_post_type_in_adjustment", extra={"value": row.dimension_value})
        if best_engagement is None and row.dimension is RollupDimension.ENGAGEMENT_TYPE:
            try:
                best_engagement = EngagementType(row.dimension_value)
            except ValueError:
                logger.info(
                    "unknown_engagement_in_adjustment", extra={"value": row.dimension_value}
                )

    return best_type, best_engagement


async def suggested_posting_hour(session: AsyncSession, organization_id: uuid.UUID) -> int | None:
    """The best local hour to post, or None when nothing has enough data.

    A suggestion only. It is surfaced next to the schedule picker; a person still chooses the time.
    """
    rows = to_rollup_rows(
        await load_rollups(session, organization_id, dimension=RollupDimension.POSTING_HOUR)
    )
    return rollup_rules.best_posting_hour(rows)


# --- Prompt refinement ------------------------------------------------------


async def load_feedback_events(
    session: AsyncSession, organization_id: uuid.UUID, *, days: int = FEEDBACK_WINDOW_DAYS
) -> list[feedback_rules.FeedbackEvent]:
    since = datetime.now(tz=UTC) - timedelta(days=days)
    rows = (
        (
            await session.execute(
                select(GenerationFeedback).where(
                    GenerationFeedback.organization_id == organization_id,
                    GenerationFeedback.created_at >= since,
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        feedback_rules.FeedbackEvent(
            signal=row.signal,
            occurred_on=_as_date(row.created_at),
            draft_id=str(row.post_draft_id) if row.post_draft_id else None,
            before=row.before,
            after=row.after,
        )
        for row in rows
    ]


async def active_refinement(
    session: AsyncSession, organization_id: uuid.UUID
) -> PromptRefinement | None:
    return (
        await session.execute(
            select(PromptRefinement)
            .where(
                PromptRefinement.organization_id == organization_id,
                PromptRefinement.active.is_(True),
            )
            .order_by(PromptRefinement.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def refresh_prompt_refinement(
    session: AsyncSession, organization_id: uuid.UUID, *, today: date
) -> PromptRefinement | None:
    """Derive guidance from reviewer feedback and version it if it changed.

    A new version only when the guidance actually differs — otherwise the version number would tick up
    daily and stop meaning anything, and the approval-rate comparison it exists to support would be
    impossible.
    """
    events = await load_feedback_events(session, organization_id)
    summary = feedback_rules.summarise(events)
    guidance = feedback_rules.derive_guidance(summary)

    current = await active_refinement(session, organization_id)
    payload = [line.as_dict() for line in guidance]

    if current is not None and _same_guidance(current.guidance, payload):
        return current

    if not payload and current is None:
        # Nothing learned yet and nothing to supersede.
        return None

    if current is not None:
        current.active = False

    refinement = PromptRefinement(
        organization_id=organization_id,
        version=feedback_rules.next_version(current.version if current else None, today),
        guidance=payload,
        source_feedback_count=summary.total_events,
        active=True,
    )
    session.add(refinement)
    await session.flush()
    logger.info(
        "prompt_refinement_created",
        extra={
            "organization_id": str(organization_id),
            "prompt_refinement_version": refinement.version,
            "lines": len(payload),
        },
    )
    return refinement


def _same_guidance(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> bool:
    """Compare on the guidance text alone. The counts move every day; the instruction is what matters."""
    return [str(item.get("line")) for item in left] == [str(item.get("line")) for item in right]


async def guidance_lines(
    session: AsyncSession, organization_id: uuid.UUID
) -> tuple[list[str], str | None]:
    """The active guidance and its version, for the generation prompt."""
    refinement = await active_refinement(session, organization_id)
    if refinement is None:
        return [], None
    return [str(item.get("line")) for item in refinement.guidance if item.get("line")], (
        refinement.version
    )


async def learning_overview(session: AsyncSession, organization_id: uuid.UUID) -> dict[str, Any]:
    """The internal 'insights & learning' view: what changed, what it is based on, is it working."""
    events = await load_feedback_events(session, organization_id)
    summary = feedback_rules.summarise(events)
    refinement = await active_refinement(session, organization_id)
    rows = await list_adjustments(session, organization_id)

    return {
        "feedback": summary.as_dict(),
        "approval_trend": feedback_rules.weekly_trend(events),
        "prompt_version": refinement.version if refinement else None,
        "prompt_guidance": list(refinement.guidance) if refinement else [],
        "adjustments": [
            {
                "id": str(row.id),
                "dimension": row.dimension.value,
                "value": row.dimension_value,
                "label": rollup_rules.label_for(row.dimension, row.dimension_value),
                "factor": str(row.factor),
                "percent": f"{(row.factor - 1) * 100:+.1f}%",
                "reason": row.reason,
                "sample_size": row.sample_size,
                "enabled": row.enabled,
                "overridden": row.overridden_at is not None,
            }
            for row in rows
        ],
        "bounds_note": adjustment_rules.sample_floor_note(),
    }


async def whats_working(session: AsyncSession, organization_id: uuid.UUID) -> dict[str, Any]:
    """The plain-language summary both dashboards show.

    Silence is a valid answer: with nothing reliable to report it says so rather than dressing up two
    posts as a trend.
    """
    models = await load_rollups(session, organization_id)
    rows = to_rollup_rows(models)

    headlines = [
        line
        for line in (
            rollup_rules.headline(rows, RollupDimension.THEME),
            rollup_rules.headline(rows, RollupDimension.POST_TYPE),
            rollup_rules.headline(rows, RollupDimension.ENGAGEMENT_TYPE),
            rollup_rules.headline(rows, RollupDimension.PRODUCT_CATEGORY),
        )
        if line
    ]

    hour = rollup_rules.best_posting_hour(rows)
    if hour is not None:
        headlines.append(
            f"Posts published around {rollup_rules.format_hour(hour)} local time have done best so far."
        )

    return {
        "headlines": headlines,
        "best_posting_hour": hour,
        "best_posting_hour_label": rollup_rules.format_hour(hour) if hour is not None else None,
        "rollups": [row.as_dict() for row in rows],
        "sample_floor": rollup_rules.MIN_SAMPLE,
        "note": (
            "Based on the most recent 90 days of measured posts. Anything with fewer than "
            f"{rollup_rules.MIN_SAMPLE} posts behind it is shown but not treated as a trend."
        ),
    }


# --- Comment replies --------------------------------------------------------


async def _load_comment(
    session: AsyncSession, organization_id: uuid.UUID, comment_id: uuid.UUID
) -> Comment:
    comment = (
        await session.execute(
            select(Comment).where(
                Comment.id == comment_id, Comment.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if comment is None:
        raise NotFoundError("Comment not found")
    return comment


async def _reply_context(
    session: AsyncSession, organization: Organization, comment: Comment
) -> tuple[ReplyContext, EngagementType]:
    """Assemble only the facts a reply is allowed to state."""
    draft: PostDraft | None = None
    if comment.post_draft_id is not None:
        draft = (
            await session.execute(select(PostDraft).where(PostDraft.id == comment.post_draft_id))
        ).scalar_one_or_none()

    product: Product | None = None
    if draft is not None and draft.product_id is not None:
        product = (
            await session.execute(select(Product).where(Product.id == draft.product_id))
        ).scalar_one_or_none()

    engagement = draft.engagement_type if draft else EngagementType.NONE
    # Revealing the price under a guess-the-price post ruins the post, so the model is never told it.
    may_share_price = engagement is not EngagementType.GUESS_PRICE

    stock: int | None = None
    if product is not None:
        signals = await product_signals(session, organization.id, product_ids=[product.id])
        found = signals.get(product.id)
        stock = found.stock_on_hand if found else None

    context = ReplyContext(
        comment_text=comment.text,
        store_name=organization.name,
        sentiment=comment.sentiment.value if comment.sentiment else None,
        intent=comment.intent.value if comment.intent else None,
        product_name=product.name if product else None,
        product_category=product.category.value if product else None,
        price=product.price if (product and may_share_price) else None,
        stock_on_hand=stock,
        post_caption=draft.caption if draft else None,
        may_share_price=may_share_price,
    )
    return context, engagement


async def suggest_reply(
    session: AsyncSession,
    organization: Organization,
    comment_id: uuid.UUID,
    llm: LLMClient,
    *,
    actor_user_id: uuid.UUID | None = None,
    regenerate: bool = False,
) -> CommentReply:
    """Draft a reply for a human to review.

    Compliance runs immediately so the reviewer sees the verdict with the suggestion — and again at send
    time, because that is the gate.
    """
    comment = await _load_comment(session, organization.id, comment_id)
    if comment.replied:
        raise ConflictError("This comment has already been replied to")

    pending = (
        await session.execute(
            select(CommentReply)
            .where(
                CommentReply.comment_id == comment.id,
                CommentReply.status == ReplyStatus.SUGGESTED,
            )
            .order_by(CommentReply.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if pending is not None and not regenerate:
        # Idempotent: asking twice costs nothing and returns the same suggestion.
        return pending

    context, engagement = await _reply_context(session, organization, comment)

    result = await llm.suggest_reply(REPLY_SYSTEM_PROMPT, build_reply_user_content(context))

    config = await load_config(session, organization.id)
    report = check_reply(
        ReplyContent(
            text=result.suggestion.reply,
            target_platforms=[comment.platform.value],
            engagement_type=engagement,
        ),
        config,
    )

    reply = pending or CommentReply(
        organization_id=organization.id,
        comment_id=comment.id,
        suggested_text=result.suggestion.reply,
    )
    reply.suggested_text = result.suggestion.reply
    reply.final_text = None
    reply.status = ReplyStatus.SUGGESTED
    reply.escalate = result.suggestion.escalate
    reply.model_note = result.suggestion.note or None
    reply.compliance_status = ComplianceStatus.PASSED if report.passed else ComplianceStatus.FAILED
    reply.compliance_report = report.as_dict()
    if pending is None:
        session.add(reply)

    audit_service.record(
        session,
        organization_id=organization.id,
        action=AuditAction.REPLY_SUGGESTED,
        actor_user_id=actor_user_id,
        entity_type="comment",
        entity_id=comment.id,
        detail={
            "escalate": reply.escalate,
            "compliance_status": reply.compliance_status.value,
            "model": result.usage.model,
        },
    )
    await session.commit()
    await session.refresh(reply)

    logger.info(
        "reply_suggested",
        extra={
            "comment_id": str(comment.id),
            "escalate": reply.escalate,
            "compliance_status": reply.compliance_status.value,
        },
    )
    return reply


async def _sender_for(
    session: AsyncSession, organization_id: uuid.UUID, platform: Platform, settings: Settings
) -> tuple[ReplySender, PlatformAccount | None]:
    account = (
        await session.execute(
            select(PlatformAccount).where(
                PlatformAccount.organization_id == organization_id,
                PlatformAccount.platform == platform,
            )
        )
    ).scalar_one_or_none()
    if account is None:
        return NullReplySender(platform), None

    if platform not in {Platform.INSTAGRAM, Platform.FACEBOOK}:
        return NullReplySender(platform), account

    credential = (
        await session.execute(
            select(PlatformCredential)
            .where(PlatformCredential.platform_account_id == account.id)
            .order_by(PlatformCredential.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if credential is None:
        return NullReplySender(platform), account

    return (
        MetaReplySender(
            MetaClient(credential.access_token_encrypted, api_version=settings.meta_api_version)
        ),
        account,
    )


async def approve_and_send_reply(
    session: AsyncSession,
    organization: Organization,
    reply_id: uuid.UUID,
    settings: Settings,
    *,
    actor_user_id: uuid.UUID | None,
    text: str | None = None,
    sender: ReplySender | None = None,
) -> CommentReply:
    """The human action: approve (optionally after editing) and send.

    The compliance check re-runs here on the exact text being sent, for the same reason the publish
    worker re-checks a draft: the copy may have changed since it was suggested, and this is the last
    point at which anything can stop it.
    """
    reply = (
        await session.execute(
            select(CommentReply).where(
                CommentReply.id == reply_id,
                CommentReply.organization_id == organization.id,
            )
        )
    ).scalar_one_or_none()
    if reply is None:
        raise NotFoundError("Suggested reply not found")
    if reply.status is ReplyStatus.SENT:
        # Idempotent: a double-click must not post the same reply twice.
        return reply
    if reply.status is ReplyStatus.REJECTED:
        raise ConflictError("This suggestion was rejected; generate a new one")

    comment = await _load_comment(session, organization.id, reply.comment_id)
    if text is not None and text.strip() and text.strip() != reply.suggested_text.strip():
        reply.final_text = text.strip()

    _, engagement = await _reply_context(session, organization, comment)
    config = await load_config(session, organization.id)
    report = check_reply(
        ReplyContent(
            text=reply.text,
            target_platforms=[comment.platform.value],
            engagement_type=engagement,
        ),
        config,
    )
    reply.compliance_status = ComplianceStatus.PASSED if report.passed else ComplianceStatus.FAILED
    reply.compliance_report = report.as_dict()

    if not report.passed:
        # Persist the verdict before refusing, so the reviewer can see exactly what blocked it.
        await session.commit()
        raise ValidationFailedError(
            "This reply fails the compliance check and cannot be sent",
            code="reply_compliance_failed",
            detail=report.as_dict(),
        )

    reply.status = ReplyStatus.APPROVED
    reply.actor_user_id = actor_user_id
    reply.approved_at = datetime.now(tz=UTC)

    audit_service.record(
        session,
        organization_id=organization.id,
        action=AuditAction.REPLY_APPROVED,
        actor_user_id=actor_user_id,
        entity_type="comment_reply",
        entity_id=reply.id,
        detail={"edited": reply.was_edited, "comment_id": str(comment.id)},
    )

    # The account is resolved even when the caller supplied a transport, so an injected sender can
    # never be a way around the dry-run switch.
    resolved, account = await _sender_for(session, organization.id, comment.platform, settings)
    active = sender or resolved

    if account is not None and account.dry_run:
        # Same default as publishing: everything runs, the final call is skipped. Going live is a
        # deliberate per-account switch, not something a reply quietly bypasses.
        reply.error = "Dry run: the account is not live, so nothing was sent."
        await session.commit()
        await session.refresh(reply)
        logger.info("reply_dry_run", extra={"reply_id": str(reply.id)})
        return reply

    try:
        external_id = await active.send_reply(comment.external_comment_id, reply.text)
    except NotImplementedError as exc:
        # Approved, but this platform has no reply API. The text is saved for a person to post by hand.
        reply.error = str(exc)
        await session.commit()
        await session.refresh(reply)
        return reply
    except Exception as exc:
        reply.status = ReplyStatus.FAILED
        reply.error = str(exc)[:500]
        await session.commit()
        await session.refresh(reply)
        logger.warning("reply_send_failed", extra={"reply_id": str(reply.id)})
        return reply

    reply.status = ReplyStatus.SENT
    reply.external_reply_id = external_id
    reply.sent_at = datetime.now(tz=UTC)
    reply.error = None
    comment.replied = True

    audit_service.record(
        session,
        organization_id=organization.id,
        action=AuditAction.REPLY_SENT,
        actor_user_id=actor_user_id,
        entity_type="comment_reply",
        entity_id=reply.id,
        detail={
            "comment_id": str(comment.id),
            "platform": comment.platform.value,
            "external_reply_id": external_id,
            "text": reply.text,
        },
    )
    await session.commit()
    await session.refresh(reply)

    logger.info(
        "reply_sent",
        extra={"reply_id": str(reply.id), "platform": comment.platform.value},
    )
    return reply


async def reject_reply(
    session: AsyncSession,
    organization_id: uuid.UUID,
    reply_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None,
    notes: str | None = None,
) -> CommentReply:
    reply = (
        await session.execute(
            select(CommentReply).where(
                CommentReply.id == reply_id,
                CommentReply.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if reply is None:
        raise NotFoundError("Suggested reply not found")
    if reply.status is ReplyStatus.SENT:
        raise ConflictError("This reply has already been sent")

    reply.status = ReplyStatus.REJECTED
    reply.actor_user_id = actor_user_id
    reply.model_note = notes or reply.model_note

    audit_service.record(
        session,
        organization_id=organization_id,
        action=AuditAction.REPLY_REJECTED,
        actor_user_id=actor_user_id,
        entity_type="comment_reply",
        entity_id=reply.id,
        detail={"notes": notes},
    )
    await session.commit()
    await session.refresh(reply)
    return reply


async def list_replies(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    status: ReplyStatus | None = None,
    comment_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[CommentReply], int]:
    conditions = [CommentReply.organization_id == organization_id]
    if status is not None:
        conditions.append(CommentReply.status == status)
    if comment_id is not None:
        conditions.append(CommentReply.comment_id == comment_id)

    total = int(
        (
            await session.execute(select(func.count()).select_from(CommentReply).where(*conditions))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(CommentReply)
                .where(*conditions)
                .order_by(CommentReply.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def suggest_replies_for_pending(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    *,
    limit: int = 20,
) -> int:
    """Draft suggestions for every comment flagged as needing a reply.

    One failure does not stop the batch: a comment the model cannot handle is better left without a
    suggestion than allowed to abort the others.
    """
    comments = (
        (
            await session.execute(
                select(Comment)
                .where(
                    Comment.organization_id == organization.id,
                    Comment.needs_reply.is_(True),
                    Comment.replied.is_(False),
                )
                .order_by(Comment.posted_at.desc().nullslast())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    drafted = 0
    for comment in comments:
        try:
            await suggest_reply(session, organization, comment.id, llm)
            drafted += 1
        except (LLMError, ConflictError) as exc:
            logger.info(
                "reply_suggestion_skipped",
                extra={"comment_id": str(comment.id), "error_message": str(exc)},
            )
    return drafted


def _as_date(value: datetime) -> date:
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).astimezone(UTC).date()


def reply_dry_run_note() -> str:
    return (
        "Replies follow the same rule as posts: the account starts in dry run, so the whole flow runs "
        "and the final send is skipped until someone switches that account live."
    )
