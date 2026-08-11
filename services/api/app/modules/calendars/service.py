"""Themes, holidays, and local events."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ExternalServiceError, NotFoundError
from app.modules.calendars.event_relevance import (
    EventAssessment,
    assess_event,
    event_fingerprint,
    event_matches_location,
)
from app.modules.calendars.holiday_data import holidays_for_year
from app.modules.calendars.models import (
    EventSafetyStatus,
    EventSource,
    Holiday,
    LocalEvent,
    Theme,
)
from app.modules.calendars.schemas import (
    EventRefreshResult,
    HolidaySeedResult,
    ThemeUpdate,
)
from app.modules.calendars.theme_data import DEFAULT_THEMES
from app.modules.integrations.audit import record_call
from app.modules.integrations.events import (
    EventQuery,
    NormalizedEvent,
    NullEventsAdapter,
    get_events_adapter,
)
from app.modules.integrations.models import ExternalService, PlatformApiCall
from app.modules.organizations.models import Organization

logger = logging.getLogger(__name__)


# --- Themes -----------------------------------------------------------------


async def list_themes(session: AsyncSession, organization_id: uuid.UUID) -> list[Theme]:
    rows = (
        await session.execute(
            select(Theme)
            .where(Theme.organization_id == organization_id)
            .order_by(Theme.day_of_week)
        )
    ).scalars()
    return list(rows)


async def update_theme(
    session: AsyncSession, organization_id: uuid.UUID, theme_id: uuid.UUID, payload: ThemeUpdate
) -> Theme:
    theme = (
        await session.execute(
            select(Theme).where(Theme.id == theme_id, Theme.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if theme is None:
        raise NotFoundError("Theme not found")

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(theme, key, value)
    await session.commit()
    await session.refresh(theme)
    return theme


async def seed_themes(session: AsyncSession, organization_id: uuid.UUID) -> int:
    """Create the weekday theme map if it does not exist. Never overwrites a client's edits."""
    existing = {theme.day_of_week for theme in await list_themes(session, organization_id)}
    created = 0
    for definition in DEFAULT_THEMES:
        if definition.day_of_week in existing:
            continue
        session.add(
            Theme(
                organization_id=organization_id,
                day_of_week=definition.day_of_week,
                label=definition.label,
                focus_category=definition.focus_category,
                default_post_type=definition.default_post_type,
                default_engagement_type=definition.default_engagement_type,
            )
        )
        created += 1
    await session.commit()
    return created


# --- Holidays ---------------------------------------------------------------


async def seed_holidays(
    session: AsyncSession,
    *,
    years: list[int] | None = None,
    organization_id: uuid.UUID | None = None,
) -> HolidaySeedResult:
    """Seed the calendar for the given years. Idempotent, and safe to re-run each January.

    `organization_id=None` writes the shared defaults every org sees.
    """
    if not years:
        current = datetime.now(tz=UTC).year
        years = [current, current + 1]

    existing = {
        (row.slug, row.observed_on)
        for row in (
            await session.execute(
                select(Holiday).where(
                    Holiday.organization_id == organization_id
                    if organization_id is not None
                    else Holiday.organization_id.is_(None)
                )
            )
        ).scalars()
    }

    created = skipped = 0
    for year in years:
        for definition, observed_on in holidays_for_year(year):
            if (definition.slug, observed_on) in existing:
                skipped += 1
                continue
            session.add(
                Holiday(
                    organization_id=organization_id,
                    slug=definition.slug,
                    name=definition.name,
                    observed_on=observed_on,
                    relevance=definition.relevance,
                )
            )
            existing.add((definition.slug, observed_on))
            created += 1

    await session.commit()
    logger.info(
        "holidays_seeded",
        extra={"holidays_created": created, "holidays_existing": skipped, "years": years},
    )
    return HolidaySeedResult(created=created, existing=skipped, years=years)


async def list_holidays(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
) -> list[Holiday]:
    """Holidays in a window: the shared defaults plus this org's own, with an org row of the same
    slug and date replacing the default."""
    start = start or datetime.now(tz=UTC).date()
    end = end or (start + timedelta(days=60))

    rows = (
        await session.execute(
            select(Holiday)
            .where(
                or_(
                    Holiday.organization_id == organization_id,
                    Holiday.organization_id.is_(None),
                ),
                Holiday.observed_on >= start,
                Holiday.observed_on <= end,
            )
            .order_by(Holiday.observed_on)
        )
    ).scalars()

    by_key: dict[tuple[str, date], Holiday] = {}
    for holiday in rows:
        key = (holiday.slug, holiday.observed_on)
        current = by_key.get(key)
        # An org-specific row wins over the shared default.
        if current is None or (current.organization_id is None and holiday.organization_id):
            by_key[key] = holiday
    return sorted(by_key.values(), key=lambda h: (h.observed_on, h.name))


