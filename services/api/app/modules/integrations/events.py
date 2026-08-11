"""Local events providers.

A big sports night or a festival two blocks away is a genuine reason to feature beer or whiskey that
week, so this feeds the Phase 2 scoring engine. Behind an interface because the provider is the
client's choice and their key sits on the client's billing account
(`04-EXTERNAL-INTEGRATIONS.md`, `05-OWNERSHIP-AND-HANDOVER.md`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.core.config import Settings
from app.modules.calendars.models import EventSource

logger = logging.getLogger(__name__)

TICKETMASTER_URL = "https://app.ticketmaster.com/discovery/v2/events.json"
SERPAPI_URL = "https://serpapi.com/search.json"
REQUEST_TIMEOUT_SECONDS = 10.0
MAX_PAGE_SIZE = 100
SERP_SEARCH_TEMPLATES = (
    "events in {place}",
    "sports watch party in {place}",
    "beer wine tasting brewery events in {place}",
    "21+ live music nightlife in {place}",
)
SERP_DATE_FILTERS = ("date:month", "date:next_month")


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
    timezone_name: str = "UTC"
    location: str | None = None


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
    """Retired Ticketmaster adapter retained only for migration/audit compatibility."""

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
    day rediscovering it. Automated discovery now routes exclusively through SerpApi.
    """

    source = EventSource.EVENTBRITE
    endpoint = "https://www.eventbriteapi.com/v3/"

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        raise NotImplementedError(
            "Eventbrite's public event search API was withdrawn in 2020; its API only returns events "
            "owned by the authenticated account. Use EVENTS_PROVIDER=serpapi, or implement this "
            "against a client-owned Eventbrite organiser account."
        )


class SerpApiEventsAdapter(EventsAdapter):
    """Google Events discovery through SerpApi.

    Several narrow queries improve recall; the returned occurrences are deduplicated before the
    calendar service applies its stricter cross-refresh fingerprint and safety gate.
    """

    source = EventSource.SERPAPI
    endpoint = SERPAPI_URL

    def __init__(self, api_key: str, *, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._client = client

    def build_params(
        self, query: EventQuery, search_template: str, date_filter: str
    ) -> dict[str, Any]:
        place = query.location or ", ".join(value for value in (query.city, query.state) if value)
        return {
            "engine": "google_events",
            "api_key": self._api_key,
            "q": search_template.format(place=place),
            "location": place,
            "hl": "en",
            "gl": query.country.casefold(),
            "htichips": date_filter,
            "no_cache": "false",
        }

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=10),
        reraise=True,
    )
    async def _get(self, client: httpx.AsyncClient, params: dict[str, Any]) -> httpx.Response:
        response = await client.get(SERPAPI_URL, params=params)
        if response.status_code == 429 or response.status_code >= 500:
            response.raise_for_status()
        return response

    async def fetch_events(self, query: EventQuery) -> list[NormalizedEvent]:
        async def fetch_one(
            client: httpx.AsyncClient, template: str, date_filter: str
        ) -> list[NormalizedEvent]:
            response = await self._get(client, self.build_params(query, template, date_filter))
            response.raise_for_status()
            return self.parse(response.json(), query=query)

        if self._client is not None:
            batches = await asyncio.gather(
                *(
                    fetch_one(self._client, template, date_filter)
                    for template in SERP_SEARCH_TEMPLATES
                    for date_filter in SERP_DATE_FILTERS
                )
            )
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                batches = await asyncio.gather(
                    *(
                        fetch_one(client, template, date_filter)
                        for template in SERP_SEARCH_TEMPLATES
                        for date_filter in SERP_DATE_FILTERS
                    )
                )

        unique: dict[str, NormalizedEvent] = {}
        for event in (event for batch in batches for event in batch):
            unique.setdefault(event.external_id, event)
        return sorted(unique.values(), key=lambda event: event.starts_at)

    def parse(self, payload: dict[str, Any], *, query: EventQuery) -> list[NormalizedEvent]:
        events: list[NormalizedEvent] = []
        for item in payload.get("events_results") or []:
            try:
                event = self._parse_event(item, query=query)
                if query.start <= event.starts_at <= query.end:
                    events.append(event)
            except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
                logger.warning(
                    "serp_event_parse_failed",
                    extra={"title": item.get("title"), "reason": type(exc).__name__},
                )
        return events

    def _parse_event(self, item: dict[str, Any], *, query: EventQuery) -> NormalizedEvent:
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError("event has no title")
        starts_at = _parse_serp_start(item.get("date"), query=query)
        if starts_at is None:
            raise ValueError("event has no usable start date")

        venue_block = item.get("venue")
        venue = venue_block.get("name") if isinstance(venue_block, dict) else venue_block
        address_block = item.get("address") or []
        if isinstance(address_block, list):
            address = ", ".join(str(part) for part in address_block if part)
        else:
            address = str(address_block)
        category_block = item.get("type")
        category: str | None
        if isinstance(category_block, list):
            category = ", ".join(map(str, category_block))
        else:
            category = str(category_block) if category_block else None

        external_identity = "|".join(
            (
                _identity_text(title),
                starts_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ"),
                _identity_text(venue),
                _identity_text(address),
            )
        )
        external_id = hashlib.sha256(external_identity.encode("utf-8")).hexdigest()
        ticket_info = item.get("ticket_info") or []
        description = item.get("description") or item.get("snippet")

        return NormalizedEvent(
            external_id=external_id,
            title=title,
            starts_at=starts_at,
            ends_at=None,
            venue=str(venue) if venue else None,
            distance_km=None,
            category=category,
            url=item.get("link"),
            source=EventSource.SERPAPI,
            raw={
                "address": address,
                "description": description,
                "date": item.get("date"),
                "type": category_block,
                "ticket_info": ticket_info[:5] if isinstance(ticket_info, list) else ticket_info,
            },
        )


