"""Gathering the day's context and running the scoring engine.

The split matters: everything here is I/O, and everything in `scoring.py` is pure. A human overriding
the product in Phase 3's prompt-a-campaign skips this module entirely and goes straight to generation
(`PHASE-2` gotchas: keep decision and generation separable).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Collection
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.calendars.models import EventSafetyStatus, Holiday, LocalEvent, Theme
from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.enums import CampaignGoal
from app.modules.decisioning.models import DecisionRun, DecisionRunStatus
from app.modules.decisioning.scoring import (
    Candidate,
    CategoryOpportunity,
    EventContext,
    HolidayContext,
    ScoringContext,
    ScoringResult,
    ScoringWeights,
    build_rationale,
    score_products,
    select_commercial_candidate,
)
from app.modules.generation.models import PostDraft
from app.modules.ingestion.metrics import empty_signals, product_signals
from app.modules.optimization.service import load_category_factors
from app.modules.organizations.models import Organization, OrgSettings

logger = logging.getLogger(__name__)

#: How far back to look for "was this featured recently", independent of the configured cooldown.
FEATURE_HISTORY_DAYS = 180

#: How many candidates to keep on the decision run. Enough to explain the choice without bloating it.
STORED_CANDIDATES = 15


async def resolve_theme(
    session: AsyncSession, organization_id: uuid.UUID, target_date: date, timezone: str
) -> Theme | None:
    """The theme for the target date, using the store's own weekday.

    A post for "Tuesday" means Tuesday where the shop is, not in UTC — which is a different day for
    several hours every night (CONVENTIONS.md: convert at the presentation edge).
    """
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        logger.warning("invalid_timezone_falling_back_to_utc", extra={"timezone": timezone})
        zone = ZoneInfo("UTC")

    local_weekday = datetime.combine(target_date, time(12, 0), tzinfo=zone).weekday()
    return (
        await session.execute(
            select(Theme).where(
                Theme.organization_id == organization_id, Theme.day_of_week == local_weekday
            )
        )
    ).scalar_one_or_none()


def _holiday_contexts(holidays: list[Holiday]) -> tuple[HolidayContext, ...]:
    contexts: list[HolidayContext] = []
    for holiday in holidays:
        raw_categories = holiday.relevance.get("categories") or []
        categories: list[ProductCategory] = []
        for value in raw_categories:
            try:
                categories.append(ProductCategory(str(value)))
            except ValueError:
                # Client-editable data: an unrecognised category is ignored, not fatal.
                logger.info(
                    "holiday_relevance_unknown_category",
                    extra={"slug": holiday.slug, "value": str(value)},
                )
        boost = holiday.relevance.get("boost")
        contexts.append(
            HolidayContext(
                slug=holiday.slug,
                name=holiday.name,
                observed_on=holiday.observed_on,
                categories=tuple(categories),
                boost=float(boost) if isinstance(boost, (int, float)) else 1.0,
            )
        )
    return tuple(contexts)


def _event_contexts(events: list[LocalEvent], timezone: str = "UTC") -> tuple[EventContext, ...]:
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        zone = ZoneInfo("UTC")
    contexts: list[EventContext] = []
    for event in events:
        affinities: list[tuple[ProductCategory, float]] = []
        raw_affinities = (event.relevance or {}).get("affinities") or {}
        if isinstance(raw_affinities, dict):
            for category_value, affinity in raw_affinities.items():
                try:
                    category = ProductCategory(str(category_value))
                    score = float(affinity)
                except (TypeError, ValueError):
                    continue
                if score > 0:
                    affinities.append((category, min(score, 1.0)))
        starts_at = event.starts_at
        if starts_at.tzinfo is None:
            starts_at = starts_at.replace(tzinfo=UTC)
        contexts.append(
            EventContext(
                event_id=event.id,
                title=event.title,
                starts_at=starts_at.astimezone(zone).date(),
                category=event.category,
                category_affinities=tuple(affinities),
            )
        )
    return tuple(contexts)


async def _last_featured(
    session: AsyncSession, organization_id: uuid.UUID, target_date: date
) -> dict[uuid.UUID, date]:
    """Nearest past feature or future reservation for each product's cooldown."""
    since = target_date - timedelta(days=FEATURE_HISTORY_DAYS)
    rows = (
        (
            await session.execute(
                select(PostDraft.product_id, PostDraft.target_date).where(
                    PostDraft.organization_id == organization_id,
                    PostDraft.product_id.is_not(None),
                    PostDraft.target_date >= since,
                )
            )
        )
        .tuples()
        .all()
    )

    nearest: dict[uuid.UUID, date] = {}
    for product_id, featured_on in rows:
        if product_id is None:
            continue
        current = nearest.get(product_id)
        distance = abs((target_date - featured_on).days)
        current_distance = abs((target_date - current).days) if current is not None else None
        if (
            current is None
            or current_distance is None
            or distance < current_distance
            or (distance == current_distance and featured_on > current)
        ):
            nearest[product_id] = featured_on
    return nearest


