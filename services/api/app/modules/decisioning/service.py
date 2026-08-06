"""Gathering the day's context and running the scoring engine.

The split matters: everything here is I/O, and everything in `scoring.py` is pure. A human overriding
the product in Phase 3's prompt-a-campaign skips this module entirely and goes straight to generation
(`PHASE-2` gotchas: keep decision and generation separable).
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.calendars.models import Holiday, LocalEvent, Theme
from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.models import DecisionRun, DecisionRunStatus
from app.modules.decisioning.scoring import (
    Candidate,
    EventContext,
    HolidayContext,
    ScoringContext,
    ScoringResult,
    ScoringWeights,
    build_rationale,
    score_products,
    top_matching_theme,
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


def _event_contexts(events: list[LocalEvent]) -> tuple[EventContext, ...]:
    return tuple(
        EventContext(
            title=event.title,
            starts_at=event.starts_at.date(),
            category=event.category,
        )
        for event in events
    )


async def _last_featured(
    session: AsyncSession, organization_id: uuid.UUID, target_date: date
) -> dict[uuid.UUID, date]:
    """When each product was last featured by an auto draft, for the cooldown."""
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

    latest: dict[uuid.UUID, date] = {}
    for product_id, featured_on in rows:
        if product_id is None:
            continue
        current = latest.get(product_id)
        if current is None or featured_on > current:
            latest[product_id] = featured_on
    return latest


async def build_context(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    *,
    focus_category_override: ProductCategory | None = None,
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

    events = list(
        (
            await session.execute(
                select(LocalEvent)
                .where(
                    LocalEvent.organization_id == organization.id,
                    LocalEvent.starts_at >= datetime.combine(target_date, time.min),
                    LocalEvent.starts_at <= datetime.combine(horizon, time.max),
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
        theme_label=theme.label if theme else None,
        holidays=_holiday_contexts(list(deduped.values())),
        events=_event_contexts(events),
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
) -> tuple[ScoringResult, ScoringContext, Theme | None]:
    """Score every active product for a target date."""
    weights = weights or await load_weights(session, organization.id)
    context, theme = await build_context(
        session, organization, target_date, focus_category_override=focus_category_override
    )

    products = list(
        (
            await session.execute(
                select(Product).where(
                    Product.organization_id == organization.id, Product.active.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )

    signals = await product_signals(
        session, organization.id, product_ids=[product.id for product in products]
    )
    for product in products:
        signals.setdefault(product.id, empty_signals(product.id))

    result = score_products(products, signals, context, weights)
    return result, context, theme


async def run_decision(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    *,
    weights: ScoringWeights | None = None,
) -> tuple[DecisionRun, Candidate | None]:
    """Score the catalogue, pick a bottle, and record why — persisted whether or not it succeeded."""
    weights = weights or await load_weights(session, organization.id)
    result, context, _theme = await score_catalog(
        session, organization, target_date, weights=weights
    )

    chosen = top_matching_theme(result, context.focus_category)

    payload: dict[str, Any] = {
        "weights": weights.as_dict(),
        "theme": context.theme_label,
        "focus_category": context.focus_category.value if context.focus_category else None,
        "holidays": [holiday.name for holiday in context.holidays],
        "events": [event.title for event in context.events],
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
        rationale=build_rationale(chosen, context) if chosen else _no_candidate_rationale(result),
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


def _no_candidate_rationale(result: ScoringResult) -> str:
    if not result.excluded:
        return "No active products in the catalogue to choose from."
    reasons = ", ".join(sorted({exclusion.reason for exclusion in result.excluded})[:4])
    return f"No eligible product. Everything was excluded ({reasons})."