def get_events_adapter(settings: Settings) -> EventsAdapter:
    """Route automated discovery only through SerpApi; every other value disables discovery."""
    provider = (settings.events_provider or "none").strip().lower()

    if provider == "serpapi":
        if not settings.serpapi_api_key:
            logger.warning("events_provider_missing_key", extra={"provider": provider})
            return NullEventsAdapter()
        return SerpApiEventsAdapter(settings.serpapi_api_key)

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


def _identity_text(value: object) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).split())


def _parse_serp_start(value: object, *, query: EventQuery) -> datetime | None:
    """Parse the documented Google Events date block without depending on locale libraries."""

    if isinstance(value, dict):
        date_text = str(value.get("start_date") or value.get("when") or "")
        time_text = str(value.get("when") or "")
    else:
        date_text = str(value or "")
        time_text = date_text
    if not date_text:
        return None

    iso_match = re.search(r"\b\d{4}-\d{2}-\d{2}(?:T[^\s,]+)?", date_text)
    if iso_match:
        parsed_iso = datetime.fromisoformat(iso_match.group(0).replace("Z", "+00:00"))
        if parsed_iso.tzinfo is not None:
            return parsed_iso
        return parsed_iso.replace(tzinfo=ZoneInfo(query.timezone_name))

    month_match = re.search(
        r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
        r"Dec(?:ember)?)\s+(\d{1,2})(?:,?\s+(\d{4}))?\b",
        date_text,
        flags=re.IGNORECASE,
    )
    if month_match is None:
        return None
    month_name, day_text, year_text = month_match.groups()
    month = datetime.strptime(month_name[:3].title(), "%b").month
    year = int(year_text) if year_text else query.start.year

    time_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(AM|PM)\b", time_text, re.I)
    hour = int(time_match.group(1)) if time_match else 0
    minute = int(time_match.group(2) or 0) if time_match else 0
    if time_match:
        meridiem = time_match.group(3).upper()
        hour = hour % 12 + (12 if meridiem == "PM" else 0)
    candidate = datetime(
        year, month, int(day_text), hour, minute, tzinfo=ZoneInfo(query.timezone_name)
    )
    if not year_text and candidate < query.start.replace(hour=0, minute=0) - _THIRTY_DAYS:
        candidate = candidate.replace(year=year + 1)
    return candidate


_THIRTY_DAYS = timedelta(days=30)
