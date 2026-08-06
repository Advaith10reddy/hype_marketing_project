"""Local events providers.

A big sports night or a festival two blocks away is a genuine reason to feature beer or whiskey that
week, so this feeds the Phase 2 scoring engine. Behind an interface because the provider is the
client's choice and their key sits on the client's billing account
(`04-EXTERNAL-INTEGRATIONS.md`, `05-OWNERSHIP-AND-HANDOVER.md`).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.core.config import Settings
from app.modules.calendars.models import EventSource

logger = logging.getLogger(__name__)

TICKETMASTER_URL = "https://app.ticketmaster.com/discovery/v2/events.json"
REQUEST_TIMEOUT_SECONDS = 10.0
MAX_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class NormalizedEvent:
    external_id: str
    title: str
    starts_at: datetime
    ends_at: datetime | None
    venue: str | None
    distance_km: Decimal | None
    category: str | None
    url: str | None
    source: EventSource
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EventQuery:
    city: str | None
    state: str | None
    country: str
    start: datetime
    end: datetime
    radius_km: int


class EventsAdapter(ABC):
    """Interface every events provider implements."""

    source: EventSource
    endpoint: str = ""

    @abstractmethod
    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        """Events near the store in the window, normalized."""


class NullEventsAdapter(EventsAdapter):
    """What runs when no provider is configured.

    Returning nothing is the correct behaviour: the store still has holidays and themes to work from,
    and a missing API key should not take the daily job down.
    """

    source = EventSource.MANUAL
    endpoint = "none"

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        logger.info("events_provider_not_configured")
        return []


class TicketmasterAdapter(EventsAdapter):
    """Ticketmaster Discovery API v2."""

    source = EventSource.TICKETMASTER
    endpoint = TICKETMASTER_URL

    def __init__(self, api_key: str, *, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._client = client

    def build_params(self, query: EventQuery) -> dict[str, Any]:
        params: dict[str, Any] = {
            "apikey": self._api_key,
            "countryCode": query.country,
            "startDateTime": _to_tm_datetime(query.start),
            "endDateTime": _to_tm_datetime(query.end),
            "size": MAX_PAGE_SIZE,
            "sort": "date,asc",
            "radius": query.radius_km,
            "unit": "km",
        }
        if query.city:
            params["city"] = query.city
        if query.state:
            params["stateCode"] = query.state
        return params

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=10),
        reraise=True,
    )
    async def _get(self, client: httpx.AsyncClient, params: dict[str, Any]) -> httpx.Response:
        response = await client.get(TICKETMASTER_URL, params=params)
        # 4xx other than rate limiting is our fault and will not fix itself on retry.
        if response.status_code == 429 or response.status_code >= 500:
            response.raise_for_status()
        return response

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        params = self.build_params(query)
        if self._client is not None:
            response = await self._get(self._client, params)
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                response = await self._get(client, params)
        response.raise_for_status()
        return self.parse(response.json())

    def parse(self, payload: dict[str, Any]) -> list[NormalizedEvent]:
        raw_events = payload.get("_embedded", {}).get("events", [])
        events: list[NormalizedEvent] = []
        for item in raw_events:
            try:
                events.append(self._parse_event(item))
            except (KeyError, ValueError, TypeError) as exc:
                # One malformed event must not lose the other ninety-nine.
                logger.warning(
                    "event_parse_failed",
                    extra={"external_id": item.get("id"), "reason": type(exc).__name__},
                )
        return events

    def _parse_event(self, item: dict[str, Any]) -> NormalizedEvent:
        dates = item.get("dates", {})
        start = dates.get("start", {})
        starts_at = _parse_tm_datetime(start)
        if starts_at is None:
            raise ValueError("event has no usable start time")

        venues = item.get("_embedded", {}).get("venues", [])
        venue = venues[0] if venues else {}
        distance = venue.get("distance")

        classifications = item.get("classifications", [])
        segment = classifications[0].get("segment", {}).get("name") if classifications else None

        return NormalizedEvent(
            external_id=str(item["id"]),
            title=str(item.get("name") or "Untitled event"),
            starts_at=starts_at,
            ends_at=_parse_tm_datetime(dates.get("end", {})),
            venue=venue.get("name"),
            distance_km=Decimal(str(distance)) if distance is not None else None,
            category=segment,
            url=item.get("url"),
            source=EventSource.TICKETMASTER,
            raw={"id": item.get("id"), "name": item.get("name"), "segment": segment},
        )


class EventbriteAdapter(EventsAdapter):
    """Placeholder.

    Eventbrite withdrew public event *search* from its API in 2020 — an API key only reaches events
    the authenticated account owns. Keeping the class here documents that finding so nobody spends a
    day rediscovering it; Ticketmaster is the working provider for discovering local events.
    """

    source = EventSource.EVENTBRITE
    endpoint = "https://www.eventbriteapi.com/v3/"

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        raise NotImplementedError(
            "Eventbrite's public event search API was withdrawn in 2020; its API only returns events "
            "owned by the authenticated account. Use EVENTS_PROVIDER=ticketmaster, or implement this "
            "against a client-owned Eventbrite organiser account."
        )


def get_events_adapter(settings: Settings) -> EventsAdapter:
    """Pick the provider from config. Unknown or unconfigured providers degrade to no events."""
    provider = (settings.events_provider or "none").strip().lower()

    if provider == "ticketmaster":
        if not settings.ticketmaster_api_key:
            logger.warning("events_provider_missing_key", extra={"provider": provider})
            return NullEventsAdapter()
        return TicketmasterAdapter(settings.ticketmaster_api_key)

    if provider == "eventbrite":
        if not settings.eventbrite_api_key:
            logger.warning("events_provider_missing_key", extra={"provider": provider})
            return NullEventsAdapter()
        return EventbriteAdapter(settings.eventbrite_api_key)

    return NullEventsAdapter()


def _to_tm_datetime(value: datetime) -> str:
    """Ticketmaster wants `YYYY-MM-DDTHH:MM:SSZ` with no fractional seconds."""
    return value.astimezone(tz=None).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_tm_datetime(block: dict[str, Any]) -> datetime | None:
    raw = block.get("dateTime")
    if raw:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    local_date = block.get("localDate")
    if local_date:
        local_time = block.get("localTime") or "00:00:00"
        return datetime.fromisoformat(f"{local_date}T{local_time}+00:00")
    return None
