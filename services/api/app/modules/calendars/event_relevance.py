"""Deterministic, fail-closed safety and alcohol relevance for discovered events.

This module deliberately does not use an LLM. A negative child/youth signal always wins, and an
event without clear adult/alcohol context is rejected instead of being guessed into a category.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.modules.calendars.models import EventSafetyStatus
from app.modules.catalog.models import ProductCategory


def _normalized(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    text = text.casefold().replace("21+", " 21 plus ").replace("18+", " 18 plus ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _has(text: str, phrase: str) -> bool:
    return f" {_normalized(phrase)} " in f" {text} "


HARD_MINOR_TERMS = (
    "kid",
    "kids",
    "child",
    "children",
    "childrens",
    "family",
    "family friendly",
    "all ages",
    "teen",
    "teenager",
    "youth",
    "junior",
    "school",
    "high school",
    "middle school",
    "elementary",
    "student",
    "campus",
    "college",
    "little league",
    "scout",
    "scouts",
    "pta",
    "prom",
    "homecoming",
    "daycare",
    "playground",
    "under 18",
    "under 21",
)

HARD_MINOR_VENUES = (
    "library",
    "children museum",
    "childrens museum",
    "youth center",
    "school",
    "college",
    "university",
    "playground",
    "summer camp",
    "day camp",
    "pediatric",
)

ADULT_CONTEXT_TERMS = (
    "21 plus",
    "adults only",
    "adult night",
    "brewery",
    "brewing company",
    "taproom",
    "beer garden",
    "winery",
    "wine bar",
    "distillery",
    "cocktail bar",
    "pub",
    "tavern",
    "nightclub",
)

PRO_SPORT_TERMS = (
    "bruins",
    "celtics",
    "patriots",
    "red sox",
    "new england revolution",
    "nhl",
    "nba",
    "nfl",
    "mlb",
    "major league",
    "professional game",
)

MUSIC_TERMS = ("concert", "live music", "dj night", "dance night", "nightlife")
FOOD_TERMS = ("pairing dinner", "wine dinner", "chef dinner", "tasting menu", "food pairing")
FESTIVAL_TERMS = ("festival", "street fair", "food fair")

EXPLICIT_CATEGORY_TERMS: tuple[tuple[ProductCategory, float, tuple[str, ...]], ...] = (
    (ProductCategory.SAKE_AND_SOJU, 1.0, ("sake", "soju")),
    (ProductCategory.WHISKEY, 1.0, ("whiskey", "whisky", "bourbon", "scotch", "single malt")),
    (
        ProductCategory.TEQUILA,
        1.0,
        ("tequila", "margarita", "agave spirit", "agave spirits"),
    ),
    (ProductCategory.MEZCAL, 1.0, ("mezcal",)),
    (ProductCategory.BRANDY, 1.0, ("brandy", "cognac", "armagnac")),
    (ProductCategory.VODKA, 1.0, ("vodka",)),
    (ProductCategory.RUM, 1.0, ("rum",)),
    (ProductCategory.GIN, 1.0, ("gin",)),
    (ProductCategory.CIDER, 1.0, ("cider",)),
    (
        ProductCategory.WINE,
        1.0,
        ("wine tasting", "wine festival", "wine dinner", "wine night", "winery"),
    ),
    (ProductCategory.BEER, 1.0, ("beer", "brewery", "taproom", "brewing company")),
    (ProductCategory.READY_TO_DRINK, 1.0, ("hard seltzer", "canned cocktail", "ready to drink")),
)


@dataclass(frozen=True, slots=True)
class EventAssessment:
    approved: bool
    status: EventSafetyStatus
    kind: str | None
    affinities: dict[ProductCategory, float]
    reasons: tuple[str, ...]

    def as_relevance(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "affinities": {category.value: score for category, score in self.affinities.items()},
            "reasons": list(self.reasons),
        }


def assess_event(
    *,
    title: str,
    venue: str | None = None,
    category: str | None = None,
    raw: dict[str, Any] | None = None,
) -> EventAssessment:
    """Return an approved category map or a hard rejection. Negative signals win absolutely."""

    raw = raw or {}
    description = raw.get("description") or raw.get("snippet") or ""
    address = raw.get("address") or ""
    all_text = _normalized(
        " ".join(map(str, (title, venue or "", category or "", description, address)))
    )
    venue_text = _normalized(" ".join(map(str, (venue or "", address))))

    minor_hits = sorted({term for term in HARD_MINOR_TERMS if _has(all_text, term)})
    venue_hits = sorted({term for term in HARD_MINOR_VENUES if _has(venue_text, term)})
    if minor_hits or venue_hits:
        reasons = tuple(f"minor_signal:{term}" for term in minor_hits) + tuple(
            f"minor_venue:{term}" for term in venue_hits
        )
        return EventAssessment(False, EventSafetyStatus.REJECTED, None, {}, reasons)

    adult_context = any(_has(all_text, term) for term in ADULT_CONTEXT_TERMS)
    explicit: dict[ProductCategory, float] = {}
    for product_category, score, phrases in EXPLICIT_CATEGORY_TERMS:
        if any(_has(all_text, phrase) for phrase in phrases):
            explicit[product_category] = score

    # Explicit named alcohol plus an actual event/adult context is the most reliable mapping.
    event_context = any(
        _has(all_text, term)
        for term in (
            "tasting",
            "festival",
            "dinner",
            "pairing",
            "class",
            "seminar",
            "night",
            "party",
            "expo",
            "tour",
        )
    )
    if explicit and (adult_context or event_context):
        if ProductCategory.TEQUILA in explicit and (
            _has(all_text, "agave spirit")
            or _has(all_text, "agave spirits")
            or _has(all_text, "margarita")
        ):
            explicit.setdefault(ProductCategory.MEZCAL, 0.8)
        return EventAssessment(
            True,
            EventSafetyStatus.APPROVED,
            "explicit_alcohol",
            explicit,
            ("clear_alcohol_category", "adult_or_event_context"),
        )

    # Broad events are eligible only when their setting is explicitly adult-oriented.
    if adult_context and any(_has(all_text, term) for term in FOOD_TERMS):
        return EventAssessment(
            True,
            EventSafetyStatus.APPROVED,
            "adult_food_pairing",
            {ProductCategory.WINE: 1.0},
            ("adult_context", "food_pairing"),
        )

    sports_signal = any(_has(all_text, term) for term in PRO_SPORT_TERMS)
    watch_signal = _has(all_text, "watch party") or _has(all_text, "game night")
    if adult_context and (sports_signal or watch_signal):
        return EventAssessment(
            True,
            EventSafetyStatus.APPROVED,
            "adult_sports_watch_party",
            {ProductCategory.BEER: 1.0, ProductCategory.WHISKEY: 0.65},
            ("adult_context", "professional_sports_or_watch_party"),
        )

    if adult_context and any(_has(all_text, term) for term in MUSIC_TERMS):
        return EventAssessment(
            True,
            EventSafetyStatus.APPROVED,
            "adult_music_nightlife",
            {
                ProductCategory.BEER: 0.8,
                ProductCategory.READY_TO_DRINK: 0.75,
                ProductCategory.VODKA: 0.65,
                ProductCategory.TEQUILA: 0.6,
            },
            ("adult_context", "music_or_nightlife"),
        )

    if adult_context and any(_has(all_text, term) for term in FESTIVAL_TERMS):
        return EventAssessment(
            True,
            EventSafetyStatus.APPROVED,
            "adult_general_festival",
            {
                ProductCategory.BEER: 0.9,
                ProductCategory.TEQUILA: 0.7,
                ProductCategory.READY_TO_DRINK: 0.7,
            },
            ("adult_context", "festival"),
        )

    return EventAssessment(
        False,
        EventSafetyStatus.REJECTED,
        None,
        {},
        ("insufficient_adult_alcohol_relevance",),
    )


def event_fingerprint(
    *, title: str, starts_at: datetime, venue: str | None, address: object = None
) -> str:
    """Stable event-occurrence identity used across overlapping SerpApi searches."""

    identity = "|".join(
        (
            _normalized(title),
            starts_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ"),
            _normalized(venue),
            _normalized(address),
        )
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def event_matches_location(address: object, configured_location: str) -> bool:
    """Fail closed when a result cannot be verified as belonging to the configured city."""

    configured_city = configured_location.split(",", 1)[0].strip()
    return bool(configured_city and _has(_normalized(address), configured_city))