# --- Local events -----------------------------------------------------------


async def list_events(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[LocalEvent]:
    start = start or datetime.now(tz=UTC)
    end = end or (start + timedelta(days=30))
    rows = (
        await session.execute(
            select(LocalEvent)
            .where(
                LocalEvent.organization_id == organization_id,
                LocalEvent.starts_at >= start,
                LocalEvent.starts_at <= end,
                LocalEvent.active.is_(True),
                LocalEvent.marketing_eligible.is_(True),
                LocalEvent.safety_status == EventSafetyStatus.APPROVED,
            )
            .order_by(LocalEvent.starts_at)
        )
    ).scalars()
    return list(rows)


async def refresh_events(
    session: AsyncSession,
    organization_id: uuid.UUID,
    settings: Settings,
    *,
    window_days: int | None = None,
) -> EventRefreshResult:
    """Refresh verified Westford events, gated to one successful SerpApi search per 48 hours.

    A daily trigger provides failure recovery. Provider failures are converted into per-organization
    result messages by ``refresh_events_for_all_orgs``.
    """
    organization = (
        await session.execute(select(Organization).where(Organization.id == organization_id))
    ).scalar_one_or_none()
    if organization is None:
        raise NotFoundError("Organization not found")

    adapter = get_events_adapter(settings)
    window = window_days or settings.events_window_days
    start = datetime.now(tz=UTC)
    query = EventQuery(
        city=organization.city,
        state=organization.state,
        country=organization.country or "US",
        start=start,
        end=start + timedelta(days=window),
        radius_km=settings.events_radius_km,
        timezone_name=settings.events_timezone,
        location=settings.events_search_location,
    )

    if isinstance(adapter, NullEventsAdapter):
        return EventRefreshResult(
            provider="none",
            fetched=0,
            created=0,
            updated=0,
            window_days=window,
            message="No events provider configured; set EVENTS_PROVIDER and its API key.",
        )

    if adapter.source is EventSource.SERPAPI:
        cutoff = start - timedelta(hours=settings.events_refresh_hours)
        last_success = (
            await session.execute(
                select(func.max(PlatformApiCall.created_at)).where(
                    PlatformApiCall.organization_id == organization_id,
                    PlatformApiCall.platform == ExternalService.EVENTS,
                    PlatformApiCall.endpoint == adapter.endpoint,
                    PlatformApiCall.response_status == 200,
                )
            )
        ).scalar_one_or_none()
        if last_success is not None and last_success.tzinfo is None:
            last_success = last_success.replace(tzinfo=UTC)
        if last_success is not None and last_success >= cutoff:
            return EventRefreshResult(
                provider=adapter.source.value,
                fetched=0,
                created=0,
                updated=0,
                skipped=True,
                window_days=window,
                message="Skipped: the last successful SerpApi refresh was less than 48 hours ago.",
            )

    accepted: list[tuple[NormalizedEvent, EventAssessment | None, str]] = []
    rejected = 0
    deduplicated = 0

    try:
        async with record_call(
            session,
            organization_id=organization_id,
            service=ExternalService.EVENTS,
            endpoint=adapter.endpoint,
            request_summary={
                "city": query.city,
                "state": query.state,
                "radius_km": query.radius_km,
                "window_days": window,
            },
        ) as call:
            fetched = await adapter.fetch_events(query)
            seen_fingerprints: set[str] = set()
            for event in fetched:
                fingerprint = event_fingerprint(
                    title=event.title,
                    starts_at=event.starts_at,
                    venue=event.venue,
                    address=event.raw.get("address"),
                )
                if fingerprint in seen_fingerprints:
                    deduplicated += 1
                    continue
                seen_fingerprints.add(fingerprint)
                if event.source is EventSource.SERPAPI:
                    if not event_matches_location(
                        event.raw.get("address"), settings.events_search_location
                    ):
                        rejected += 1
                        continue
                    assessment = assess_event(
                        title=event.title,
                        venue=event.venue,
                        category=event.category,
                        raw=event.raw,
                    )
                    if not assessment.approved:
                        rejected += 1
                        continue
                else:
                    # Legacy automated sources are retained for audit and ignored by decisioning.
                    assessment = None
                accepted.append((event, assessment, fingerprint))
            call.response_status = 200
            call.extra["events"] = len(fetched)
            call.extra["accepted"] = len(accepted)
            call.extra["rejected"] = rejected
            call.extra["deduplicated"] = deduplicated
    except httpx.HTTPStatusError as exc:
        await session.commit()  # keep the audit row even though the call failed
        raise ExternalServiceError(
            "The events provider rejected the request",
            detail={"status": exc.response.status_code},
        ) from exc
    except (httpx.HTTPError, NotImplementedError) as exc:
        await session.commit()
        raise ExternalServiceError("Could not reach the events provider") from exc

    existing_by_key = {
        (event.source, event.external_id): event
        for event in (
            await session.execute(
                select(LocalEvent).where(LocalEvent.organization_id == organization_id)
            )
        ).scalars()
    }
    existing_by_fingerprint = {
        event.fingerprint: event
        for event in existing_by_key.values()
        if event.fingerprint is not None
    }

    created = updated = 0
    for event, assessment, fingerprint in accepted:
        key = (event.source, event.external_id)
        current = existing_by_key.get(key) or existing_by_fingerprint.get(fingerprint)
        relevance = assessment.as_relevance() if assessment is not None else {}
        eligible = bool(assessment is not None and assessment.approved)
        if current is None:
            current = LocalEvent(
                organization_id=organization_id,
                title=event.title,
                starts_at=event.starts_at,
                ends_at=event.ends_at,
                venue=event.venue,
                distance_km=event.distance_km,
                category=event.category,
                source=event.source,
                external_id=event.external_id,
                fingerprint=fingerprint,
                url=event.url,
                raw=event.raw,
                marketing_eligible=eligible,
                safety_status=(
                    EventSafetyStatus.APPROVED if eligible else EventSafetyStatus.MANUAL_REVIEW
                ),
                relevance=relevance,
                first_seen_at=start,
                last_seen_at=start,
                active=eligible,
            )
            session.add(current)
            existing_by_key[key] = current
            existing_by_fingerprint[fingerprint] = current
            created += 1
        else:
            current.title = event.title
            current.starts_at = event.starts_at
            current.ends_at = event.ends_at
            current.venue = event.venue
            current.distance_km = event.distance_km
            current.category = event.category
            current.external_id = event.external_id
            current.fingerprint = fingerprint
            current.url = event.url
            current.raw = event.raw
            current.marketing_eligible = eligible
            current.safety_status = (
                EventSafetyStatus.APPROVED if eligible else EventSafetyStatus.MANUAL_REVIEW
            )
            current.relevance = relevance
            current.last_seen_at = start
            current.active = eligible
            updated += 1

    # Missing once is not enough to invalidate an event; require two refresh intervals.
    stale_before = start - timedelta(hours=settings.events_refresh_hours * 2)
    for current in existing_by_key.values():
        if (
            current.source is EventSource.SERPAPI
            and current.active
            and current.last_seen_at is not None
            and current.last_seen_at < stale_before
        ):
            current.active = False

    await session.commit()
    logger.info(
        "events_refreshed",
        extra={
            "provider": adapter.source.value,
            "fetched": len(fetched),
            "events_created": created,
            "events_updated": updated,
            "events_rejected": rejected,
            "events_deduplicated": deduplicated,
        },
    )
    return EventRefreshResult(
        provider=adapter.source.value,
        fetched=len(fetched),
        created=created,
        updated=updated,
        rejected=rejected,
        deduplicated=deduplicated,
        window_days=window,
    )


async def refresh_events_for_all_orgs(
    session: AsyncSession, settings: Settings
) -> list[EventRefreshResult]:
    """What the daily Cloud Scheduler job calls. One failing org must not stop the others."""
    organizations = (
        (await session.execute(select(Organization).where(Organization.status == "active")))
        .scalars()
        .all()
    )
    results: list[EventRefreshResult] = []
    for organization in organizations:
        try:
            results.append(await refresh_events(session, organization.id, settings))
        except ExternalServiceError as exc:
            logger.error(
                "events_refresh_failed",
                extra={"organization_id": str(organization.id), "error_message": exc.message},
            )
            results.append(
                EventRefreshResult(
                    provider=settings.events_provider,
                    fetched=0,
                    created=0,
                    updated=0,
                    window_days=settings.events_window_days,
                    message=exc.message,
                )
            )
    return results


def event_source_from_provider(provider: str) -> EventSource:
    try:
        return EventSource(provider)
    except ValueError:
        return EventSource.MANUAL
