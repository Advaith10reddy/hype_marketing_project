"""The bottle-scoring engine.

Pure functions, no database, no clock — everything it needs is passed in. That makes it deterministic
and exhaustively testable, which matters because this is the logic that decides what a real business
promotes to real customers (`PHASE-2` gotchas: "high-value, high-risk logic").

Every weight comes from `org_settings.scoring_weights`, so the client can retune the strategy without
a deploy. The defaults below are a starting position, not a rule.

Scoring model: each signal produces a contribution in roughly 0 to 1, multiplied by its weight, and
summed. Contributions are recorded per candidate so any ranking can be explained after the fact.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.modules.catalog.models import Product, ProductCategory
from app.modules.ingestion.metrics import ProductSignals, StockBand

#: Margin percentage treated as "excellent". Above this the margin signal saturates.
MARGIN_SATURATION_PCT = Decimal(50)

#: Units/day treated as "flying off the shelf" when normalising velocity.
VELOCITY_SATURATION_PER_DAY = Decimal(2)

#: How far ahead a holiday still counts, and how sharply its influence decays.
HOLIDAY_LOOKAHEAD_DAYS = 10
EVENT_LOOKAHEAD_DAYS = 7

#: Event categories → the product categories they plausibly lift. Coarse on purpose: a big sports
#: night sells beer and whiskey, and pretending to more precision than that would be false.
EVENT_CATEGORY_HINTS: dict[str, tuple[ProductCategory, ...]] = {
    "sports": (ProductCategory.BEER, ProductCategory.WHISKEY),
    "music": (ProductCategory.VODKA, ProductCategory.TEQUILA, ProductCategory.BEER),
    "arts & theatre": (ProductCategory.WINE,),
    "arts": (ProductCategory.WINE,),
    "film": (ProductCategory.WINE,),
    "festival": (ProductCategory.BEER, ProductCategory.TEQUILA),
    "food": (ProductCategory.WINE,),
}


@dataclass(frozen=True, slots=True)
class ScoringWeights:
    """Tunable strategy. Higher weight = that signal matters more to this store."""

    margin: float = 1.0
    #: Push what is sitting on the shelf. Usually the strongest commercial reason to post.
    overstock: float = 1.2
    #: Give slow movers a nudge...
    slow_mover: float = 0.8
    #: ...but also ride what is already selling. Both, because the right mix is a business call.
    fast_mover: float = 0.4
    holiday: float = 1.5
    event: float = 0.6
    theme_match: float = 1.3
    #: Multiplier applied to a product featured recently but outside the hard cooldown.
    recency_penalty: float = 1.0
    #: Days a product is ineligible after being featured. Stops the feed becoming repetitive.
    cooldown_days: int = 21
    #: Skip products with no stock. Promoting what nobody can buy annoys customers.
    exclude_out_of_stock: bool = True

    @classmethod
    def from_settings(cls, raw: dict[str, Any] | None) -> ScoringWeights:
        """Build from `org_settings.scoring_weights`, ignoring unknown or malformed keys.

        Config is client-editable, so bad input must degrade to the default rather than crash the
        daily job.
        """
        if not raw:
            return cls()

        defaults = cls()
        values: dict[str, Any] = {}
        for key in (
            "margin",
            "overstock",
            "slow_mover",
            "fast_mover",
            "holiday",
            "event",
            "theme_match",
            "recency_penalty",
        ):
            candidate = raw.get(key)
            if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
                values[key] = float(candidate)

        cooldown = raw.get("cooldown_days")
        if isinstance(cooldown, int) and not isinstance(cooldown, bool) and cooldown >= 0:
            values["cooldown_days"] = cooldown

        exclude = raw.get("exclude_out_of_stock")
        if isinstance(exclude, bool):
            values["exclude_out_of_stock"] = exclude

        return cls(**{**defaults.as_dict(), **values})

    def as_dict(self) -> dict[str, Any]:
        return {
            "margin": self.margin,
            "overstock": self.overstock,
            "slow_mover": self.slow_mover,
            "fast_mover": self.fast_mover,
            "holiday": self.holiday,
            "event": self.event,
            "theme_match": self.theme_match,
            "recency_penalty": self.recency_penalty,
            "cooldown_days": self.cooldown_days,
            "exclude_out_of_stock": self.exclude_out_of_stock,
        }


@dataclass(frozen=True, slots=True)
class HolidayContext:
    slug: str
    name: str
    observed_on: date
    categories: tuple[ProductCategory, ...]
    boost: float


@dataclass(frozen=True, slots=True)
class EventContext:
    title: str
    starts_at: date
    category: str | None


@dataclass(frozen=True, slots=True)
class ScoringContext:
    """Everything about the day being planned, resolved before scoring starts."""

    target_date: date
    focus_category: ProductCategory | None = None
    theme_label: str | None = None
    holidays: tuple[HolidayContext, ...] = ()
    events: tuple[EventContext, ...] = ()
    #: product_id → the last date it was auto-featured. Drives the cooldown.
    last_featured: dict[UUID, date] = field(default_factory=dict)
    #: Phase 6. Category value → a bounded multiplier learned from measured engagement, and the sentence
    #: that justifies it. Empty until enough posts have been measured, which is the normal state early on.
    category_factors: dict[str, float] = field(default_factory=dict)
    category_notes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Candidate:
    product_id: UUID
    sku: str
    name: str
    category: ProductCategory
    score: float
    components: dict[str, float]
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_id": str(self.product_id),
            "sku": self.sku,
            "name": self.name,
            "category": self.category.value,
            "score": round(self.score, 4),
            "components": {key: round(value, 4) for key, value in self.components.items()},
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class Exclusion:
    product_id: UUID
    sku: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"product_id": str(self.product_id), "sku": self.sku, "reason": self.reason}


@dataclass(frozen=True, slots=True)
class ScoringResult:
    candidates: list[Candidate]
    excluded: list[Exclusion]

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _margin_component(product: Product) -> tuple[float, str | None]:
    margin_pct = product.margin_pct
    if margin_pct is None:
        # Unknown cost is not zero margin — score it neutrally rather than burying the product.
        return 0.4, None
    normalized = _clamp(float(margin_pct) / float(MARGIN_SATURATION_PCT))
    reason = f"{margin_pct:.0f}% margin" if margin_pct >= 30 else None
    return normalized, reason


def _stock_component(signals: ProductSignals) -> tuple[float, str | None]:
    band = signals.stock_band
    if band is StockBand.OVERSTOCKED:
        return 1.0, f"overstocked ({signals.stock_on_hand} on hand)"
    if band is StockBand.HEALTHY:
        return 0.5, None
    if band is StockBand.LOW:
        # Deliberately low: driving demand for something about to run out is a bad trade.
        return 0.1, None
    return 0.3, None


def _velocity_components(signals: ProductSignals) -> tuple[float, float, str | None]:
    velocity = float(signals.velocity_per_day)
    normalized = _clamp(velocity / float(VELOCITY_SATURATION_PER_DAY))

    slow = 1.0 - normalized
    fast = normalized

    if signals.units_sold == 0:
        return slow, fast, "not selling — worth a push"
    if normalized >= 0.5:
        return slow, fast, f"selling well ({velocity:.1f}/day)"
    return slow, fast, None


def _holiday_component(product: Product, context: ScoringContext) -> tuple[float, str | None]:
    best = 0.0
    reason: str | None = None

    for holiday in context.holidays:
        days_away = (holiday.observed_on - context.target_date).days
        if days_away < 0 or days_away > HOLIDAY_LOOKAHEAD_DAYS:
            continue
        if product.category not in holiday.categories:
            continue

        # Nearer holidays matter more; a linear decay is enough and is easy to explain.
        proximity = 1.0 - (days_away / (HOLIDAY_LOOKAHEAD_DAYS + 1))
        strength = _clamp((holiday.boost - 1.0) / 1.0)
        contribution = proximity * max(strength, 0.2)

        if contribution > best:
            best = contribution
            when = (
                "today" if days_away == 0 else f"in {days_away} day{'s' if days_away > 1 else ''}"
            )
            reason = f"{holiday.name} {when}"

    return best, reason


def _event_component(product: Product, context: ScoringContext) -> tuple[float, str | None]:
    best = 0.0
    reason: str | None = None

    for event in context.events:
        days_away = (event.starts_at - context.target_date).days
        if days_away < 0 or days_away > EVENT_LOOKAHEAD_DAYS:
            continue

        hinted = EVENT_CATEGORY_HINTS.get((event.category or "").strip().lower(), ())
        if product.category not in hinted:
            continue

        proximity = 1.0 - (days_away / (EVENT_LOOKAHEAD_DAYS + 1))
        if proximity > best:
            best = proximity
            when = (
                "today" if days_away == 0 else f"in {days_away} day{'s' if days_away > 1 else ''}"
            )
            reason = f"{event.title} nearby {when}"

    return best, reason


def _recency_multiplier(
    product: Product, context: ScoringContext, weights: ScoringWeights
) -> tuple[float, str | None]:
    """How much to damp a product we featured recently.

    Inside the cooldown the product is excluded outright by the caller; this handles the tail beyond
    it, so a bottle featured five weeks ago still ranks slightly below one never featured.
    """
    last = context.last_featured.get(product.id)
    if last is None:
        return 1.0, None

    days_since = (context.target_date - last).days
    if days_since <= 0:
        return 0.0, "featured today"

    # Recovers smoothly over roughly three cooldown periods.
    horizon = max(weights.cooldown_days * 3, 1)
    recovery = _clamp(days_since / horizon)
    damping = 1.0 - (1.0 - recovery) * _clamp(weights.recency_penalty)
    return damping, f"last featured {days_since} days ago"


#: The hard ceiling on the learned nudge, enforced here as well as at derivation. Two places, because a
#: bad row in the database must not be able to run away with the ranking either.
OPTIMIZATION_BAND = (0.85, 1.15)


def _optimization_multiplier(product: Product, context: ScoringContext) -> tuple[float, str | None]:
    """The Phase 6 learned factor for this product's category, clamped into its band."""
    raw = context.category_factors.get(product.category.value)
    if raw is None:
        return 1.0, None

    factor = _clamp(float(raw), *OPTIMIZATION_BAND)
    if math.isclose(factor, 1.0, abs_tol=0.005):
        return 1.0, None

    direction = "better" if factor > 1 else "worse"
    percent = abs(factor - 1) * 100
    return (
        factor,
        f"{product.category.value} posts have performed {percent:.0f}% {direction} lately",
    )