async def build_context(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    *,
    focus_category_override: ProductCategory | None = None,
    event_override: LocalEvent | None = None,
) -> tuple[ScoringContext, Theme | None]:
    """Assemble everything the scoring engine needs for one day."""
    theme = await resolve_theme(session, organization.id, target_date, organization.timezone)

    horizon = target_date + timedelta(days=14)
    holidays = list(
        (
            await session.execute(
                select(Holiday)
                .where(
                    Holiday.observed_on >= target_date,
                    Holiday.observed_on <= horizon,
                )
                .order_by(Holiday.observed_on)
            )
        )
        .scalars()
        .all()
    )
    # Org-specific rows override the shared defaults for the same slug and date.
    deduped: dict[tuple[str, date], Holiday] = {}
    for holiday in holidays:
        if holiday.organization_id not in (None, organization.id):
            continue
        key = (holiday.slug, holiday.observed_on)
        current = deduped.get(key)
        if current is None or (current.organization_id is None and holiday.organization_id):
            deduped[key] = holiday

    if event_override is not None:
        events = [event_override]
    else:
        events = list(
            (
                await session.execute(
                    select(LocalEvent)
                    .where(
                        LocalEvent.organization_id == organization.id,
                        LocalEvent.starts_at >= datetime.combine(target_date, time.min),
                        LocalEvent.starts_at <= datetime.combine(horizon, time.max),
                        LocalEvent.active.is_(True),
                        LocalEvent.marketing_eligible.is_(True),
                        LocalEvent.safety_status == EventSafetyStatus.APPROVED,
                    )
                    .order_by(LocalEvent.starts_at)
                )
            )
            .scalars()
            .all()
        )

    # Phase 6: whatever the system has learned about which categories land. Empty until enough posts
    # have been measured, and bounded when it is not — see `optimization.adjustments`.
    category_factors, category_notes = await load_category_factors(session, organization.id)

    context = ScoringContext(
        target_date=target_date,
        focus_category=focus_category_override or (theme.focus_category if theme else None),
        # A manual category is a hard filter, not a claim that it matches a differently named weekday
        # theme. The real theme still reaches copy generation independently.
        theme_label=theme.label if theme and focus_category_override is None else None,
        holidays=_holiday_contexts(list(deduped.values())),
        events=_event_contexts(events, organization.timezone),
        last_featured=await _last_featured(session, organization.id, target_date),
        category_factors=category_factors,
        category_notes=category_notes,
    )
    return context, theme


