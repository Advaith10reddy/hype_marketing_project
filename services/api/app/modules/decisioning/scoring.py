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
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.modules.catalog.models import Product, ProductCategory
from app.modules.catalog.taxonomy import MARKETABLE_PRODUCT_CATEGORIES
from app.modules.decisioning.enums import CampaignGoal
from app.modules.ingestion.metrics import ProductSignals, StockBand

#: Margin percentage treated as "excellent". Above this the margin signal saturates.
MARGIN_SATURATION_PCT = Decimal(50)

#: Units/day treated as "flying off the shelf" when normalising velocity.
VELOCITY_SATURATION_PER_DAY = Decimal(2)

#: How far ahead a holiday still counts, and how sharply its influence decays.
HOLIDAY_LOOKAHEAD_DAYS = 10
EVENT_LOOKAHEAD_DAYS = 3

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
    #: Expected profit combines unit profit with evidence that the product can convert.
    gross_profit: float = 1.2
    #: Rising demand is useful, but deliberately weaker than stock, profit, and holiday fit.
    sales_trend: float = 0.5
    #: A bounded rescue signal for products with reliable evidence of no recent sales.
    dormancy: float = 0.4
    new_arrival: float = 0.2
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
            "gross_profit",
            "sales_trend",
            "dormancy",
            "new_arrival",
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
            "gross_profit": self.gross_profit,
            "sales_trend": self.sales_trend,
            "dormancy": self.dormancy,
            "new_arrival": self.new_arrival,
            "holiday": self.holiday,
            "event": self.event,
            "theme_match": self.theme_match,
            "recency_penalty": self.recency_penalty,
            "cooldown_days": self.cooldown_days,
            "exclude_out_of_stock": self.exclude_out_of_stock,
        }

    def for_goal(self, goal: CampaignGoal) -> ScoringWeights:
        """Apply a transparent strategy profile without discarding store-level configuration."""
        if goal is CampaignGoal.AUTO:
            return self
        profiles: dict[CampaignGoal, dict[str, float]] = {
            CampaignGoal.MAXIMIZE_PROFIT: {
                "margin": 1.5,
                "gross_profit": 2.0,
                "overstock": 0.5,
                "slow_mover": 0.2,
                "fast_mover": 1.0,
                "sales_trend": 0.9,
                "dormancy": 0.1,
            },
            CampaignGoal.MOVE_OVERSTOCK: {
                "margin": 0.6,
                "gross_profit": 0.7,
                "overstock": 2.4,
                "slow_mover": 1.2,
                "fast_mover": 0.2,
                "dormancy": 0.8,
            },
            CampaignGoal.REVIVE_SLOW_SELLERS: {
                "margin": 0.5,
                "gross_profit": 0.4,
                "overstock": 1.5,
                "slow_mover": 2.3,
                "fast_mover": 0.0,
                "sales_trend": 0.1,
                "dormancy": 1.8,
            },
            CampaignGoal.PROMOTE_FAST_SELLERS: {
                "margin": 0.8,
                "gross_profit": 1.4,
                "overstock": 0.4,
                "slow_mover": 0.0,
                "fast_mover": 2.0,
                "sales_trend": 1.3,
                "dormancy": 0.0,
            },
            CampaignGoal.HOLIDAY_CAMPAIGN: {
                "holiday": 2.8,
                "event": 1.0,
                "theme_match": 1.6,
                "gross_profit": 1.0,
            },
            CampaignGoal.NEW_ARRIVAL: {
                "new_arrival": 2.8,
                "margin": 0.8,
                "gross_profit": 0.8,
                "overstock": 0.2,
                "slow_mover": 0.0,
                "fast_mover": 0.0,
                "dormancy": 0.0,
            },
        }
        values = self.as_dict()
        values.update(profiles[goal])
        return ScoringWeights(**values)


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
    # Legacy provider label retained for old decision-run fixtures; production events use the direct
    # affinities produced by the hard-gated event assessment.
    category: str | None = None
    category_affinities: tuple[tuple[ProductCategory, float], ...] = ()
    event_id: UUID | None = None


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
    confidence: str = "low"
    confidence_score: float = 0.0
    metrics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_id": str(self.product_id),
            "sku": self.sku,
            "name": self.name,
            "category": self.category.value,
            "score": round(self.score, 4),
            "components": {key: round(value, 4) for key, value in self.components.items()},
            "reasons": list(self.reasons),
            "confidence": self.confidence,
            "confidence_score": round(self.confidence_score, 3),
            "metrics": self.metrics,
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


