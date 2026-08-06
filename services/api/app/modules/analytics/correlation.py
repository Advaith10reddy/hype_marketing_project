"""Featured-product sales versus baseline.

`00-PROJECT-OVERVIEW.md` and `PHASE-5` are both blunt about this: we show **correlation, clearly
labelled as correlation**. We do not claim causal sales lift, because the data cannot support it and
overclaiming burns client trust the first time it fails to hold up.

What this can honestly say: "we featured Bottle X on Tuesday; its unit sales that week were 40% above
its previous four-week average." What it must never say: "our post generated $400 of sales."

So every result carries its own caveats — sample size, baseline length, and any confounder we can
actually detect (a holiday in the window, a price change) — and a `confidence` that is deliberately
conservative. A pure function, so the arithmetic is exactly testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

#: How far back the comparison baseline reaches. Four weeks smooths weekday effects without drifting
#: into a different season.
DEFAULT_BASELINE_DAYS = 28

#: How long after a post we attribute an effect. Beyond a week, too much else has happened.
DEFAULT_WINDOW_DAYS = 7

#: Below this many baseline units, percentages are noise dressed as insight.
MIN_BASELINE_UNITS = 5


class Confidence(StrEnum):
    """How much weight a reader should give the number. Never "high" — see the module docstring."""

    NONE = "none"
    LOW = "low"
    MODERATE = "moderate"


@dataclass(frozen=True, slots=True)
class SalesPoint:
    day: date
    units: int
    revenue: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class CorrelationResult:
    product_id: str
    product_name: str
    posted_on: date
    window_days: int
    baseline_days: int
    window_units: int
    baseline_units_total: int
    baseline_daily_average: Decimal
    expected_units: Decimal
    difference_units: Decimal
    change_percent: Decimal | None
    confidence: Confidence
    caveats: tuple[str, ...] = field(default_factory=tuple)

    @property
    def direction(self) -> str:
        if self.change_percent is None:
            return "unknown"
        if self.change_percent > 5:
            return "higher"
        if self.change_percent < -5:
            return "lower"
        return "flat"

    def as_dict(self) -> dict[str, object]:
        return {
            "product_id": self.product_id,
            "product_name": self.product_name,
            "posted_on": self.posted_on.isoformat(),
            "window_days": self.window_days,
            "baseline_days": self.baseline_days,
            "window_units": self.window_units,
            "baseline_units_total": self.baseline_units_total,
            "baseline_daily_average": str(self.baseline_daily_average),
            "expected_units": str(self.expected_units),
            "difference_units": str(self.difference_units),
            "change_percent": str(self.change_percent) if self.change_percent is not None else None,
            "direction": self.direction,
            "confidence": self.confidence.value,
            "caveats": list(self.caveats),
            # Repeated in the payload so no consumer can render the number without the framing.
            "interpretation": (
                "This is a correlation, not proof of causation. It compares sales after the post with "
                "the product's own recent average; other factors (weather, in-store placement, price, "
                "holidays) are not controlled for."
            ),
        }


def compute_correlation(
    *,
    product_id: str,
    product_name: str,
    posted_on: date,
    sales: list[SalesPoint],
    window_days: int = DEFAULT_WINDOW_DAYS,
    baseline_days: int = DEFAULT_BASELINE_DAYS,
    holidays_in_window: tuple[str, ...] = (),
) -> CorrelationResult:
    """Compare the days after a post with the product's own prior average.

    The product is its own control, which is the least-bad option available: a different bottle is not
    comparable, and there is no holdout group in a single store.
    """
    window_end = posted_on + timedelta(days=window_days)
    baseline_start = posted_on - timedelta(days=baseline_days)

    window_units = sum(point.units for point in sales if posted_on <= point.day < window_end)
    baseline_points = [point for point in sales if baseline_start <= point.day < posted_on]
    baseline_units = sum(point.units for point in baseline_points)

    baseline_daily = (
        (Decimal(baseline_units) / Decimal(baseline_days)).quantize(Decimal("0.001"))
        if baseline_days > 0
        else Decimal(0)
    )
    expected = (baseline_daily * Decimal(window_days)).quantize(Decimal("0.01"))
    difference = (Decimal(window_units) - expected).quantize(Decimal("0.01"))

    change_percent: Decimal | None = None
    if expected > 0:
        change_percent = ((difference / expected) * Decimal(100)).quantize(Decimal("0.1"))

    caveats: list[str] = []
    confidence = Confidence.MODERATE

    if baseline_units < MIN_BASELINE_UNITS:
        confidence = Confidence.NONE
        caveats.append(
            f"Only {baseline_units} units sold in the {baseline_days}-day baseline — too few for a "
            "percentage to mean anything."
        )
    elif baseline_units < MIN_BASELINE_UNITS * 4:
        confidence = Confidence.LOW
        caveats.append(
            f"A small baseline ({baseline_units} units), so this figure will move a lot week to week."
        )

    if not baseline_points:
        confidence = Confidence.NONE
        caveats.append("No sales history before this post, so there is nothing to compare against.")

    if holidays_in_window:
        # A holiday in the window is the most common confounder and the easiest to detect.
        confidence = Confidence.LOW if confidence is Confidence.MODERATE else confidence
        caveats.append(
            "The window overlaps "
            + ", ".join(holidays_in_window)
            + ", which affects sales independently of any post."
        )

    if window_days < 3:
        caveats.append("A very short window; single busy days dominate the result.")

    return CorrelationResult(
        product_id=product_id,
        product_name=product_name,
        posted_on=posted_on,
        window_days=window_days,
        baseline_days=baseline_days,
        window_units=window_units,
        baseline_units_total=baseline_units,
        baseline_daily_average=baseline_daily,
        expected_units=expected,
        difference_units=difference,
        change_percent=change_percent,
        confidence=confidence,
        caveats=tuple(caveats),
    )


def summarise(result: CorrelationResult) -> str:
    """One plain-English sentence a client can read without a statistics background."""
    if result.confidence is Confidence.NONE:
        return f"{result.product_name}: not enough sales history to compare meaningfully after this post."

    if result.change_percent is None:
        return f"{result.product_name}: {result.window_units} units sold in the week after posting."

    direction = "above" if result.change_percent >= 0 else "below"
    return (
        f"{result.product_name}: {result.window_units} units in the {result.window_days} days after "
        f"posting, {abs(result.change_percent)}% {direction} its own {result.baseline_days}-day "
        "average. Correlation only."
    )
