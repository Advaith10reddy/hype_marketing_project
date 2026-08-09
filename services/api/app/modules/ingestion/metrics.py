"""Derived signals over the raw ingested data.

These are the functions the Phase 2 decision engine will reuse to score bottles, so they live here as
plain service functions rather than being buried in an endpoint. Everything is org-scoped and takes an
explicit "as of" time so a scoring run is reproducible.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ingestion.models import InventorySnapshot, SalesRecord

#: Default window for "recent" sales. Four weeks smooths weekday effects without going stale.
DEFAULT_SALES_WINDOW_DAYS = 28

#: Units/day boundaries for mover classification. Deliberately conservative — a single liquor store
#: sells most SKUs in ones and twos. Phase 2 makes these org-tunable via `org_settings.scoring_weights`.
FAST_MOVER_PER_DAY = Decimal("1.0")
STEADY_MOVER_PER_DAY = Decimal("0.25")

#: Stock band boundaries, in units.
LOW_STOCK_UNITS = 6
#: Days of cover beyond which stock is "overstocked" — the strongest signal that a bottle needs a push.
OVERSTOCK_DAYS_OF_COVER = 90


class MoverClass(StrEnum):
    FAST = "fast"
    STEADY = "steady"
    SLOW = "slow"
    DEAD = "dead"


class StockBand(StrEnum):
    OUT = "out"
    LOW = "low"
    HEALTHY = "healthy"
    OVERSTOCKED = "overstocked"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ProductSignals:
    """Everything the scoring engine needs to know about how a bottle is behaving."""

    product_id: uuid.UUID
    stock_on_hand: int | None
    stock_captured_at: datetime | None
    units_sold: int
    revenue: Decimal
    window_days: int
    units_sold_previous_window: int = 0
    units_sold_7d: int = 0
    units_sold_14d: int = 0
    units_sold_30d: int = 0
    units_sold_90d: int = 0
    last_positive_sale_at: datetime | None = None
    last_sale_precision_days: int | None = None
    history_days: int = 0
    sales_period_count: int = 0
    as_of: datetime | None = None

    @property
    def velocity_per_day(self) -> Decimal:
        if self.window_days <= 0:
            return Decimal(0)
        return (Decimal(self.units_sold) / Decimal(self.window_days)).quantize(Decimal("0.001"))

    @property
    def mover_class(self) -> MoverClass:
        velocity = self.velocity_per_day
        if velocity >= FAST_MOVER_PER_DAY:
            return MoverClass.FAST
        if velocity >= STEADY_MOVER_PER_DAY:
            return MoverClass.STEADY
        if self.units_sold > 0:
            return MoverClass.SLOW
        return MoverClass.DEAD

    @property
    def trend(self) -> Decimal:
        """Change against the preceding equal-length window, clamped to -1..1.

        A value of ``1`` means demand appeared or doubled, ``-1`` means it disappeared, and ``0``
        means it is flat or there is not enough evidence yet.
        """
        current = Decimal(self.units_sold)
        previous = Decimal(self.units_sold_previous_window)
        scale = max(current, previous)
        if scale <= 0:
            return Decimal(0)
        return max(Decimal(-1), min(Decimal(1), (current - previous) / scale)).quantize(
            Decimal("0.001")
        )

    @property
    def days_since_last_sale(self) -> int | None:
        if self.last_positive_sale_at is None or self.as_of is None:
            return None
        return max(0, int((self.as_of - self.last_positive_sale_at).total_seconds() // 86_400))

    @property
    def confidence_score(self) -> float:
        """How trustworthy the signal is as history accumulates.

        Long aggregate reports are useful baselines but cannot identify an exact last-sale day. Daily
        and weekly uploads steadily move the score towards one without changing the storage model.
        """
        score = 0.25 if self.stock_on_hand is not None else 0.0
        if self.sales_period_count:
            score += 0.15
            score += min(self.history_days / 28, 1.0) * 0.25
            precision = self.last_sale_precision_days
            if precision is not None and precision <= 2:
                score += 0.35
            elif precision is not None and precision <= 7:
                score += 0.28
            elif precision is not None and precision <= 31:
                score += 0.15
            else:
                score += 0.05
        return round(min(score, 1.0), 3)

    @property
    def confidence(self) -> str:
        score = self.confidence_score
        if score >= 0.75:
            return "high"
        if score >= 0.45:
            return "medium"
        return "low"

    @property
    def days_of_cover(self) -> Decimal | None:
        """How long current stock lasts at the current rate. `None` when nothing is selling —
        that is 'infinite', and pretending otherwise would put dead stock top of every ranking."""
        if self.stock_on_hand is None:
            return None
        velocity = self.velocity_per_day
        if velocity <= 0:
            return None
        return (Decimal(self.stock_on_hand) / velocity).quantize(Decimal("0.1"))

    @property
    def stock_band(self) -> StockBand:
        if self.stock_on_hand is None:
            return StockBand.UNKNOWN
        if self.stock_on_hand <= 0:
            return StockBand.OUT
        if self.stock_on_hand < LOW_STOCK_UNITS:
            return StockBand.LOW
        cover = self.days_of_cover
        if cover is not None and cover >= OVERSTOCK_DAYS_OF_COVER:
            return StockBand.OVERSTOCKED
        return StockBand.HEALTHY


def _latest_snapshot_subquery(
    organization_id: uuid.UUID,
    product_ids: Sequence[uuid.UUID] | None = None,
) -> Select[tuple[uuid.UUID, int, datetime]]:
    """Most recent snapshot per product.

    A window function rather than Postgres' `DISTINCT ON` so the same query runs under SQLite in tests.
    Any product filter has to go *inside* the subquery — filtering the outer select on the underlying
    table instead would join it back in and produce a cartesian product.
    """
    inner = select(
        InventorySnapshot.product_id.label("product_id"),
        InventorySnapshot.stock_on_hand.label("stock_on_hand"),
        InventorySnapshot.captured_at.label("captured_at"),
        func.row_number()
        .over(
            partition_by=InventorySnapshot.product_id,
            order_by=InventorySnapshot.captured_at.desc(),
        )
        .label("rn"),
    ).where(InventorySnapshot.organization_id == organization_id)

    if product_ids is not None:
        inner = inner.where(InventorySnapshot.product_id.in_(product_ids))

    ranked = inner.subquery()
    return select(ranked.c.product_id, ranked.c.stock_on_hand, ranked.c.captured_at).where(
        ranked.c.rn == 1
    )


async def latest_stock(
    session: AsyncSession,
    organization_id: uuid.UUID,
    product_ids: Sequence[uuid.UUID] | None = None,
) -> dict[uuid.UUID, tuple[int, datetime]]:
    """Current stock per product, from the append-only snapshot history."""
    if product_ids is not None and not product_ids:
        return {}
    rows = (await session.execute(_latest_snapshot_subquery(organization_id, product_ids))).all()
    return {row[0]: (row[1], row[2]) for row in rows}


async def sales_totals(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    window_days: int = DEFAULT_SALES_WINDOW_DAYS,
    as_of: datetime | None = None,
    product_ids: Sequence[uuid.UUID] | None = None,
) -> dict[uuid.UUID, tuple[int, Decimal]]:
    """Units and revenue over the trailing window, including overlapping period reports.

    A January-August aggregate must contribute its proportional share to a July-August window. When
    finer daily/weekly rows overlap a broad baseline, the finer rows win for their covered interval so
    the same days are never counted twice.
    """
    as_of = as_of or datetime.now(tz=UTC)
    cutoff = as_of - timedelta(days=window_days)
    records = await _sales_records_by_product(
        session,
        organization_id,
        starts_before=as_of,
        ends_after=cutoff,
        product_ids=product_ids,
    )
    return {
        product_id: _window_totals(product_records, cutoff, as_of)
        for product_id, product_records in records.items()
    }


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _period_bounds(record: SalesRecord) -> tuple[datetime, datetime]:
    start = _aware(record.period_start)
    end = _aware(record.period_end)
    if end <= start:
        end = start + timedelta(days=1)
    return start, end


async def _sales_records_by_product(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    starts_before: datetime,
    ends_after: datetime,
    product_ids: Sequence[uuid.UUID] | None,
) -> dict[uuid.UUID, list[SalesRecord]]:
    if product_ids is not None and not product_ids:
        return {}
    query = select(SalesRecord).where(
        SalesRecord.organization_id == organization_id,
        SalesRecord.period_start <= starts_before,
        SalesRecord.period_end >= ends_after,
    )
    if product_ids is not None:
        query = query.where(SalesRecord.product_id.in_(product_ids))
    rows = (await session.execute(query)).scalars().all()
    grouped: dict[uuid.UUID, list[SalesRecord]] = defaultdict(list)
    for row in rows:
        grouped[row.product_id].append(row)
    return dict(grouped)


async def _latest_positive_sales(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    as_of: datetime,
    product_ids: Sequence[uuid.UUID] | None,
) -> dict[uuid.UUID, tuple[datetime, datetime]]:
    """Latest positive-sales period across all retained history, without loading old rows."""
    if product_ids is not None and not product_ids:
        return {}
    inner = select(
        SalesRecord.product_id.label("product_id"),
        SalesRecord.period_start.label("period_start"),
        SalesRecord.period_end.label("period_end"),
        func.row_number()
        .over(
            partition_by=SalesRecord.product_id,
            order_by=SalesRecord.period_end.desc(),
        )
        .label("rn"),
    ).where(
        SalesRecord.organization_id == organization_id,
        SalesRecord.units_sold > 0,
        SalesRecord.period_start <= as_of,
    )
    if product_ids is not None:
        inner = inner.where(SalesRecord.product_id.in_(product_ids))
    ranked = inner.subquery()
    rows = (
        await session.execute(
            select(ranked.c.product_id, ranked.c.period_start, ranked.c.period_end).where(
                ranked.c.rn == 1
            )
        )
    ).all()
    return {row[0]: (_aware(row[1]), _aware(row[2])) for row in rows}


def _uncovered_seconds(
    start: datetime, end: datetime, covered: list[tuple[datetime, datetime]]
) -> float:
    spans = [(start, end)]
    for covered_start, covered_end in covered:
        remaining: list[tuple[datetime, datetime]] = []
        for span_start, span_end in spans:
            if covered_end <= span_start or covered_start >= span_end:
                remaining.append((span_start, span_end))
                continue
            if covered_start > span_start:
                remaining.append((span_start, min(covered_start, span_end)))
            if covered_end < span_end:
                remaining.append((max(covered_end, span_start), span_end))
        spans = remaining
        if not spans:
            break
    return sum((span_end - span_start).total_seconds() for span_start, span_end in spans)


def _merge_interval(
    covered: list[tuple[datetime, datetime]], start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for current_start, current_end in sorted([*covered, (start, end)]):
        if not merged or current_start > merged[-1][1]:
            merged.append((current_start, current_end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], current_end))
    return merged


def _window_totals(
    records: Sequence[SalesRecord], window_start: datetime, window_end: datetime
) -> tuple[int, Decimal]:
    start = _aware(window_start)
    end = _aware(window_end)
    covered: list[tuple[datetime, datetime]] = []
    units = Decimal(0)
    revenue = Decimal(0)

    # Shorter reports carry more temporal information, so daily rows override weekly rows and weekly
    # rows override a broad baseline over the same dates.
    ordered = sorted(
        records,
        key=lambda record: (
            (_period_bounds(record)[1] - _period_bounds(record)[0]).total_seconds(),
            -_period_bounds(record)[1].timestamp(),
        ),
    )
    for record in ordered:
        period_start, period_end = _period_bounds(record)
        overlap_start = max(start, period_start)
        overlap_end = min(end, period_end)
        if overlap_end <= overlap_start:
            continue
        uncovered = _uncovered_seconds(overlap_start, overlap_end, covered)
        if uncovered <= 0:
            continue
        duration = Decimal(str((period_end - period_start).total_seconds()))
        fraction = Decimal(str(uncovered)) / duration
        units += Decimal(record.units_sold) * fraction
        revenue += Decimal(record.revenue or 0) * fraction
        covered = _merge_interval(covered, overlap_start, overlap_end)

    rounded_units = int(units.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return rounded_units, revenue.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def product_signals(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    product_ids: Sequence[uuid.UUID] | None = None,
    window_days: int = DEFAULT_SALES_WINDOW_DAYS,
    as_of: datetime | None = None,
) -> dict[uuid.UUID, ProductSignals]:
    """Stock and sales signals in one pass. The entry point Phase 2 will call."""
    as_of = as_of or datetime.now(tz=UTC)
    stock = await latest_stock(session, organization_id, product_ids)
    records = await _sales_records_by_product(
        session,
        organization_id,
        starts_before=as_of,
        ends_after=as_of - timedelta(days=max(90, window_days * 2)),
        product_ids=product_ids,
    )
    latest_positive_sales = await _latest_positive_sales(
        session, organization_id, as_of=as_of, product_ids=product_ids
    )

    # When specific products were asked for, every one of them gets an entry: "no stock and no sales"
    # is a meaningful answer, and callers should not have to guard against a missing key.
    keys = set(product_ids) if product_ids is not None else set(stock) | set(records)

    signals: dict[uuid.UUID, ProductSignals] = {}
    for product_id in keys:
        stock_entry = stock.get(product_id)
        history = records.get(product_id, [])
        units, revenue = _window_totals(
            history, as_of - timedelta(days=window_days), as_of
        )
        previous_units, _ = _window_totals(
            history,
            as_of - timedelta(days=window_days * 2),
            as_of - timedelta(days=window_days),
        )
        window_units = {
            days: _window_totals(history, as_of - timedelta(days=days), as_of)[0]
            for days in (7, 14, 30, 90)
        }
        latest_positive = latest_positive_sales.get(product_id)
        last_sale = min(latest_positive[1], as_of) if latest_positive else None
        precision = None
        if latest_positive is not None:
            start, end = latest_positive
            if end <= start:
                end = start + timedelta(days=1)
            precision = max(1, math.ceil((end - start).total_seconds() / 86_400))
        earliest = min((_period_bounds(record)[0] for record in history), default=as_of)
        history_days = min(90, max(0, int((as_of - earliest).total_seconds() // 86_400)))
        signals[product_id] = ProductSignals(
            product_id=product_id,
            stock_on_hand=stock_entry[0] if stock_entry else None,
            stock_captured_at=stock_entry[1] if stock_entry else None,
            units_sold=units,
            revenue=revenue,
            window_days=window_days,
            units_sold_previous_window=previous_units,
            units_sold_7d=window_units[7],
            units_sold_14d=window_units[14],
            units_sold_30d=window_units[30],
            units_sold_90d=window_units[90],
            last_positive_sale_at=last_sale,
            last_sale_precision_days=precision,
            history_days=history_days,
            sales_period_count=len(history),
            as_of=as_of,
        )
    return signals


def empty_signals(
    product_id: uuid.UUID, window_days: int = DEFAULT_SALES_WINDOW_DAYS
) -> ProductSignals:
    """Signals for a product with no data yet — a new SKU is not a dead one, but it has no history."""
    return ProductSignals(
        product_id=product_id,
        stock_on_hand=None,
        stock_captured_at=None,
        units_sold=0,
        revenue=Decimal(0),
        window_days=window_days,
        as_of=datetime.now(tz=UTC),
    )