@dataclass(frozen=True, slots=True)
class CategoryOpportunity:
    category: ProductCategory
    score: float
    candidate_count: int
    confidence: str
    confidence_score: float
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "score": round(self.score, 4),
            "candidate_count": self.candidate_count,
            "confidence": self.confidence,
            "confidence_score": round(self.confidence_score, 3),
            "reasons": list(self.reasons),
        }


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _is_marketing_eligible(product: Product) -> bool:
    if product.category not in MARKETABLE_PRODUCT_CATEGORIES:
        return False
    attributes = product.attributes or {}
    explicit = attributes.get("marketing_eligible")
    if isinstance(explicit, bool):
        return explicit
    # Manually created catalogue products do not carry POS classification metadata. Their explicit
    # canonical family is sufficient; imported products always receive the boolean above.
    return True


def _category_relative_values(
    products: list[Product],
    signals: dict[UUID, ProductSignals],
    value_for: Any,
    fallback_for: Any,
) -> dict[UUID, float]:
    """Percentile-normalise commercial values within category.

    A beer case and a whiskey bottle should not be judged against the same raw units-per-day threshold.
    When a category has only one value (or every value ties), an absolute fallback keeps the signal useful.
    """
    grouped: dict[ProductCategory, list[tuple[Product, float]]] = {}
    for product in products:
        signal = signals.get(product.id)
        if signal is None:
            continue
        grouped.setdefault(product.category, []).append(
            (product, float(value_for(product, signal)))
        )

    relative: dict[UUID, float] = {}
    for entries in grouped.values():
        ordered_values = sorted(value for _product, value in entries)
        low, high = ordered_values[0], ordered_values[-1]
        for product, value in entries:
            if len(entries) == 1 or math.isclose(low, high):
                relative[product.id] = _clamp(float(fallback_for(product, signals[product.id])))
                continue
            below = sum(1 for candidate in ordered_values if candidate < value)
            equal = sum(1 for candidate in ordered_values if math.isclose(candidate, value))
            rank = (below + max(equal - 1, 0) / 2) / (len(entries) - 1)
            relative[product.id] = _clamp(rank)
    return relative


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


def _velocity_components(
    signals: ProductSignals, relative_velocity: float | None = None
) -> tuple[float, float, str | None]:
    velocity = float(signals.velocity_per_day)
    normalized = (
        relative_velocity
        if relative_velocity is not None
        else _clamp(velocity / float(VELOCITY_SATURATION_PER_DAY))
    )

    slow = 1.0 - normalized
    fast = normalized

    if signals.units_sold == 0:
        return slow, fast, "not selling — worth a push"
    if normalized >= 0.5:
        return slow, fast, f"selling well ({velocity:.1f}/day)"
    return slow, fast, None


def _unit_margin(product: Product) -> Decimal | None:
    if product.cost is None or product.price is None:
        return None
    return max(Decimal(0), product.price - product.cost)


def _gross_profit_component(
    product: Product, relative_margin_dollars: float, demand_strength: float
) -> tuple[float, str | None]:
    margin_dollars = _unit_margin(product)
    if margin_dollars is None:
        return 0.25, None
    # Conversion evidence matters: a huge unit margin on an unsellable bottle is not expected profit.
    value = relative_margin_dollars * (0.3 + 0.7 * demand_strength)
    reason = f"${margin_dollars:.2f} unit profit" if relative_margin_dollars >= 0.65 else None
    return _clamp(value), reason