def score_products(
    products: list[Product],
    signals: dict[UUID, ProductSignals],
    context: ScoringContext,
    weights: ScoringWeights | None = None,
) -> ScoringResult:
    """Rank products for a target date. Deterministic for a fixed input."""
    weights = weights or ScoringWeights()

    candidates: list[Candidate] = []
    excluded: list[Exclusion] = []

    for product in products:
        if not product.active:
            excluded.append(Exclusion(product.id, product.sku, "inactive"))
            continue

        product_signals = signals.get(product.id)
        if product_signals is None:
            excluded.append(Exclusion(product.id, product.sku, "no signals available"))
            continue

        if weights.exclude_out_of_stock and product_signals.stock_band is StockBand.OUT:
            excluded.append(Exclusion(product.id, product.sku, "out of stock"))
            continue

        last = context.last_featured.get(product.id)
        if last is not None and (context.target_date - last).days < weights.cooldown_days:
            excluded.append(
                Exclusion(
                    product.id,
                    product.sku,
                    f"featured {(context.target_date - last).days} days ago (cooldown "
                    f"{weights.cooldown_days}d)",
                )
            )
            continue

        reasons: list[str] = []

        margin, margin_reason = _margin_component(product)
        stock, stock_reason = _stock_component(product_signals)
        slow, fast, velocity_reason = _velocity_components(product_signals)
        holiday, holiday_reason = _holiday_component(product, context)
        event, event_reason = _event_component(product, context)

        theme_match = 0.0
        if context.focus_category is not None and product.category is context.focus_category:
            theme_match = 1.0
            if context.theme_label:
                reasons.append(f"matches {context.theme_label}")

        components = {
            "margin": margin * weights.margin,
            "overstock": stock * weights.overstock,
            "slow_mover": slow * weights.slow_mover,
            "fast_mover": fast * weights.fast_mover,
            "holiday": holiday * weights.holiday,
            "event": event * weights.event,
            "theme_match": theme_match * weights.theme_match,
        }

        multiplier, recency_reason = _recency_multiplier(product, context, weights)
        raw_score = sum(components.values())
        score = raw_score * multiplier
        components["recency_multiplier"] = multiplier

        # Phase 6: the learned nudge, applied last and only to a candidate that already survived every
        # exclusion above. It cannot resurrect an out-of-stock bottle or one inside its cooldown — those
        # products never reach this line (`PHASE-6`: optimization never overrides the hard rules).
        learned, learned_reason = _optimization_multiplier(product, context)
        if learned != 1.0:
            score *= learned
            components["optimization_multiplier"] = learned

        for reason in (margin_reason, stock_reason, velocity_reason, holiday_reason, event_reason):
            if reason:
                reasons.append(reason)
        if recency_reason and multiplier < 1.0:
            reasons.append(recency_reason)
        if learned_reason:
            reasons.append(learned_reason)

        candidates.append(
            Candidate(
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                category=product.category,
                score=score,
                components=components,
                reasons=tuple(reasons),
            )
        )

    # Sort by score, then by SKU so equal scores never shuffle between runs.
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.sku))
    return ScoringResult(candidates=candidates, excluded=excluded)


