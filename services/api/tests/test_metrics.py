"""Derived signals.

These feed the Phase 2 scoring engine, so wrong answers here become wrong bottles in real posts.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionSource, Organization, SalesRecord
from app.modules.ingestion.metrics import (
    MoverClass,
    ProductSignals,
    StockBand,
    latest_stock,
    product_signals,
    sales_totals,
)
from tests.factories import add_sales, add_snapshot, make_product


def signals(units: int, stock: int | None, window_days: int = 28) -> ProductSignals:
    return ProductSignals(
        product_id=uuid.uuid4(),
        stock_on_hand=stock,
        stock_captured_at=None,
        units_sold=units,
        revenue=Decimal(0),
        window_days=window_days,
    )


def test_velocity_is_units_per_day_over_the_window() -> None:
    assert signals(units=28, stock=10).velocity_per_day == Decimal("1.000")
    assert signals(units=14, stock=10).velocity_per_day == Decimal("0.500")
    assert signals(units=0, stock=10).velocity_per_day == Decimal("0.000")


def test_mover_classification() -> None:
    assert signals(units=56, stock=10).mover_class is MoverClass.FAST
    assert signals(units=14, stock=10).mover_class is MoverClass.STEADY
    assert signals(units=2, stock=10).mover_class is MoverClass.SLOW
    # Nothing sold at all is a different problem from selling slowly, and the engine treats it so.
    assert signals(units=0, stock=10).mover_class is MoverClass.DEAD


def test_days_of_cover_is_undefined_when_nothing_is_selling() -> None:
    """Dividing by zero velocity would report 'infinite cover' and put dead stock top of every
    ranking — so it is None, and the caller decides what that means."""
    assert signals(units=0, stock=50).days_of_cover is None
    assert signals(units=28, stock=50).days_of_cover == Decimal("50.0")


def test_stock_bands() -> None:
    assert signals(units=10, stock=0).stock_band is StockBand.OUT
    assert signals(units=10, stock=3).stock_band is StockBand.LOW
    assert signals(units=28, stock=30).stock_band is StockBand.HEALTHY
    # 200 units at 1/day is well past the overstock threshold — the strongest "promote this" signal.
    assert signals(units=28, stock=200).stock_band is StockBand.OVERSTOCKED
    assert signals(units=10, stock=None).stock_band is StockBand.UNKNOWN


async def test_latest_stock_uses_the_most_recent_snapshot(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    await add_snapshot(session, product, stock=100, days_ago=10)
    await add_snapshot(session, product, stock=40, days_ago=1)
    await add_snapshot(session, product, stock=70, days_ago=5)

    stock = await latest_stock(session, organization.id)

    assert stock[product.id][0] == 40


async def test_product_signals_combines_stock_and_sales(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    await add_snapshot(session, product, stock=25)
    await add_sales(session, product, units=7, days_ago=2, revenue="210.00")
    await add_sales(session, product, units=7, days_ago=3, revenue="210.00")

    result = await product_signals(session, organization.id, product_ids=[product.id])

    assert result[product.id].stock_on_hand == 25
    assert result[product.id].units_sold == 14
    assert result[product.id].revenue == Decimal("420.00")
    assert result[product.id].mover_class is MoverClass.STEADY


async def test_sales_outside_the_window_are_excluded(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    await add_sales(session, product, units=100, days_ago=200)

    result = await product_signals(session, organization.id, product_ids=[product.id])

    assert result[product.id].units_sold == 0


async def test_long_period_baseline_contributes_to_recent_window(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    as_of = datetime(2026, 8, 9, tzinfo=UTC)
    session.add(
        SalesRecord(
            organization_id=organization.id,
            product_id=product.id,
            period_start=as_of - timedelta(days=100),
            period_end=as_of,
            units_sold=100,
            revenue=Decimal("1000"),
            source=IngestionSource.CSV,
        )
    )
    await session.commit()

    result = await product_signals(
        session, organization.id, product_ids=[product.id], as_of=as_of
    )

    assert result[product.id].units_sold == 28
    assert result[product.id].units_sold_7d == 7
    assert result[product.id].confidence == "medium"
    assert result[product.id].last_sale_precision_days == 100


async def test_finer_daily_sales_override_overlapping_baseline_without_double_counting(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    as_of = datetime(2026, 8, 9, tzinfo=UTC)
    session.add_all(
        [
            SalesRecord(
                organization_id=organization.id,
                product_id=product.id,
                period_start=as_of - timedelta(days=7),
                period_end=as_of,
                units_sold=70,
                revenue=Decimal("700"),
                source=IngestionSource.CSV,
            ),
            SalesRecord(
                organization_id=organization.id,
                product_id=product.id,
                period_start=as_of - timedelta(days=1),
                period_end=as_of,
                units_sold=3,
                revenue=Decimal("30"),
                source=IngestionSource.CSV,
            ),
        ]
    )
    await session.commit()

    totals = await sales_totals(
        session, organization.id, product_ids=[product.id], window_days=7, as_of=as_of
    )

    # Six uncovered baseline days (60 units) plus the precise daily row (3), never 70 + 3.
    assert totals[product.id] == (63, Decimal("630.00"))


async def test_signals_are_scoped_to_one_organization(
    session: AsyncSession, organization: Organization
) -> None:
    other = Organization(name="Other Store", timezone="UTC", country="US")
    session.add(other)
    await session.commit()

    mine = await make_product(session, organization.id, sku="MINE")
    theirs = await make_product(session, other.id, sku="THEIRS")
    await add_snapshot(session, mine, stock=5)
    await add_snapshot(session, theirs, stock=999)

    result = await product_signals(session, organization.id)

    assert mine.id in result
    assert theirs.id not in result
