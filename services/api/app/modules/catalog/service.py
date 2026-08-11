"""Product catalog: CRUD, the filtered list the operator actually works from, and bulk CSV import."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.modules.assets.models import Asset, RightsStatus
from app.modules.catalog.models import Product, ProductCategory
from app.modules.catalog.schemas import (
    ProductCreate,
    ProductImportResult,
    ProductImportRow,
    ProductListItem,
    ProductRead,
    ProductSignalsRead,
    ProductUpdate,
)
from app.modules.ingestion import csv_utils
from app.modules.ingestion.metrics import (
    DEFAULT_SALES_WINDOW_DAYS,
    MoverClass,
    ProductSignals,
    StockBand,
    empty_signals,
    product_signals,
)

logger = logging.getLogger(__name__)

PRODUCT_CSV_COLUMNS = {
    "sku": ("sku", "item_number", "item_id", "product_code", "upc", "barcode"),
    "name": ("name", "description", "product_name", "item_name", "title"),
}

#: Columns consumed explicitly; anything else in the file lands in `attributes` for the LLM to use.
_KNOWN_PRODUCT_FIELDS = {
    "category",
    "subcategory",
    "brand",
    "region",
    "abv",
    "size_ml",
    "size",
    "cost",
    "price",
    "active",
}


async def get_product(
    session: AsyncSession, organization_id: uuid.UUID, product_id: uuid.UUID
) -> Product:
    product = (
        await session.execute(
            select(Product).where(
                Product.id == product_id, Product.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError("Product not found")
    return product


async def create_product(
    session: AsyncSession, organization_id: uuid.UUID, payload: ProductCreate
) -> Product:
    duplicate = (
        await session.execute(
            select(Product.id).where(
                Product.organization_id == organization_id, Product.sku == payload.sku
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ConflictError(f"A product with SKU {payload.sku!r} already exists")

    product = Product(organization_id=organization_id, **payload.model_dump())
    session.add(product)
    await session.commit()
    await session.refresh(product)
    return product


async def update_product(
    session: AsyncSession,
    organization_id: uuid.UUID,
    product_id: uuid.UUID,
    payload: ProductUpdate,
) -> Product:
    product = await get_product(session, organization_id, product_id)
    changes = payload.model_dump(exclude_unset=True)

    new_sku = changes.get("sku")
    if new_sku and new_sku != product.sku:
        clash = (
            await session.execute(
                select(Product.id).where(
                    Product.organization_id == organization_id,
                    Product.sku == new_sku,
                    Product.id != product_id,
                )
            )
        ).scalar_one_or_none()
        if clash is not None:
            raise ConflictError(f"A product with SKU {new_sku!r} already exists")

    for key, value in changes.items():
        setattr(product, key, value)
    await session.commit()
    await session.refresh(product)
    return product


def _base_query(organization_id: uuid.UUID) -> Select[tuple[Product]]:
    return select(Product).where(Product.organization_id == organization_id)


async def list_products(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    search: str | None = None,
    category: ProductCategory | None = None,
    brand: str | None = None,
    active: bool | None = None,
    stock_band: StockBand | None = None,
    mover_class: MoverClass | None = None,
    window_days: int = DEFAULT_SALES_WINDOW_DAYS,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ProductListItem], int]:
    """List products with their stock and sales signals attached.

    Signal filters (`stock_band`, `mover_class`) are derived, not columns, so those queries load the
    org's matching products and filter in memory. That is fine at one-store scale — a few thousand
    SKUs — and keeps the signals defined in exactly one place. Revisit if this ever serves a chain.
    """
    query = _base_query(organization_id)

    if category is not None:
        query = query.where(Product.category == category)
    if brand:
        query = query.where(Product.brand.ilike(f"%{brand}%"))
    if active is not None:
        query = query.where(Product.active.is_(active))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                Product.name.ilike(pattern),
                Product.sku.ilike(pattern),
                Product.brand.ilike(pattern),
                Product.subcategory.ilike(pattern),
            )
        )

    filtering_on_signals = stock_band is not None or mover_class is not None

    if filtering_on_signals:
        products = list((await session.execute(query.order_by(Product.name))).scalars().all())
        signals = await _signals_for(session, organization_id, products, window_days)
        matching = [
            product
            for product in products
            if _matches_signal_filters(signals[product.id], stock_band, mover_class)
        ]
        total = len(matching)
        page = matching[offset : offset + limit]
    else:
        total = int(
            (
                await session.execute(
                    select(func.count()).select_from(query.order_by(None).subquery())
                )
            ).scalar_one()
        )
        page = list(
            (await session.execute(query.order_by(Product.name).limit(limit).offset(offset)))
            .scalars()
            .all()
        )
        signals = await _signals_for(session, organization_id, page, window_days)

    cleared_counts = await _cleared_asset_counts(session, organization_id, [p.id for p in page])

    items = [
        ProductListItem(
            **ProductRead.model_validate(product).model_dump(),
            signals=_to_signal_schema(signals[product.id]),
            cleared_asset_count=cleared_counts.get(product.id, 0),
        )
        for product in page
    ]
    return items, total


def _matches_signal_filters(
    signals: ProductSignals, stock_band: StockBand | None, mover_class: MoverClass | None
) -> bool:
    if stock_band is not None and signals.stock_band != stock_band:
        return False
    return not (mover_class is not None and signals.mover_class != mover_class)


async def _signals_for(
    session: AsyncSession,
    organization_id: uuid.UUID,
    products: Sequence[Product],
    window_days: int,
) -> dict[uuid.UUID, ProductSignals]:
    ids = [product.id for product in products]
    signals = await product_signals(
        session, organization_id, product_ids=ids, window_days=window_days
    )
    # A product with no snapshots or sales yet still needs a row — absence of data is itself a signal.
    for product_id in ids:
        signals.setdefault(product_id, empty_signals(product_id, window_days))
    return signals


async def _cleared_asset_counts(
    session: AsyncSession, organization_id: uuid.UUID, product_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """How many publishable assets each product has. Zero means Phase 2 will flag it for a human."""
    if not product_ids:
        return {}
    rows = (
        await session.execute(
            select(Asset.product_id, func.count())
            .where(
                Asset.organization_id == organization_id,
                Asset.product_id.in_(product_ids),
                Asset.rights_status == RightsStatus.CLEARED,
            )
            .group_by(Asset.product_id)
        )
    ).all()
    return {row[0]: int(row[1]) for row in rows if row[0] is not None}


def _to_signal_schema(signals: ProductSignals) -> ProductSignalsRead:
    return ProductSignalsRead(
        stock_on_hand=signals.stock_on_hand,
        stock_captured_at=signals.stock_captured_at,
        stock_band=signals.stock_band,
        units_sold=signals.units_sold,
        revenue=signals.revenue,
        window_days=signals.window_days,
        velocity_per_day=signals.velocity_per_day,
        mover_class=signals.mover_class,
        days_of_cover=signals.days_of_cover,
        units_sold_7d=signals.units_sold_7d,
        units_sold_14d=signals.units_sold_14d,
        units_sold_30d=signals.units_sold_30d,
        units_sold_90d=signals.units_sold_90d,
        trend=signals.trend,
        last_positive_sale_at=signals.last_positive_sale_at,
        last_sale_precision_days=signals.last_sale_precision_days,
        days_since_last_sale=signals.days_since_last_sale,
        history_days=signals.history_days,
        confidence=signals.confidence,
        confidence_score=signals.confidence_score,
    )


async def import_products_csv(
    session: AsyncSession, organization_id: uuid.UUID, raw: bytes
) -> ProductImportResult:
    """Bulk create/update products from a CSV, keyed on SKU.

    Unrecognised columns are kept in `attributes` rather than discarded — tasting notes and awards are
    exactly what makes a Phase 2 caption worth reading.
    """
    try:
        parsed = csv_utils.parse(raw)
        columns = csv_utils.require_columns(parsed, any_of=PRODUCT_CSV_COLUMNS)
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    existing = {
        product.sku: product
        for product in (
            await session.execute(select(Product).where(Product.organization_id == organization_id))
        ).scalars()
    }

    errors: list[ProductImportRow] = [
        ProductImportRow(row=error.row, message=error.message) for error in parsed.errors
    ]
    created = updated = 0

    for record in parsed.rows:
        row = int(record["__row__"])
        sku = csv_utils.get(record, columns["sku"])
        try:
            if not sku:
                raise ValueError("sku is required")
            fields = _product_fields_from_row(record)
        except ValueError as exc:
            errors.append(ProductImportRow(row=row, sku=sku or None, message=str(exc)))
            continue

        product = existing.get(sku)
        if product is None:
            product = Product(
                organization_id=organization_id,
                sku=sku,
                name=csv_utils.get(record, columns["name"]) or sku,
                category=fields.pop("category", ProductCategory.UNCLASSIFIED),
                **fields,
            )
            session.add(product)
            existing[sku] = product
            created += 1
        else:
            name = csv_utils.get(record, columns["name"])
            if name:
                product.name = name
            for key, value in fields.items():
                setattr(product, key, value)
            updated += 1

    await session.commit()
    logger.info(
        "product_import_complete",
        extra={"products_created": created, "products_updated": updated, "failed": len(errors)},
    )
    return ProductImportResult(
        created=created, updated=updated, failed=len(errors), errors=errors[:200]
    )


def _product_fields_from_row(record: dict[str, str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}

    raw_category = csv_utils.get(record, "category").lower().replace(" ", "_")
    if raw_category:
        try:
            fields["category"] = ProductCategory(raw_category)
        except ValueError as exc:
            valid = ", ".join(c.value for c in ProductCategory)
            raise ValueError(f"category {raw_category!r} is not one of: {valid}") from exc

    for column in ("subcategory", "brand", "region"):
        value = csv_utils.get(record, column)
        if value:
            fields[column] = value

    for column in ("cost", "price"):
        value = csv_utils.get(record, column)
        if value:
            fields[column] = csv_utils.parse_decimal(value, field_name=column)

    abv = csv_utils.get(record, "abv")
    if abv:
        fields["abv"] = csv_utils.parse_decimal(abv.rstrip("%"), field_name="abv")

    size = csv_utils.get(record, "size_ml") or csv_utils.get(record, "size")
    if size:
        fields["size_ml"] = csv_utils.parse_int(size, field_name="size_ml")

    active = csv_utils.get(record, "active")
    if active:
        fields["active"] = csv_utils.parse_bool(active)

    extras = {
        key: value
        for key, value in record.items()
        if key not in _KNOWN_PRODUCT_FIELDS
        and key not in {"__row__", "sku", "name", "description", "product_name", "item_name"}
        and value
    }
    if extras:
        fields["attributes"] = extras

    return fields
