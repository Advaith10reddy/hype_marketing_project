"""Themes, holidays, and local events."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Holiday, LocalEvent, Organization, ProductCategory
from app.modules.calendars import service
from app.modules.calendars.holiday_data import HOLIDAYS, holidays_for_year
from app.modules.calendars.models import EventSource
from app.modules.calendars.schemas import ThemeUpdate
from app.modules.integrations.events import EventQuery, EventsAdapter, NormalizedEvent

# --- Themes -----------------------------------------------------------------


async def test_seeded_themes_cover_every_weekday(
    session: AsyncSession, organization: Organization
) -> None:
    created = await service.seed_themes(session, organization.id)

    assert created == 7
    themes = await service.list_themes(session, organization.id)
    assert [theme.day_of_week for theme in themes] == [0, 1, 2, 3, 4, 5, 6]
    assert themes[1].label == "Tequila Tuesday"
    assert themes[1].focus_category is ProductCategory.TEQUILA


async def test_reseeding_themes_never_overwrites_client_edits(
    session: AsyncSession, organization: Organization
) -> None:
    await service.seed_themes(session, organization.id)
    themes = await service.list_themes(session, organization.id)
    await service.update_theme(
        session, organization.id, themes[1].id, ThemeUpdate(label="Taco Tuesday")
    )

    created = await service.seed_themes(session, organization.id)

    assert created == 0
    themes = await service.list_themes(session, organization.id)
    assert themes[1].label == "Taco Tuesday"


async def test_theme_edits_persist_per_organization(
    session: AsyncSession, organization: Organization
) -> None:
    await service.seed_themes(session, organization.id)
    themes = await service.list_themes(session, organization.id)

    updated = await service.update_theme(
        session,
        organization.id,
        themes[0].id,
        ThemeUpdate(label="Merlot Monday", focus_category=ProductCategory.WINE),
    )

    assert updated.label == "Merlot Monday"
    assert updated.focus_category is ProductCategory.WINE


# --- Holidays ---------------------------------------------------------------


def test_floating_holidays_are_computed_per_year() -> None:
    """Thanksgiving is the fourth Thursday of November — 2026 is the 26th."""
    by_slug = dict(_holidays(2026))

    assert by_slug["thanksgiving"] == date(2026, 11, 26)
    # Blackout Wednesday is defined as the day before, not a separate hard-coded date.
    assert by_slug["blackout-wednesday"] == date(2026, 11, 25)
    assert by_slug["black-friday"] == date(2026, 11, 27)
    # Last Monday of May.
    assert by_slug["memorial-day"] == date(2026, 5, 25)
    assert by_slug["labor-day"] == date(2026, 9, 7)


def test_fixed_holidays_land_on_their_date() -> None:
    by_slug = dict(_holidays(2027))

    assert by_slug["cinco-de-mayo"] == date(2027, 5, 5)
    assert by_slug["st-patricks-day"] == date(2027, 3, 17)
    assert by_slug["new-years-eve"] == date(2027, 12, 31)


def test_every_holiday_carries_relevance_the_scoring_engine_can_read() -> None:
    for definition in HOLIDAYS:
        assert "categories" in definition.relevance
        assert "boost" in definition.relevance
        assert isinstance(definition.relevance["categories"], list)


def test_drinking_holidays_map_to_real_product_categories() -> None:
    """A typo'd category here would silently stop the boost applying in Phase 2."""
    valid = {category.value for category in ProductCategory}
    for definition in HOLIDAYS:
        assert set(definition.relevance["categories"]) <= valid, definition.slug


async def test_seeding_holidays_is_idempotent(session: AsyncSession) -> None:
    first = await service.seed_holidays(session, years=[2026])
    second = await service.seed_holidays(session, years=[2026])

    assert first.created == len(HOLIDAYS)
    assert second.created == 0
    assert second.existing == len(HOLIDAYS)


async def test_upcoming_holidays_are_filtered_to_the_window(
    session: AsyncSession, organization: Organization
) -> None:
    await service.seed_holidays(session, years=[2026])

    holidays = await service.list_holidays(
        session, organization.id, start=date(2026, 3, 1), end=date(2026, 3, 31)
    )

    assert [holiday.slug for holiday in holidays] == ["st-patricks-day", "national-whiskey-day"]


