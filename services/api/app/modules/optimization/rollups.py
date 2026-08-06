"""Aggregating measured posts into performance signals.

Pure functions over a list of observations — no database, no clock — for the same reason the scoring
engine is pure: this is what decides which themes and formats the system starts favouring, and it has
to be exhaustively testable.

The one rule that runs through all of it: **a small sample is not a signal.** Every row carries its
sample size, anything below the floor is marked unreliable, and the downstream adjustment step refuses
to act on it at all (`PHASE-6` gotchas).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.modules.optimization.models import RollupDimension

#: Posts needed behind an average before it is allowed to influence anything. Three is low, but it is
#: the difference between "one lucky post" and "a pattern"; the client can see the number either way.
MIN_SAMPLE = 3

#: Rolling windows the scheduled job computes. Short enough to react, long enough to mean something.
DEFAULT_WINDOW_DAYS = 90

CENTS = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Observation:
    """One measured post, already reduced to the dimensions worth aggregating.

    `posting_hour` is the hour **in the store's own timezone** — resolved by the caller, because 7pm
    local is the meaningful figure and UTC is not (CONVENTIONS.md § timezones).
    """

    engagement_rate: Decimal | None
    reach: int | None
    theme: str | None = None
    post_type: str | None = None
    engagement_type: str | None = None
    product_category: str | None = None
    posting_hour: int | None = None


@dataclass(frozen=True, slots=True)
class RollupRow:
    dimension: RollupDimension
    value: str
    sample_size: int
    avg_engagement_rate: Decimal | None
    avg_reach: int | None

    @property
    def reliable(self) -> bool:
        return self.sample_size >= MIN_SAMPLE

    def as_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension.value,
            "value": self.value,
            "label": label_for(self.dimension, self.value),
            "sample_size": self.sample_size,
            "avg_engagement_rate": (
                str(self.avg_engagement_rate) if self.avg_engagement_rate is not None else None
            ),
            "avg_reach": self.avg_reach,
            "reliable": self.reliable,
        }


def _dimension_values(observation: Observation) -> list[tuple[RollupDimension, str]]:
    pairs: list[tuple[RollupDimension, str]] = []
    if observation.theme:
        pairs.append((RollupDimension.THEME, observation.theme))
    if observation.post_type:
        pairs.append((RollupDimension.POST_TYPE, observation.post_type))
    if observation.engagement_type:
        pairs.append((RollupDimension.ENGAGEMENT_TYPE, observation.engagement_type))
    if observation.product_category:
        pairs.append((RollupDimension.PRODUCT_CATEGORY, observation.product_category))
    if observation.posting_hour is not None:
        pairs.append((RollupDimension.POSTING_HOUR, str(observation.posting_hour)))
    return pairs


def compute_rollups(observations: list[Observation]) -> list[RollupRow]:
    """Average engagement rate and reach per dimension value.

    A post with unknown reach contributes to the sample size but not to the averages: dropping it
    entirely would understate how much was posted, and treating unknown reach as zero would drag every
    average down with a number nobody measured.
    """
    buckets: dict[tuple[RollupDimension, str], list[Observation]] = {}
    for observation in observations:
        for key in _dimension_values(observation):
            buckets.setdefault(key, []).append(observation)

    rows: list[RollupRow] = []
    for (dimension, value), group in buckets.items():
        rates = [item.engagement_rate for item in group if item.engagement_rate is not None]
        reaches = [item.reach for item in group if item.reach is not None]
        rows.append(
            RollupRow(
                dimension=dimension,
                value=value,
                sample_size=len(group),
                avg_engagement_rate=(
                    (sum(rates, Decimal(0)) / len(rates)).quantize(CENTS) if rates else None
                ),
                avg_reach=int(sum(reaches) / len(reaches)) if reaches else None,
            )
        )

    rows.sort(key=lambda row: (row.dimension.value, -_rate(row), row.value))
    return rows


def _rate(row: RollupRow) -> float:
    return float(row.avg_engagement_rate) if row.avg_engagement_rate is not None else -1.0


def rows_for(rows: list[RollupRow], dimension: RollupDimension) -> list[RollupRow]:
    """Reliable rows for one dimension, best first. Unreliable rows are filtered out here so no
    caller has to remember to."""
    return sorted(
        (
            row
            for row in rows
            if row.dimension is dimension and row.reliable and row.avg_engagement_rate is not None
        ),
        key=lambda row: -_rate(row),
    )


def best_posting_hour(rows: list[RollupRow]) -> int | None:
    """The local hour with the best average engagement, or None if nothing has enough data."""
    ranked = rows_for(rows, RollupDimension.POSTING_HOUR)
    if not ranked:
        return None
    try:
        return int(ranked[0].value)
    except ValueError:
        return None


def format_hour(hour: int) -> str:
    """24h → the way a person says it. Rollup values are stored numerically and formatted at the edge."""
    if hour == 0:
        return "12am"
    if hour < 12:
        return f"{hour}am"
    if hour == 12:
        return "12pm"
    return f"{hour - 12}pm"


def label_for(dimension: RollupDimension, value: str) -> str:
    """A human-readable label for a stored dimension value."""
    if dimension is RollupDimension.POSTING_HOUR:
        try:
            return format_hour(int(value))
        except ValueError:
            return value
    return value.replace("_", " ")


def headline(rows: list[RollupRow], dimension: RollupDimension) -> str | None:
    """One plain sentence comparing the best performer in a dimension to the rest.

    Returns None rather than a sentence when there is not enough to compare — "carousels are winning"
    off two posts is the kind of claim that costs a client's trust when it reverses next month.
    """
    ranked = rows_for(rows, dimension)
    if len(ranked) < 2:
        return None

    best = ranked[0]
    others = ranked[1:]
    rates = [row.avg_engagement_rate for row in others if row.avg_engagement_rate is not None]
    if not rates or best.avg_engagement_rate is None:
        return None

    rest_average = (sum(rates, Decimal(0)) / len(rates)).quantize(CENTS)
    if rest_average <= 0:
        return None

    difference = ((best.avg_engagement_rate - rest_average) / rest_average * 100).quantize(
        Decimal(1)
    )
    if difference <= 0:
        return None

    return (
        f"{label_for(dimension, best.value)} averages {best.avg_engagement_rate}% engagement "
        f"versus {rest_average}% for everything else — about {difference}% better, "
        f"over {best.sample_size} posts."
    )


def window_bounds(today: date, *, days: int = DEFAULT_WINDOW_DAYS) -> tuple[date, date]:
    from datetime import timedelta

    return today - timedelta(days=days), today