def _trend_component(signals: ProductSignals) -> tuple[float, str | None]:
    trend = float(signals.trend)
    if trend > 0.2:
        return trend, "sales are accelerating"
    return max(0.0, trend), None


def _dormancy_component(signals: ProductSignals) -> tuple[float, str | None]:
    if (
        signals.stock_on_hand is None
        or signals.stock_on_hand <= 0
        or not signals.sales_period_count
    ):
        return 0.0, None
    precision = signals.last_sale_precision_days
    days = signals.days_since_last_sale
    if precision is not None and precision <= 7 and days is not None:
        strength = _clamp(days / 90)
        if days >= 14:
            return strength, f"no recorded sale for {days} days"
        return strength, None
    if signals.units_sold == 0:
        # A broad aggregate can establish that nothing sold in its window, but not an exact last-sale day.
        return _clamp(signals.history_days / 90), "no sales in the available reporting window"
    return 0.0, None


def _new_arrival_component(product: Product, target_date: date) -> tuple[float, str | None]:
    created_at = getattr(product, "created_at", None)
    if not isinstance(created_at, datetime):
        return 0.0, None
    created_date = (
        created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at
    ).date()
    age_days = (target_date - created_date).days
    if age_days < 0 or age_days > 60:
        return 0.0, None
    strength = 1.0 - (age_days / 61)
    return strength, f"new arrival ({age_days} days in catalogue)"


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

        affinities = dict(event.category_affinities)
        # Backwards compatibility for old stored/manual contexts. The production database query only
        # admits approved events, which always carry direct affinities.
        if not affinities:
            affinities = dict.fromkeys(
                EVENT_CATEGORY_HINTS.get((event.category or "").strip().lower(), ()), 1.0
            )
        affinity = _clamp(float(affinities.get(product.category, 0.0)))
        if affinity <= 0:
            continue

        proximity = 1.0 - (days_away / (EVENT_LOOKAHEAD_DAYS + 1))
        contribution = proximity * affinity
        if contribution > best:
            best = contribution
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
    if days_since < 0:
        return 1.0, None
    if days_since == 0:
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
    campaign_goal: CampaignGoal = CampaignGoal.AUTO,
) -> ScoringResult:
    """Rank products for a target date. Deterministic for a fixed input."""
    weights = (weights or ScoringWeights()).for_goal(campaign_goal)

    normalization_products = [
        product
        for product in products
        if product.active
        and _is_marketing_eligible(product)
        and product.id in signals
        and signals[product.id].stock_band is not StockBand.OUT
    ]
    relative_velocity = _category_relative_values(
        normalization_products,
        signals,
        lambda _product, signal: signal.velocity_per_day,
        lambda _product, signal: (
            float(signal.velocity_per_day) / float(VELOCITY_SATURATION_PER_DAY)
        ),
    )
    relative_margin_dollars = _category_relative_values(
        normalization_products,
        signals,
        lambda product, _signal: _unit_margin(product) or Decimal(0),
        lambda product, _signal: float((_unit_margin(product) or Decimal("12")) / Decimal(30)),
    )

    candidates: list[Candidate] = []
    excluded: list[Exclusion] = []

    for product in products:
        if not product.active:
            excluded.append(Exclusion(product.id, product.sku, "inactive"))
            continue

        if not _is_marketing_eligible(product):
            excluded.append(
                Exclusion(product.id, product.sku, "not eligible for alcohol marketing")
            )
            continue

        product_signals = signals.get(product.id)
        if product_signals is None:
            excluded.append(Exclusion(product.id, product.sku, "no signals available"))
            continue

        if weights.exclude_out_of_stock and product_signals.stock_band is StockBand.OUT:
            excluded.append(Exclusion(product.id, product.sku, "out of stock"))
            continue

        last = context.last_featured.get(product.id)
        days_since = (context.target_date - last).days if last is not None else None
        if days_since is not None and abs(days_since) < weights.cooldown_days:
            day_word = "day" if abs(days_since) == 1 else "days"
            timing = (
                f"featured {days_since} {day_word} ago"
                if days_since >= 0
                else f"reserved in {abs(days_since)} {day_word}"
            )
            excluded.append(
                Exclusion(
                    product.id,
                    product.sku,
                    f"{timing} (cooldown {weights.cooldown_days}d)",
                )
            )
            continue

        reasons: list[str] = []

        margin, margin_reason = _margin_component(product)
        stock, stock_reason = _stock_component(product_signals)
        slow, fast, velocity_reason = _velocity_components(
            product_signals, relative_velocity.get(product.id)
        )
        gross_profit, gross_profit_reason = _gross_profit_component(
            product,
            relative_margin_dollars.get(product.id, 0.4),
            fast,
        )
        trend, trend_reason = _trend_component(product_signals)
        dormancy, dormancy_reason = _dormancy_component(product_signals)
        new_arrival, new_arrival_reason = _new_arrival_component(product, context.target_date)
        holiday, holiday_reason = _holiday_component(product, context)
        event, event_reason = _event_component(product, context)

        theme_match = 0.0
        if (
            context.focus_category is not None
            and context.theme_label
            and product.category is context.focus_category
        ):
            theme_match = 1.0
            reasons.append(f"matches {context.theme_label}")

        components = {
            "margin": margin * weights.margin,
            "overstock": stock * weights.overstock,
            "slow_mover": slow * weights.slow_mover,
            "fast_mover": fast * weights.fast_mover,
            "gross_profit": gross_profit * weights.gross_profit,
            "sales_trend": trend * weights.sales_trend,
            "dormancy": dormancy * weights.dormancy,
            "new_arrival": new_arrival * weights.new_arrival,
            "holiday": holiday * weights.holiday,
            "event": event * weights.event,
            "theme_match": theme_match * weights.theme_match,
        }

        multiplier, recency_reason = _recency_multiplier(product, context, weights)
        raw_score = sum(components.values())
        score = raw_score * multiplier
        components["recency_multiplier"] = multiplier

        availability_multiplier = 0.55 if product_signals.stock_band is StockBand.LOW else 1.0
        score *= availability_multiplier
        components["availability_multiplier"] = availability_multiplier

        # Phase 6: the learned nudge, applied last and only to a candidate that already survived every
        # exclusion above. It cannot resurrect an out-of-stock bottle or one inside its cooldown — those
        # products never reach this line (`PHASE-6`: optimization never overrides the hard rules).
        learned, learned_reason = _optimization_multiplier(product, context)
        if learned != 1.0:
            score *= learned
            components["optimization_multiplier"] = learned

        confidence_multiplier = 0.8 + (0.2 * product_signals.confidence_score)
        score *= confidence_multiplier
        components["confidence_multiplier"] = confidence_multiplier

        for reason in (
            margin_reason,
            gross_profit_reason,
            stock_reason,
            velocity_reason,
            trend_reason,
            dormancy_reason,
            new_arrival_reason,
            holiday_reason,
            event_reason,
        ):
            if reason:
                reasons.append(reason)
        if recency_reason and multiplier < 1.0:
            reasons.append(recency_reason)
        if learned_reason:
            reasons.append(learned_reason)
        if product_signals.stock_band is StockBand.LOW:
            reasons.append(f"low stock ({product_signals.stock_on_hand} on hand) limits demand")

        last_sale = product_signals.last_positive_sale_at
        margin_dollars = _unit_margin(product)
        metrics: dict[str, Any] = {
            "stock_on_hand": product_signals.stock_on_hand,
            "stock_band": product_signals.stock_band.value,
            "units_sold_7d": product_signals.units_sold_7d,
            "units_sold_14d": product_signals.units_sold_14d,
            "units_sold_30d": product_signals.units_sold_30d,
            "units_sold_90d": product_signals.units_sold_90d,
            "velocity_per_day": str(product_signals.velocity_per_day),
            "trend": str(product_signals.trend),
            "days_of_cover": (
                str(product_signals.days_of_cover)
                if product_signals.days_of_cover is not None
                else None
            ),
            "margin_pct": str(product.margin_pct) if product.margin_pct is not None else None,
            "unit_margin": str(margin_dollars) if margin_dollars is not None else None,
            "last_positive_sale_at": last_sale.isoformat() if last_sale is not None else None,
            "last_sale_precision_days": product_signals.last_sale_precision_days,
            "history_days": product_signals.history_days,
        }

        candidates.append(
            Candidate(
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                category=product.category,
                score=score,
                components=components,
                reasons=tuple(reasons),
                confidence=product_signals.confidence,
                confidence_score=product_signals.confidence_score,
                metrics=metrics,
            )
        )

    # Sort by score, then by SKU so equal scores never shuffle between runs.
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.sku))
    return ScoringResult(candidates=candidates, excluded=excluded)


