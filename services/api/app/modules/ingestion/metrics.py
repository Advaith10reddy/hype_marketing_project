"""Derived signals over the raw ingested data.

These are the functions the Phase 2 decision engine will reuse to score bottles, so they live here as
plain service functions rather than being buried in an endpoint. Everything is org-scoped and takes an
explicit "as of" time so a scoring run is reproducible.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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
    """Units and revenue per product over the trailing window."""
    as_of = as_of or datetime.now(tz=UTC)
    cutoff = as_of - timedelta(days=window_days)

    query = (
        select(
            SalesRecord.product_id,
            func.coalesce(func.sum(SalesRecord.units_sold), 0),
            func.coalesce(func.sum(SalesRecord.revenue), 0),
        )
        .where(
            SalesRecord.organization_id == organization_id,
            SalesRecord.period_start >= cutoff,
            SalesRecord.period_start <= as_of,
        )
        .group_by(SalesRecord.product_id)
    )
    if product_ids is not None:
        if not product_ids:
            return {}
        query = query.where(SalesRecord.product_id.in_(product_ids))

    rows = (await session.execute(query)).all()
    return {row[0]: (int(row[1]), Decimal(row[2])) for row in rows}


async def product_signals(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    product_ids: Sequence[uuid.UUID] | None = None,
    window_days: int = DEFAULT_SALES_WINDOW_DAYS,
    as_of: datetime | None = None,
) -> dict[uuid.UUID, ProductSignals]:
    """Stock and sales signals in one pass. The entry point Phase 2 will call."""
    stock = await latest_stock(session, organization_id, product_ids)
    sales = await sales_totals(
        session,
        organization_id,
        window_days=window_days,
        as_of=as_of,
        product_ids=product_ids,
    )

    # When specific products were asked for, every one of them gets an entry: "no stock and no sales"
    # is a meaningful answer, and callers should not have to guard against a missing key.
    keys = set(product_ids) if product_ids is not None else set(stock) | set(sales)

    signals: dict[uuid.UUID, ProductSignals] = {}
    for product_id in keys:
        stock_entry = stock.get(product_id)
        units, revenue = sales.get(product_id, (0, Decimal(0)))
        signals[product_id] = ProductSignals(
            product_id=product_id,
            stock_on_hand=stock_entry[0] if stock_entry else None,
            stock_captured_at=stock_entry[1] if stock_entry else None,
            units_sold=units,
            revenue=revenue,
            window_days=window_days,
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
    )
