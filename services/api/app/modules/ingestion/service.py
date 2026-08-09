"""Ingestion orchestration.

Two properties matter more than anything else here (Phase 1 gotchas):

* **Idempotent** — re-uploading the same export must not duplicate data. The idempotency key is a
  hash of the file bytes, so a genuine re-export with new numbers is still treated as new data.
* **Auditable** — every run is recorded with per-row errors. A file with three bad rows imports the
  other 997 and tells you exactly which three failed and why, rather than failing silently or
  rejecting the lot.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationFailedError
from app.modules.catalog.models import Product, ProductCategory
from app.modules.ingestion.adapters import AdapterResult, CsvPosAdapter, InventoryRecord
from app.modules.ingestion.csv_utils import RowError, content_fingerprint
from app.modules.ingestion.models import (
    IngestionKind,
    IngestionRun,
    IngestionSource,
    IngestionStatus,
    InventorySnapshot,
    SalesRecord,
)

logger = logging.getLogger(__name__)

#: Cap on how many row errors we persist. Beyond this the file is wrong, not the rows.
MAX_STORED_ERRORS = 200

_SIZE_RE = re.compile(r"(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>ml|l)\b", re.IGNORECASE)

_ALCOHOL_GROUPS = {"wine", "beer", "liquor"}
_ALCOHOL_CATEGORIES_WITHOUT_GROUP = {"ready to drink", "cider", "front cooler"}


@dataclass(frozen=True, slots=True)
class IngestionDeletion:
    """Counts returned after removing one import and the rows it introduced."""

    run_id: uuid.UUID
    inventory_snapshots: int
    sales_records: int


def _inventory_records_by_sku(records: Sequence[InventoryRecord]) -> list[InventoryRecord]:
    """Keep one deterministic snapshot per SKU while retaining every known stock-code alias.

    The supplied POS export should use unique SKUs, but repeated rows must not create competing
    snapshots with the same timestamp. The last row wins for product fields and quantity, while aliases
    are merged so historical sales can still be reconciled.
    """
    unique: dict[str, InventoryRecord] = {}
    for record in records:
        previous = unique.get(record.sku)
        if previous is None:
            unique[record.sku] = record
            continue
        aliases = tuple(dict.fromkeys((*previous.stock_codes, *record.stock_codes)))
        unique[record.sku] = replace(record, stock_codes=aliases)
    return list(unique.values())


def _category_for_inventory(record: InventoryRecord) -> ProductCategory:
    text = " ".join(part for part in (record.category, record.category_group) if part).lower()
    if "wine" in text:
        return ProductCategory.WINE
    if "beer" in text:
        return ProductCategory.BEER
    if any(term in text for term in ("whiskey", "whisky", "bourbon", "scotch", "rye")):
        return ProductCategory.WHISKEY
    if "tequila" in text:
        return ProductCategory.TEQUILA
    if "vodka" in text:
        return ProductCategory.VODKA
    if "rum" in text:
        return ProductCategory.RUM
    if "gin" in text:
        return ProductCategory.GIN
    if "cider" in text:
        return ProductCategory.BEER
    return ProductCategory.OTHER


def _is_marketing_eligible(record: InventoryRecord) -> bool:
    group = (record.category_group or "").strip().casefold()
    category = (record.category or "").strip().casefold()
    return group in _ALCOHOL_GROUPS or category in _ALCOHOL_CATEGORIES_WITHOUT_GROUP


def _size_ml(value: str | None) -> int | None:
    if not value:
        return None
    match = _SIZE_RE.search(value)
    if match is None:
        return None
    amount = Decimal(match.group("amount"))
    if match.group("unit").lower() == "l":
        amount *= 1000
    return int(amount)


def _merge_pos_attributes(product: Product, record: InventoryRecord) -> dict[str, object]:
    attributes = dict(product.attributes or {})
    existing_codes = attributes.get("stock_codes", [])
    if isinstance(existing_codes, str):
        existing_codes = [existing_codes]
    if not isinstance(existing_codes, list):
        existing_codes = []
    legacy_code = attributes.get("stock_code")
    if isinstance(legacy_code, str):
        existing_codes.append(legacy_code)
    attributes["stock_codes"] = list(
        dict.fromkeys(
            code
            for code in [*existing_codes, *record.stock_codes]
            if isinstance(code, str) and code.strip()
        )
    )
    if record.category_group:
        attributes["category_group_name"] = record.category_group
    if record.supplier:
        attributes["supplier_name"] = record.supplier
    if record.size:
        attributes["source_size"] = record.size
    attributes["marketing_eligible"] = _is_marketing_eligible(record)
    return attributes


async def _upsert_inventory_catalogue(
    session: AsyncSession, organization_id: uuid.UUID, records: Sequence[InventoryRecord]
) -> dict[str, Product]:
    """Create the catalogue from an inventory export, then refresh POS-owned product fields."""
    existing = await _products_by_sku(session, organization_id, [record.sku for record in records])
    for record in records:
        product = existing.get(record.sku)
        category = _category_for_inventory(record)
        if product is None:
            product = Product(
                organization_id=organization_id,
                sku=record.sku,
                name=record.name or record.sku,
                category=category,
                subcategory=record.category,
                size_ml=_size_ml(record.size),
                cost=record.cost,
                price=record.price,
                attributes={},
            )
            session.add(product)
            existing[record.sku] = product
        else:
            if record.name:
                product.name = record.name
            if record.category or record.category_group:
                product.category = category
            if record.category:
                product.subcategory = record.category
            if record.size:
                product.size_ml = _size_ml(record.size)
            if record.cost is not None:
                product.cost = record.cost
            if record.price is not None:
                product.price = record.price
        product.attributes = _merge_pos_attributes(product, record)
    await session.flush()
    return existing


async def _products_by_sku_or_stock_code(
    session: AsyncSession, organization_id: uuid.UUID, identifiers: Sequence[str]
) -> dict[str, Product]:
    """Resolve conventional SKU uploads and this POS export's Stock Code aliases.

    Product ``sku`` remains the stable internal identifier. Stock codes are stored as POS metadata so
    historical sales can be imported even though that report does not contain the SKU column.
    """
    requested = set(identifiers)
    if not requested:
        return {}
    products = (
        await session.execute(select(Product).where(Product.organization_id == organization_id))
    ).scalars()
    matches: dict[str, Product] = {}
    ambiguous: set[str] = set()

    def add(identifier: str, product: Product) -> None:
        if identifier not in requested or identifier in ambiguous:
            return
        previous = matches.get(identifier)
        if previous is not None and previous.id != product.id:
            matches.pop(identifier, None)
            ambiguous.add(identifier)
        else:
            matches[identifier] = product

    for product in products:
        add(product.sku, product)
        attributes = product.attributes or {}
        raw_codes = attributes.get("stock_codes", [])
        if isinstance(raw_codes, str):
            raw_codes = [raw_codes]
        if not isinstance(raw_codes, list):
            raw_codes = []
        legacy_code = attributes.get("stock_code")
        if isinstance(legacy_code, str):
            raw_codes.append(legacy_code)
        for code in raw_codes:
            if isinstance(code, str):
                add(code.strip(), product)
    return matches


def _utc(value: datetime) -> datetime:
    """Normalize a timestamp for use in a lookup key.

    Postgres returns aware datetimes and SQLite returns naive ones, so a period read back from the
    database would otherwise never compare equal to the one we just parsed — and every re-import
    would duplicate instead of update.
    """
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def sales_idempotency_key(
    raw: bytes, default_start: datetime | None, default_end: datetime | None
) -> str:
    """Keep report dates in the import identity when the POS export has no row dates.

    The same period-total export can legitimately be submitted once without dates (a failed run) and
    then again with the corrected report range. Treating those as the same file made that correction
    impossible. Dated row-level exports retain a stable ``undated`` suffix.
    """
    fingerprint = content_fingerprint(raw)
    if default_start is None or default_end is None:
        return f"sales:{fingerprint}:undated"
    return f"sales:{fingerprint}:{_utc(default_start).isoformat()}:{_utc(default_end).isoformat()}"


def inventory_idempotency_key(raw: bytes, observed_at: datetime | None = None) -> str:
    """Deduplicate repeat clicks, while retaining an identical end-of-day snapshot tomorrow."""
    day = _utc(observed_at or datetime.now(tz=UTC)).date().isoformat()
    return f"inventory:{content_fingerprint(raw)}:{day}"


async def find_run_by_key(
    session: AsyncSession, organization_id: uuid.UUID, idempotency_key: str
) -> IngestionRun | None:
    return (
        await session.execute(
            select(IngestionRun).where(
                IngestionRun.organization_id == organization_id,
                IngestionRun.idempotency_key == idempotency_key,
            )
        )
    ).scalar_one_or_none()


async def _products_by_sku(
    session: AsyncSession, organization_id: uuid.UUID, skus: Sequence[str]
) -> dict[str, Product]:
    if not skus:
        return {}
    rows = (
        await session.execute(
            select(Product).where(
                Product.organization_id == organization_id, Product.sku.in_(set(skus))
            )
        )
    ).scalars()
    return {product.sku: product for product in rows}


def _finalize(run: IngestionRun, processed: int, errors: list[RowError]) -> IngestionRun:
    run.rows_processed = processed
    run.rows_failed = len(errors)
    run.error_detail = {
        "errors": [error.as_dict() for error in errors[:MAX_STORED_ERRORS]],
        "truncated": len(errors) > MAX_STORED_ERRORS,
    }
    if processed == 0 and errors:
        run.status = IngestionStatus.FAILED
    elif errors:
        run.status = IngestionStatus.PARTIAL
    else:
        run.status = IngestionStatus.SUCCESS
    return run


async def ingest_inventory(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    raw: bytes,
    filename: str | None = None,
) -> IngestionRun:
    """Parse an inventory export into append-only snapshots."""
    try:
        parsed: AdapterResult = await CsvPosAdapter(raw).fetch_inventory()
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    records = _inventory_records_by_sku(parsed.inventory)
    observed_at = max((record.captured_at for record in records), default=datetime.now(tz=UTC))
    key = inventory_idempotency_key(raw, observed_at)
    existing = await find_run_by_key(session, organization_id, key)
    if existing is not None:
        logger.info("ingestion_skipped_duplicate", extra={"run_id": str(existing.id)})
        return existing

    products = await _upsert_inventory_catalogue(session, organization_id, records)

    run = IngestionRun(
        organization_id=organization_id,
        kind=IngestionKind.INVENTORY,
        source=IngestionSource.CSV,
        status=IngestionStatus.FAILED,
        filename=filename,
        idempotency_key=key,
        error_detail={},
    )
    session.add(run)
    await session.flush()

    errors = list(parsed.errors)
    processed = 0
    for record in records:
        product = products.get(record.sku)
        if product is None:  # Defensive: `_upsert_inventory_catalogue` creates every parsed SKU.
            raise RuntimeError(f"Inventory catalogue entry for SKU {record.sku!r} was not created")
        session.add(
            InventorySnapshot(
                organization_id=organization_id,
                product_id=product.id,
                stock_on_hand=record.stock_on_hand,
                captured_at=record.captured_at,
                source=IngestionSource.CSV,
                ingestion_run_id=run.id,
            )
        )
        processed += 1

    _finalize(run, processed, errors)
    await session.commit()
    logger.info(
        "ingestion_complete",
        extra={
            "run_id": str(run.id),
            "kind": run.kind.value,
            "rows_processed": processed,
            "rows_failed": len(errors),
        },
    )
    return run


async def ingest_sales(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    raw: bytes,
    filename: str | None = None,
    default_start: datetime | None = None,
    default_end: datetime | None = None,
) -> IngestionRun:
    """Parse a sales export into per-product period aggregates.

    Rows carrying the same product and period as an earlier import update it rather than duplicating —
    exports routinely overlap at the boundaries.
    """
    key = sales_idempotency_key(raw, default_start, default_end)
    existing = await find_run_by_key(session, organization_id, key)
    if existing is not None:
        if existing.status is not IngestionStatus.FAILED:
            logger.info("ingestion_skipped_duplicate", extra={"run_id": str(existing.id)})
            return existing
        # A fully failed run has no imported sales rows. Let an operator retry the same file after
        # fixing a date selection or catalogue issue instead of trapping them behind idempotency.
        await session.delete(existing)
        await session.flush()

    try:
        parsed = await CsvPosAdapter(raw).fetch_sales(default_start, default_end)
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    products = await _products_by_sku_or_stock_code(
        session, organization_id, [record.sku for record in parsed.sales]
    )

    run = IngestionRun(
        organization_id=organization_id,
        kind=IngestionKind.SALES,
        source=IngestionSource.CSV,
        status=IngestionStatus.FAILED,
        filename=filename,
        idempotency_key=key,
        error_detail={},
    )
    session.add(run)
    await session.flush()

    # One query for every period this file touches, so the upsert costs a lookup rather than a round trip.
    product_ids = {p.id for p in products.values()}
    existing_records: dict[tuple[uuid.UUID, datetime, datetime], SalesRecord] = {}
    if product_ids:
        rows = (
            await session.execute(
                select(SalesRecord).where(SalesRecord.product_id.in_(product_ids))
            )
        ).scalars()
        existing_records = {
            (r.product_id, _utc(r.period_start), _utc(r.period_end)): r for r in rows
        }

    errors = list(parsed.errors)
    processed = 0
    for record in parsed.sales:
        product = products.get(record.sku)
        if product is None:
            errors.append(
                RowError(
                    row=0,
                    field="sku",
                    value=record.sku,
                    message=(
                        f"No product with SKU or Stock Code {record.sku!r}; "
                        "upload the inventory export first"
                    ),
                )
            )
            continue

        composite = (product.id, _utc(record.period_start), _utc(record.period_end))
        current = existing_records.get(composite)
        if current is not None:
            current.units_sold = record.units_sold
            current.revenue = record.revenue
            current.source = IngestionSource.CSV
            current.ingestion_run_id = run.id
        else:
            new_record = SalesRecord(
                organization_id=organization_id,
                product_id=product.id,
                period_start=record.period_start,
                period_end=record.period_end,
                units_sold=record.units_sold,
                revenue=record.revenue,
                source=IngestionSource.CSV,
                ingestion_run_id=run.id,
            )
            session.add(new_record)
            existing_records[composite] = new_record
        processed += 1

    _finalize(run, processed, errors)
    await session.commit()
    logger.info(
        "ingestion_complete",
        extra={
            "run_id": str(run.id),
            "kind": run.kind.value,
            "rows_processed": processed,
            "rows_failed": len(errors),
        },
    )
    return run


async def list_runs(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    kind: IngestionKind | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[IngestionRun], int]:
    from sqlalchemy import func

    conditions = [IngestionRun.organization_id == organization_id]
    if kind is not None:
        conditions.append(IngestionRun.kind == kind)

    total = (
        await session.execute(select(func.count()).select_from(IngestionRun).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(IngestionRun)
                .where(*conditions)
                .order_by(IngestionRun.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), int(total)


async def delete_run(
    session: AsyncSession, organization_id: uuid.UUID, run_id: uuid.UUID
) -> IngestionDeletion:
    """Delete one import and the inventory/sales rows still owned by that import.

    The product catalogue deliberately remains intact: inventory imports can bootstrap it, and products
    may already be used by drafts or other imports. If a newer sales import replaced a period from an
    older import, deleting the newer run removes that current value; historical values are not restored.
    """
    run = (
        await session.execute(
            select(IngestionRun).where(
                IngestionRun.id == run_id, IngestionRun.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Ingestion run not found")

    inventory_result = await session.execute(
        delete(InventorySnapshot).where(
            InventorySnapshot.organization_id == organization_id,
            InventorySnapshot.ingestion_run_id == run.id,
        )
    )
    sales_result = await session.execute(
        delete(SalesRecord).where(
            SalesRecord.organization_id == organization_id,
            SalesRecord.ingestion_run_id == run.id,
        )
    )
    await session.delete(run)
    await session.commit()

    deleted = IngestionDeletion(
        run_id=run_id,
        inventory_snapshots=int(cast(CursorResult[Any], inventory_result).rowcount or 0),
        sales_records=int(cast(CursorResult[Any], sales_result).rowcount or 0),
    )
    logger.info(
        "ingestion_run_deleted",
        extra={
            "run_id": str(deleted.run_id),
            "inventory_snapshots": deleted.inventory_snapshots,
            "sales_records": deleted.sales_records,
        },
    )
    return deleted
