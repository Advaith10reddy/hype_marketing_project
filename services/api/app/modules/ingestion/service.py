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
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationFailedError
from app.modules.catalog.models import Product
from app.modules.ingestion.adapters import AdapterResult, CsvPosAdapter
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


def _utc(value: datetime) -> datetime:
    """Normalize a timestamp for use in a lookup key.

    Postgres returns aware datetimes and SQLite returns naive ones, so a period read back from the
    database would otherwise never compare equal to the one we just parsed — and every re-import
    would duplicate instead of update.
    """
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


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
    key = f"inventory:{content_fingerprint(raw)}"
    existing = await find_run_by_key(session, organization_id, key)
    if existing is not None:
        logger.info("ingestion_skipped_duplicate", extra={"run_id": str(existing.id)})
        return existing

    try:
        parsed: AdapterResult = await CsvPosAdapter(raw).fetch_inventory()
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    products = await _products_by_sku(
        session, organization_id, [record.sku for record in parsed.inventory]
    )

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
    for record in parsed.inventory:
        product = products.get(record.sku)
        if product is None:
            errors.append(
                RowError(
                    row=0,
                    field="sku",
                    value=record.sku,
                    message=f"No product with SKU {record.sku!r}; import it into the catalog first",
                )
            )
            continue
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
    key = f"sales:{content_fingerprint(raw)}"
    existing = await find_run_by_key(session, organization_id, key)
    if existing is not None:
        logger.info("ingestion_skipped_duplicate", extra={"run_id": str(existing.id)})
        return existing

    end = default_end or datetime.now(tz=UTC)
    start = default_start or (end - timedelta(days=1))

    try:
        parsed = await CsvPosAdapter(raw).fetch_sales(start, end)
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    products = await _products_by_sku(session, organization_id, [r.sku for r in parsed.sales])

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
                    message=f"No product with SKU {record.sku!r}; import it into the catalog first",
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