_COMPONENT_LABELS = {
    "gross_profit": "expected gross-profit opportunity",
    "holiday": "holiday relevance",
    "overstock": "inventory pressure",
    "slow_mover": "slow-moving stock opportunity",
    "fast_mover": "proven sales demand",
    "sales_trend": "recent sales momentum",
    "dormancy": "dormant inventory opportunity",
    "margin": "margin percentage",
    "event": "nearby event relevance",
    "theme_match": "store theme fit",
    "new_arrival": "new-arrival opportunity",
}


def rank_category_opportunities(result: ScoringResult) -> list[CategoryOpportunity]:
    """Choose a category from its best commercial opportunities, not from catalogue size."""
    grouped: dict[ProductCategory, list[Candidate]] = {}
    for candidate in result.candidates:
        grouped.setdefault(candidate.category, []).append(candidate)

    opportunities: list[CategoryOpportunity] = []
    for category, candidates in grouped.items():
        top = candidates[: min(3, len(candidates))]
        score = sum(candidate.score for candidate in top) / len(top)
        confidence_score = sum(candidate.confidence_score for candidate in top) / len(top)
        confidence = (
            "high" if confidence_score >= 0.75 else "medium" if confidence_score >= 0.45 else "low"
        )
        component_totals: dict[str, float] = {}
        for candidate in top:
            for key, value in candidate.components.items():
                if key.endswith("_multiplier"):
                    continue
                component_totals[key] = component_totals.get(key, 0.0) + value
        strongest = sorted(component_totals.items(), key=lambda item: (-item[1], item[0]))
        reasons = tuple(
            _COMPONENT_LABELS[key]
            for key, value in strongest
            if value > 0 and key in _COMPONENT_LABELS
        )[:3]
        opportunities.append(
            CategoryOpportunity(
                category=category,
                score=score,
                candidate_count=len(candidates),
                confidence=confidence,
                confidence_score=confidence_score,
                reasons=reasons or ("best available products for the selected strategy",),
            )
        )

    opportunities.sort(key=lambda item: (-item.score, item.category.value))
    return opportunities


def select_commercial_candidate(
    result: ScoringResult, requested_category: ProductCategory | None = None
) -> tuple[Candidate | None, list[CategoryOpportunity]]:
    opportunities = rank_category_opportunities(result)
    selected_category = requested_category or (opportunities[0].category if opportunities else None)
    if selected_category is None:
        return None, opportunities
    chosen = next(
        (candidate for candidate in result.candidates if candidate.category is selected_category),
        None,
    )
    return chosen, opportunities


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
