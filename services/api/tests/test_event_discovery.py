"""SerpApi parsing, hard event-safety exclusions, deduplication, and event points."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import LocalEvent, Organization
from app.modules.calendars import service
from app.modules.calendars.event_relevance import assess_event
from app.modules.calendars.models import EventSafetyStatus, EventSource
from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.scoring import (
    EventContext,
    ScoringContext,
    ScoringWeights,
    score_products,
)
from app.modules.ingestion.metrics import ProductSignals
from app.modules.integrations.events import (
    EventQuery,
    EventsAdapter,
    NormalizedEvent,
    NullEventsAdapter,
    SerpApiEventsAdapter,
    get_events_adapter,
)


@pytest.mark.parametrize(
    ("title", "venue"),
    (
        ("Family Game Night 21+", "Westford Brewery"),
        ("High School Football Watch Party", "Westford Pub"),
        ("All-Ages Concert", "Westford Brewery"),
        ("Parents Night 21+", "Children's Museum"),
        ("College Homecoming Beer Night", "Local Taproom"),
    ),
)
def test_child_or_youth_signal_always_rejects(title: str, venue: str) -> None:
    assessment = assess_event(title=title, venue=venue)

    assert assessment.approved is False
    assert assessment.status is EventSafetyStatus.REJECTED
    assert assessment.affinities == {}


def test_approved_events_receive_direct_category_affinities() -> None:
    sports = assess_event(title="Bruins Watch Party", venue="Westford Brewery")
    spirits = assess_event(title="Bourbon and Single Malt Tasting", venue="21+ Cocktail Bar")
    agave = assess_event(title="Agave Spirits Tasting", venue="21+ Cocktail Bar")
    nightlife = assess_event(title="21+ Live Music Night", venue="Downtown Nightclub")

    assert sports.approved is True
    assert sports.affinities == {ProductCategory.BEER: 1.0}
    assert spirits.affinities == {ProductCategory.WHISKEY: 1.0}
    assert agave.affinities == {
        ProductCategory.TEQUILA: 1.0,
        ProductCategory.MEZCAL: 0.8,
    }
    assert nightlife.affinities == {
        ProductCategory.BEER: 0.8,
        ProductCategory.READY_TO_DRINK: 0.75,
        ProductCategory.VODKA: 0.65,
        ProductCategory.TEQUILA: 0.6,
    }


def test_ambiguous_distillery_event_is_rejected_instead_of_guessed() -> None:
    assessment = assess_event(title="Distillery Open House", venue="Westford Distillery")

    assert assessment.approved is False
    assert assessment.reasons == ("insufficient_adult_alcohol_relevance",)


@pytest.mark.parametrize(
    ("days_away", "expected_points"),
    ((0, 0.60), (1, 0.45), (2, 0.30), (3, 0.15), (4, 0.0)),
)
def test_event_points_apply_only_on_d3_d2_d1_and_event_day(
    days_away: int, expected_points: float
) -> None:
    target = date(2026, 8, 11)
    product = Product(
        organization_id=uuid.uuid4(),
        sku="BEER-1",
        name="Test Beer",
        category=ProductCategory.BEER,
        cost=Decimal("10"),
        price=Decimal("20"),
        active=True,
    )
    product.id = uuid.uuid4()
    signals = ProductSignals(
        product_id=product.id,
        stock_on_hand=40,
        stock_captured_at=None,
        units_sold=10,
        revenue=Decimal("200"),
        window_days=28,
    )
    context = ScoringContext(
        target_date=target,
        events=(
            EventContext(
                title="Bruins Watch Party",
                starts_at=target + timedelta(days=days_away),
                category_affinities=((ProductCategory.BEER, 1.0),),
            ),
        ),
    )

    result = score_products([product], {product.id: signals}, context, ScoringWeights())

    assert result.candidates[0].components["event"] == pytest.approx(expected_points)


def test_future_event_reservation_protects_sku_from_ordinary_posts() -> None:
    target = date(2026, 8, 11)
    product = Product(
        organization_id=uuid.uuid4(),
        sku="RESERVED-1",
        name="Reserved Beer",
        category=ProductCategory.BEER,
        active=True,
    )
    product.id = uuid.uuid4()
    signals = ProductSignals(
        product_id=product.id,
        stock_on_hand=40,
        stock_captured_at=None,
        units_sold=10,
        revenue=Decimal("200"),
        window_days=28,
    )

    reserved = score_products(
        [product],
        {product.id: signals},
        ScoringContext(
            target_date=target,
            last_featured={product.id: target + timedelta(days=1)},
        ),
    )
    distant = score_products(
        [product],
        {product.id: signals},
        ScoringContext(
            target_date=target,
            last_featured={product.id: target + timedelta(days=30)},
        ),
    )

    assert reserved.candidates == []
    assert "reserved in 1 day" in reserved.excluded[0].reason
    assert len(distant.candidates) == 1


def test_serpapi_google_events_payload_is_normalized() -> None:
    query = EventQuery(
        city="Westford",
        state="MA",
        country="US",
        start=datetime(2026, 8, 11, tzinfo=UTC),
        end=datetime(2026, 9, 10, tzinfo=UTC),
        radius_km=40,
        timezone_name="America/New_York",
        location="Westford, Massachusetts, United States",
    )
    payload = {
        "events_results": [
            {
                "title": "Bruins Watch Party",
                "date": {"start_date": "Aug 13", "when": "Thu, Aug 13, 7:30 PM"},
                "venue": {"name": "Westford Brewery"},
                "address": ["1 Main St", "Westford, MA"],
                "link": "https://example.test/event",
            }
        ]
    }

    events = SerpApiEventsAdapter("secret").parse(payload, query=query)

    assert len(events) == 1
    assert events[0].source is EventSource.SERPAPI
    assert events[0].venue == "Westford Brewery"
    assert events[0].starts_at.isoformat() == "2026-08-13T19:30:00-04:00"

    params = SerpApiEventsAdapter("secret").build_params(query, "events in {place}", "date:month")
    assert params["engine"] == "google_events"
    assert params["htichips"] == "date:month"
    assert params["location"] == "Westford, Massachusetts, United States"


def test_legacy_provider_setting_no_longer_routes_automated_discovery() -> None:
    adapter = get_events_adapter(
        Settings(env="local", events_provider="ticketmaster", ticketmaster_api_key="legacy-key")
    )

    assert isinstance(adapter, NullEventsAdapter)


class FakeSerpAdapter(EventsAdapter):
    source = EventSource.SERPAPI
    endpoint = "https://serpapi.test/search"

    def __init__(self, events: list[NormalizedEvent]) -> None:
        self.events = events
        self.calls = 0

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        self.calls += 1
        return self.events


def _serp_event(external_id: str, title: str, venue: str) -> NormalizedEvent:
    return NormalizedEvent(
        external_id=external_id,
        title=title,
        starts_at=datetime.now(tz=UTC) + timedelta(days=3),
        ends_at=None,
        venue=venue,
        distance_km=None,
        category=None,
        url="https://example.test/event",
        source=EventSource.SERPAPI,
        raw={"address": "Westford, MA"},
    )


async def test_serp_refresh_filters_safety_deduplicates_and_waits_48_hours(
    session: AsyncSession,
    organization: Organization,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    safe = _serp_event("one", "Bruins Watch Party", "Westford Brewery")
    duplicate = _serp_event("two", "Bruins Watch Party", "Westford Brewery")
    unsafe = _serp_event("three", "Family Game Night", "Westford Brewery")
    outside = _serp_event("four", "Beer Tasting Night", "Lowell Brewery")
    outside.raw["address"] = "Lowell, MA"
    adapter = FakeSerpAdapter([safe, duplicate, unsafe, outside])
    monkeypatch.setattr(service, "get_events_adapter", lambda _: adapter)
    settings = Settings(
        env="local",
        events_provider="serpapi",
        serpapi_api_key="test-key",
        events_refresh_hours=48,
    )

    first = await service.refresh_events(session, organization.id, settings)
    second = await service.refresh_events(session, organization.id, settings)

    assert first.created == 1
    assert first.rejected == 2
    assert first.deduplicated == 1
    assert second.skipped is True
    assert adapter.calls == 1
    rows = list((await session.execute(select(LocalEvent))).scalars())
    assert len(rows) == 1
    assert rows[0].marketing_eligible is True
    assert rows[0].safety_status is EventSafetyStatus.APPROVED
    assert rows[0].relevance["affinities"] == {"beer": 1.0}
