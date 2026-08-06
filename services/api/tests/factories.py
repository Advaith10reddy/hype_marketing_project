"""Small helpers for building Phase 1 fixtures."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    IngestionSource,
    InventorySnapshot,
    Product,
    ProductCategory,
    SalesRecord,
)


async def make_product(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    sku: str = "SKU-1",
    name: str = "Test Bottle",
    category: ProductCategory = ProductCategory.WHISKEY,
    brand: str | None = "Test Brand",
    cost: str | None = "18.00",
    price: str | None = "32.00",
    active: bool = True,
) -> Product:
    product = Product(
        organization_id=organization_id,
        sku=sku,
        name=name,
        category=category,
        brand=brand,
        cost=Decimal(cost) if cost is not None else None,
        price=Decimal(price) if price is not None else None,
        active=active,
    )
    session.add(product)
    await session.commit()
    await session.refresh(product)
    return product


async def add_snapshot(
    session: AsyncSession,
    product: Product,
    *,
    stock: int,
    days_ago: int = 0,
) -> InventorySnapshot:
    snapshot = InventorySnapshot(
        organization_id=product.organization_id,
        product_id=product.id,
        stock_on_hand=stock,
        captured_at=datetime.now(tz=UTC) - timedelta(days=days_ago),
        source=IngestionSource.CSV,
    )
    session.add(snapshot)
    await session.commit()
    return snapshot


async def add_sales(
    session: AsyncSession,
    product: Product,
    *,
    units: int,
    days_ago: int = 1,
    revenue: str = "0",
) -> SalesRecord:
    start = datetime.now(tz=UTC) - timedelta(days=days_ago)
    record = SalesRecord(
        organization_id=product.organization_id,
        product_id=product.id,
        period_start=start,
        period_end=start + timedelta(days=1),
        units_sold=units,
        revenue=Decimal(revenue),
        source=IngestionSource.CSV,
    )
    session.add(record)
    await session.commit()
    return record


def csv_bytes(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")
