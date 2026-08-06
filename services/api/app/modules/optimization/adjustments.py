"""Turning observations into bounded, explainable nudges.

This is the file where measurement becomes behaviour, so it is the file with the most rules:

1. **Bounded.** Every factor is clamped into a narrow band. Optimization may tilt a decision; it may
   never dominate one. A runaway feedback loop in a system that promotes alcohol to real customers is
   not a theoretical concern.
2. **Damped.** A dimension value performing 40% above average does not get a 40% boost — the lift is
   halved before it becomes a factor, because engagement rate on a handful of posts is noisy.
3. **Explainable.** Every adjustment carries the sentence that produced it, with the sample size in it.
4. **Honest about what it can act on.** Themes are fixed to days of the week, so "Tequila Tuesday
   performs well" cannot bias anything — you cannot hold Tuesday on a Wednesday. It is reported, not
   acted on. Inventing a mechanism just to look clever would be worse than the gap.

None of this touches the hard rules. Compliance, the product cooldown, the out-of-stock exclusion, and
human approval all sit outside the factor entirely — see `scoring.score_products`, where the factor is
applied only to candidates that already survived every exclusion.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.modules.optimization.models import RollupDimension
from app.modules.optimization.rollups import MIN_SAMPLE, RollupRow, label_for, rows_for

#: The hard band. ±15% is enough to break a near-tie between two bottles and not enough to override a
#: strong commercial signal like a full shelf of an expiring high-margin line.
MIN_FACTOR = Decimal("0.85")
MAX_FACTOR = Decimal("1.15")

#: How much of an observed lift becomes a factor. Half, because these averages move around.
SENSITIVITY = Decimal("0.5")

#: Factors this close to 1.0 are noise dressed up as insight, so they are dropped rather than shown.
NOISE_THRESHOLD = Decimal("0.02")

#: Dimensions that may influence a decision automatically. `theme` is deliberately absent.
ACTIONABLE = (
    RollupDimension.PRODUCT_CATEGORY,
    RollupDimension.POST_TYPE,
    RollupDimension.ENGAGEMENT_TYPE,
)

THOUSANDTHS = Decimal("0.001")


@dataclass(frozen=True, slots=True)
class Adjustment:
    dimension: RollupDimension
    value: str
    factor: Decimal
    reason: str
    sample_size: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension.value,
            "value": self.value,
            "label": label_for(self.dimension, self.value),
            "factor": str(self.factor),
            "percent": f"{(self.factor - 1) * 100:+.1f}%",
            "reason": self.reason,
            "sample_size": self.sample_size,
        }


def _clamp(value: Decimal) -> Decimal:
    return max(MIN_FACTOR, min(MAX_FACTOR, value))


def derive_adjustments(rows: list[RollupRow]) -> list[Adjustment]:
    """Compare each dimension value against the average across its own dimension.

    Comparing within a dimension is what makes this fair: whisky posts and carousel posts are not
    competing with each other, and a store whose whole feed does 2% engagement should not have every
    category marked down against some absolute benchmark.
    """
    adjustments: list[Adjustment] = []

    for dimension in ACTIONABLE:
        ranked = rows_for(rows, dimension)
        # Two values are needed for a comparison to mean anything, and every one of them has to clear
        # the sample floor — `rows_for` has already dropped the ones that do not.
        if len(ranked) < 2:
            continue

        rates = [row.avg_engagement_rate for row in ranked if row.avg_engagement_rate is not None]
        average = sum(rates, Decimal(0)) / len(rates)
        if average <= 0:
            continue

        for row in ranked:
            if row.avg_engagement_rate is None:
                continue
            relative = (row.avg_engagement_rate - average) / average
            factor = _clamp(1 + relative * SENSITIVITY).quantize(THOUSANDTHS)
            if abs(factor - 1) < NOISE_THRESHOLD:
                continue

            direction = "above" if relative > 0 else "below"
            adjustments.append(
                Adjustment(
                    dimension=dimension,
                    value=row.value,
                    factor=factor,
                    reason=(
                        f"{label_for(dimension, row.value)} averages {row.avg_engagement_rate}% "
                        f"engagement across {row.sample_size} posts, {direction} the "
                        f"{average.quantize(Decimal('0.01'))}% average for all "
                        f"{dimension.value.replace('_', ' ')}s. Adjusted by "
                        f"{(factor - 1) * 100:+.1f}% (capped at ±15%)."
                    ),
                    sample_size=row.sample_size,
                )
            )

    return adjustments


def category_factors(adjustments: list[Adjustment]) -> dict[str, float]:
    """The product-category factors, in the shape the scoring engine takes."""
    return {
        adjustment.value: float(adjustment.factor)
        for adjustment in adjustments
        if adjustment.dimension is RollupDimension.PRODUCT_CATEGORY
    }


def category_notes(adjustments: list[Adjustment]) -> dict[str, str]:
    return {
        adjustment.value: adjustment.reason
        for adjustment in adjustments
        if adjustment.dimension is RollupDimension.PRODUCT_CATEGORY
    }


def preferred_value(adjustments: list[Adjustment], dimension: RollupDimension) -> str | None:
    """The best-performing value in a dimension, if one is clearly ahead.

    Used for post type and engagement mechanic, where the answer is a choice rather than a weight — you
    pick one format per post, so a multiplier would be meaningless.
    """
    candidates = [
        adjustment
        for adjustment in adjustments
        if adjustment.dimension is dimension and adjustment.factor > 1
    ]
    if not candidates:
        return None
    best = max(candidates, key=lambda adjustment: adjustment.factor)
    return best.value


def explain(adjustments: list[Adjustment]) -> list[str]:
    return [adjustment.reason for adjustment in adjustments]


def sample_floor_note() -> str:
    return (
        f"Only dimensions with at least {MIN_SAMPLE} measured posts are used, and every adjustment is "
        "capped at ±15%. Themes are reported but never adjusted automatically: a themed day is fixed "
        "to its weekday, so there is nothing to bias."
    )