async def load_weights(session: AsyncSession, organization_id: uuid.UUID) -> ScoringWeights:
    settings_row = (
        await session.execute(
            select(OrgSettings).where(OrgSettings.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    return ScoringWeights.from_settings(settings_row.scoring_weights if settings_row else None)


async def score_catalog(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    *,
    weights: ScoringWeights | None = None,
    focus_category_override: ProductCategory | None = None,
    eligible_product_ids: Collection[uuid.UUID] | None = None,
    excluded_product_ids: Collection[uuid.UUID] | None = None,
    event_override: LocalEvent | None = None,
    campaign_goal: CampaignGoal = CampaignGoal.AUTO,
) -> tuple[ScoringResult, ScoringContext, Theme | None]:
    """Score every active product for a target date."""
    weights = weights or await load_weights(session, organization.id)
    context, theme = await build_context(
        session,
        organization,
        target_date,
        focus_category_override=focus_category_override,
        event_override=event_override,
    )

    product_conditions = [
        Product.organization_id == organization.id,
        Product.active.is_(True),
    ]
    if eligible_product_ids is not None:
        product_conditions.append(Product.id.in_(eligible_product_ids))
    if excluded_product_ids:
        product_conditions.append(Product.id.not_in(excluded_product_ids))
    if focus_category_override is not None:
        product_conditions.append(Product.category == focus_category_override)
    if event_override is not None:
        allowed_categories: list[ProductCategory] = []
        raw_affinities = (event_override.relevance or {}).get("affinities") or {}
        if isinstance(raw_affinities, dict):
            for value, affinity in raw_affinities.items():
                try:
                    if float(affinity) > 0:
                        allowed_categories.append(ProductCategory(str(value)))
                except (TypeError, ValueError):
                    continue
        # Fail closed: an event without validated affinities can never select an unrelated product.
        if allowed_categories:
            product_conditions.append(Product.category.in_(allowed_categories))
        else:
            product_conditions.append(Product.id.is_(None))

    products = list(
        (await session.execute(select(Product).where(*product_conditions))).scalars().all()
    )

    signals = await product_signals(
        session,
        organization.id,
        product_ids=[product.id for product in products],
        as_of=datetime.combine(target_date, time.max, tzinfo=UTC),
    )
    for product in products:
        signals.setdefault(product.id, empty_signals(product.id))

    result = score_products(products, signals, context, weights, campaign_goal)
    return result, context, theme


async def run_decision(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    *,
    weights: ScoringWeights | None = None,
    eligible_product_ids: Collection[uuid.UUID] | None = None,
    excluded_product_ids: Collection[uuid.UUID] | None = None,
    focus_category_override: ProductCategory | None = None,
    event_override: LocalEvent | None = None,
    event_category_usage: dict[ProductCategory, int] | None = None,
    event_category_history: tuple[ProductCategory, ...] = (),
    minimum_candidates: int = 1,
    campaign_goal: CampaignGoal = CampaignGoal.AUTO,
) -> tuple[DecisionRun, Candidate | None]:
    """Score the catalogue, pick a bottle, and record why — persisted whether or not it succeeded."""
    weights = weights or await load_weights(session, organization.id)
    result, context, _theme = await score_catalog(
        session,
        organization,
        target_date,
        weights=weights,
        focus_category_override=focus_category_override,
        eligible_product_ids=eligible_product_ids,
        excluded_product_ids=excluded_product_ids,
        event_override=event_override,
        campaign_goal=campaign_goal,
    )

    category_opportunities = select_commercial_candidate(result)[1]
    if event_override is not None and len(result.candidates) >= max(minimum_candidates, 1):
        event_context = context.events[0] if context.events else None
        days_away = (
            (event_context.starts_at - target_date).days if event_context is not None else -1
        )
        if days_away == 0:
            # Event day gets the strongest remaining SKU, subject to the no-three-categories-in-a-row
            # diversity rule when an alternative approved category exists.
            candidates = result.candidates
            if (
                len(event_category_history) >= 2
                and event_category_history[-1] is event_category_history[-2]
            ):
                candidate_alternatives = [
                    candidate
                    for candidate in candidates
                    if candidate.category is not event_category_history[-1]
                ]
                if candidate_alternatives:
                    candidates = candidate_alternatives
            chosen = candidates[0] if candidates else None
        else:
            usage = event_category_usage or {}
            choices = list(category_opportunities)
            if (
                len(event_category_history) >= 2
                and event_category_history[-1] is event_category_history[-2]
            ):
                category_alternatives = [
                    item for item in choices if item.category is not event_category_history[-1]
                ]
                if category_alternatives:
                    choices = category_alternatives
            selected_opportunity = min(
                choices,
                key=lambda item: (usage.get(item.category, 0), -item.score, item.category.value),
                default=None,
            )
            chosen = next(
                (
                    candidate
                    for candidate in result.candidates
                    if selected_opportunity is not None
                    and candidate.category is selected_opportunity.category
                ),
                None,
            )
    elif event_override is not None:
        chosen = None
    else:
        chosen, category_opportunities = select_commercial_candidate(
            result, requested_category=focus_category_override
        )
    selected_category = chosen.category if chosen is not None else focus_category_override
    selected_category_opportunity = next(
        (
            opportunity
            for opportunity in category_opportunities
            if opportunity.category is selected_category
        ),
        None,
    )
    effective_weights = weights.for_goal(campaign_goal)

    payload: dict[str, Any] = {
        "weights": effective_weights.as_dict(),
        "campaign_goal": campaign_goal.value,
        "theme": context.theme_label,
        "requested_category": (
            focus_category_override.value if focus_category_override is not None else None
        ),
        "selected_category": selected_category.value if selected_category is not None else None,
        "focus_category": selected_category.value if selected_category is not None else None,
        "category_selection_mode": (
            "event"
            if event_override is not None
            else "manual"
            if focus_category_override is not None
            else "auto"
        ),
        "category_opportunities": [opportunity.as_dict() for opportunity in category_opportunities],
        "decision_confidence": (
            selected_category_opportunity.confidence
            if selected_category_opportunity is not None
            else "low"
        ),
        "decision_confidence_score": (
            round(selected_category_opportunity.confidence_score, 3)
            if selected_category_opportunity is not None
            else 0.0
        ),
        "holidays": [holiday.name for holiday in context.holidays],
        "events": [event.title for event in context.events],
        "event_id": str(event_override.id) if event_override is not None else None,
        "event_minimum_candidate_pool": minimum_candidates if event_override is not None else None,
        "candidates": [candidate.as_dict() for candidate in result.candidates[:STORED_CANDIDATES]],
        "excluded": [exclusion.as_dict() for exclusion in result.excluded[:STORED_CANDIDATES]],
        "considered": len(result.candidates),
        # Stored with the run so a decision stays explainable after the adjustments have moved on.
        "optimization": {
            "category_factors": context.category_factors,
            "reasons": list(context.category_notes.values()),
        },
    }

    run = DecisionRun(
        organization_id=organization.id,
        run_date=target_date,
        candidates=payload,
        selected_product_id=chosen.product_id if chosen else None,
        rationale=(
            _decision_rationale(
                chosen,
                context,
                selected_category_opportunity,
                manually_selected=focus_category_override is not None,
            )
            if chosen
            else (
                f"Event campaign needs {minimum_candidates} distinct eligible SKUs, but only "
                f"{len(result.candidates)} remain after stock and 21-day cooldown rules."
                if event_override is not None and len(result.candidates) < minimum_candidates
                else _no_candidate_rationale(result)
            )
        ),
        status=DecisionRunStatus.SUCCESS if chosen else DecisionRunStatus.NO_CANDIDATES,
    )
    session.add(run)
    await session.flush()

    logger.info(
        "decision_run_complete",
        extra={
            "run_id": str(run.id),
            "target_date": target_date.isoformat(),
            "selected": chosen.sku if chosen else None,
            "considered": len(result.candidates),
        },
    )
    return run, chosen


def _decision_rationale(
    candidate: Candidate,
    context: ScoringContext,
    category: CategoryOpportunity | None,
    *,
    manually_selected: bool,
) -> str:
    product_reason = build_rationale(candidate, context)
    if category is None:
        return product_reason
    mode = "was selected by the user" if manually_selected else "ranked highest commercially"
    drivers = ", ".join(category.reasons)
    return (
        f"{candidate.category.value.title()} {mode} based on {drivers}. "
        f"{product_reason} Recommendation confidence: {category.confidence}."
    )


def _no_candidate_rationale(result: ScoringResult) -> str:
    if not result.excluded:
        return "No active products in the catalogue to choose from."
    reasons = ", ".join(sorted({exclusion.reason for exclusion in result.excluded})[:4])
    return f"No eligible product. Everything was excluded ({reasons})."