async def test_an_org_holiday_overrides_the_shared_default(
    session: AsyncSession, organization: Organization
) -> None:
    await service.seed_holidays(session, years=[2026])
    session.add(
        Holiday(
            organization_id=organization.id,
            slug="st-patricks-day",
            name="St. Patrick's Day (our version)",
            observed_on=date(2026, 3, 17),
            relevance={"categories": ["beer"], "boost": 2.5},
        )
    )
    await session.commit()

    holidays = await service.list_holidays(
        session, organization.id, start=date(2026, 3, 17), end=date(2026, 3, 17)
    )

    assert len(holidays) == 1
    assert holidays[0].organization_id == organization.id
    assert holidays[0].relevance["boost"] == 2.5


# --- Local events -----------------------------------------------------------


class FakeEventsAdapter(EventsAdapter):
    source = EventSource.TICKETMASTER
    endpoint = "https://example.test/events"

    def __init__(self, events: list[NormalizedEvent]) -> None:
        self.events = events
        self.queries: list[EventQuery] = []

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        self.queries.append(query)
        return self.events


def make_event(external_id: str, title: str, days_ahead: int = 3) -> NormalizedEvent:
    return NormalizedEvent(
        external_id=external_id,
        title=title,
        starts_at=datetime.now(tz=UTC) + timedelta(days=days_ahead),
        ends_at=None,
        venue="The Arena",
        distance_km=Decimal("4.20"),
        category="Sports",
        url="https://example.test/e/1",
        source=EventSource.TICKETMASTER,
    )


@pytest.fixture
def events_settings() -> Settings:
    return Settings(env="local", events_provider="ticketmaster", ticketmaster_api_key="test-key")


async def test_refresh_creates_events(
    session: AsyncSession,
    organization: Organization,
    events_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = FakeEventsAdapter([make_event("evt-1", "Home Game")])
    monkeypatch.setattr(service, "get_events_adapter", lambda _: adapter)

    result = await service.refresh_events(session, organization.id, events_settings)

    assert result.created == 1
    assert result.fetched == 1
    event = (await session.execute(select(LocalEvent))).scalar_one()
    assert event.title == "Home Game"
    assert event.distance_km == Decimal("4.20")


async def test_refresh_dedupes_on_external_id(
    session: AsyncSession,
    organization: Organization,
    events_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job runs daily; the same event must update rather than multiply."""
    adapter = FakeEventsAdapter([make_event("evt-1", "Home Game")])
    monkeypatch.setattr(service, "get_events_adapter", lambda _: adapter)
    await service.refresh_events(session, organization.id, events_settings)

    adapter.events = [make_event("evt-1", "Home Game (rescheduled)")]
    result = await service.refresh_events(session, organization.id, events_settings)

    assert result.created == 0
    assert result.updated == 1
    event = (await session.execute(select(LocalEvent))).scalar_one()
    assert event.title == "Home Game (rescheduled)"


async def test_refresh_queries_the_stores_own_city(
    session: AsyncSession,
    organization: Organization,
    events_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = FakeEventsAdapter([])
    monkeypatch.setattr(service, "get_events_adapter", lambda _: adapter)

    await service.refresh_events(session, organization.id, events_settings)

    assert adapter.queries[0].city == "Austin"
    assert adapter.queries[0].state == "TX"


async def test_refresh_without_a_provider_is_a_no_op_not_a_failure(
    session: AsyncSession, organization: Organization
) -> None:
    """A missing API key must not take the daily job down — the store still has holidays and themes."""
    result = await service.refresh_events(session, organization.id, Settings(env="local"))

    assert result.provider == "none"
    assert result.created == 0
    assert result.message is not None


async def test_refresh_logs_the_outbound_call(
    session: AsyncSession,
    organization: Organization,
    events_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every external call is audited — `01-ARCHITECTURE.md` § Observability."""
    from app.models import PlatformApiCall

    monkeypatch.setattr(service, "get_events_adapter", lambda _: FakeEventsAdapter([]))

    await service.refresh_events(session, organization.id, events_settings)

    call = (await session.execute(select(PlatformApiCall))).scalar_one()
    assert call.platform.value == "events"
    assert call.response_status == 200
    assert call.latency_ms is not None


def _holidays(year: int) -> list[tuple[str, date]]:
    return [(definition.slug, observed) for definition, observed in holidays_for_year(year)]