def build_rationale(candidate: Candidate, context: ScoringContext) -> str:
    """A plain-English explanation an operator can read at a glance.

    Example: "Fortaleza Blanco — 46% margin, overstocked (78 on hand), matches Tequila Tuesday,
    Cinco de Mayo in 5 days."
    """
    parts = list(candidate.reasons)
    if not parts:
        parts.append("highest overall score for the day")

    prefix = f"{candidate.name} — "
    return prefix + ", ".join(parts) + "."


def top_matching_theme(
    result: ScoringResult, focus_category: ProductCategory | None, minimum_score: float = 0.0
) -> Candidate | None:
    """Prefer the best candidate that fits the day's theme, falling back to the best overall.

    A themed day is a promise to the audience ("Tequila Tuesday"), so a slightly weaker tequila beats
    a stronger gin — but an empty tequila shelf should not mean no post at all.
    """
    if focus_category is not None:
        for candidate in result.candidates:
            if candidate.category is focus_category and candidate.score > minimum_score:
                return candidate
    return result.best


def normalized_score(candidate: Candidate, weights: ScoringWeights) -> float:
    """Score as a 0 to 1 fraction of the theoretical maximum, for display only."""
    ceiling = (
        weights.margin
        + weights.overstock
        + weights.slow_mover
        + weights.fast_mover
        + weights.holiday
        + weights.event
        + weights.theme_match
    )
    if ceiling <= 0:
        return 0.0
    return _clamp(candidate.score / ceiling)


def describe_weights(weights: ScoringWeights) -> str:
    """Human-readable weight summary, stored with a decision run so old runs stay explainable."""
    return ", ".join(
        f"{key}={value}"
        for key, value in weights.as_dict().items()
        if not isinstance(value, bool) and not math.isclose(float(value), 0.0)
    )
