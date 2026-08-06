"""Product catalog: margin, filters, search, and bulk import."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.models import Organization, ProductCategory, User
from app.modules.catalog.schemas import ProductCreate
from app.modules.catalog.service import create_product, import_products_csv, list_products
from app.modules.ingestion.metrics import MoverClass, StockBand
from tests.conftest import DEMO_SUBJECT
from tests.factories import add_sales, add_snapshot, csv_bytes, make_product

AUTH = {"Authorization": f"Bearer dev:{DEMO_SUBJECT}"}


async def test_margin_is_computed_from_price_and_cost(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id, cost="18.00", price="32.00")

    assert product.margin == Decimal("14.00")
    assert product.margin_pct == Decimal("43.75")


async def test_margin_is_none_when_cost_is_unknown(
    session: AsyncSession, organization: Organization
) -> None:
    """A missing cost must read as 'unknown', not as 100% margin."""
    product = await make_product(session, organization.id, cost=None)

    assert product.margin is None
    assert product.margin_pct is None


async def test_duplicate_sku_is_rejected(session: AsyncSession, organization: Organization) -> None:
    await make_product(session, organization.id, sku="DUP")

    with pytest.raises(ConflictError):
        await create_product(
            session,
            organization.id,
            ProductCreate(sku="DUP", name="Another", category=ProductCategory.GIN),
        )


async def test_list_attaches_stock_and_sales_signals(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id)
    await add_snapshot(session, product, stock=30)
    await add_sales(session, product, units=14, days_ago=2)

    items, total = await list_products(session, organization.id)

    assert total == 1
    assert items[0].signals.stock_on_hand == 30
    assert items[0].signals.units_sold == 14
    assert items[0].margin == Decimal("14.00")


async def test_a_product_with_no_data_still_appears(
    session: AsyncSession, organization: Organization
) -> None:
    """A new SKU is not a dead one — but it has no history, and the list must not hide it."""
    await make_product(session, organization.id)

    items, _ = await list_products(session, organization.id)

    assert items[0].signals.stock_band is StockBand.UNKNOWN
    assert items[0].signals.mover_class is MoverClass.DEAD


async def test_search_matches_name_sku_and_brand(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(
        session, organization.id, sku="A1", name="Highland Single Malt", brand="Glen"
    )
    await make_product(session, organization.id, sku="B2", name="Reposado", brand="Casa")

    by_name, _ = await list_products(session, organization.id, search="Highland")
    by_brand, _ = await list_products(session, organization.id, search="Casa")
    by_sku, _ = await list_products(session, organization.id, search="B2")

    assert [item.sku for item in by_name] == ["A1"]
    assert [item.sku for item in by_brand] == ["B2"]
    assert [item.sku for item in by_sku] == ["B2"]


async def test_filters_by_category_and_active(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="W", category=ProductCategory.WINE)
    await make_product(
        session, organization.id, sku="T", category=ProductCategory.TEQUILA, active=False
    )

    wines, _ = await list_products(session, organization.id, category=ProductCategory.WINE)
    inactive, _ = await list_products(session, organization.id, active=False)

    assert [item.sku for item in wines] == ["W"]
    assert [item.sku for item in inactive] == ["T"]


async def test_filtering_by_derived_stock_band(
    session: AsyncSession, organization: Organization
) -> None:
    low = await make_product(session, organization.id, sku="LOW")
    healthy = await make_product(session, organization.id, sku="OK")
    await add_snapshot(session, low, stock=2)
    await add_snapshot(session, healthy, stock=40)
    await add_sales(session, healthy, units=14, days_ago=2)

    items, total = await list_products(session, organization.id, stock_band=StockBand.LOW)

    assert total == 1
    assert items[0].sku == "LOW"


async def test_import_creates_and_then_updates_by_sku(
    session: AsyncSession, organization: Organization
) -> None:
    first = await import_products_csv(
        session,
        organization.id,
        csv_bytes(
            "sku,name,category,brand,cost,price,abv,size_ml",
            "W-1,Napa Cabernet,wine,Silver Oak,28.00,54.99,14.5%,750",
        ),
    )
    assert first.created == 1

    second = await import_products_csv(
        session,
        organization.id,
        csv_bytes("sku,name,category,price", "W-1,Napa Cabernet Reserve,wine,59.99"),
    )
    assert second.updated == 1
    assert second.created == 0

    items, total = await list_products(session, organization.id)
    assert total == 1
    assert items[0].name == "Napa Cabernet Reserve"
    assert items[0].price == Decimal("59.99")
    assert items[0].abv == Decimal("14.5")


async def test_import_keeps_unknown_columns_as_attributes(
    session: AsyncSession, organization: Organization
) -> None:
    """Tasting notes and awards are exactly what makes a Phase 2 caption worth reading."""
    await import_products_csv(
        session,
        organization.id,
        csv_bytes(
            "sku,name,category,tasting_notes,awards",
            "W-1,Napa Cabernet,wine,Blackcurrant and cedar,93 points Wine Spectator",
        ),
    )

    items, _ = await list_products(session, organization.id)
    assert items[0].attributes["tasting_notes"] == "Blackcurrant and cedar"
    assert items[0].attributes["awards"] == "93 points Wine Spectator"


async def test_import_reports_an_unknown_category_without_losing_the_file(
    session: AsyncSession, organization: Organization
) -> None:
    result = await import_products_csv(
        session,
        organization.id,
        csv_bytes(
            "sku,name,category",
            "OK-1,Valid Bottle,wine",
            "BAD-1,Mystery Bottle,mead",
        ),
    )

    assert result.created == 1
    assert result.failed == 1
    assert "mead" in result.errors[0].message


async def test_products_endpoint_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/products")

    assert response.status_code == 401


async def test_products_endpoint_returns_a_page(
    client: AsyncClient, session: AsyncSession, organization: Organization, admin_user: User
) -> None:
    await make_product(session, organization.id)

    response = await client.get("/products", headers=AUTH)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["margin"] == "14.00"
    assert body["items"][0]["signals"]["mover_class"] == "dead"
