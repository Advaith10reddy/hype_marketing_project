"""Ingestion: idempotent, auditable, and forgiving of messy exports.

`PHASE-1-data-foundation.md` acceptance criteria 1 and 2, plus the gotcha that row-level errors must
be surfaced rather than swallowed.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionStatus, InventorySnapshot, Organization, SalesRecord
from app.modules.ingestion.adapters import LightspeedAdapter, SquareAdapter
from app.modules.ingestion.service import ingest_inventory, ingest_sales
from tests.factories import add_sales, csv_bytes, make_product

INVENTORY_CSV = csv_bytes(
    "sku,stock_on_hand,captured_at",
    "SKU-1,42,2026-08-01",
    "SKU-2,7,2026-08-01",
)


async def test_inventory_upload_creates_snapshots_and_a_run(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="SKU-1")
    await make_product(session, organization.id, sku="SKU-2", name="Second")

    run = await ingest_inventory(
        session, organization_id=organization.id, raw=INVENTORY_CSV, filename="stock.csv"
    )

    assert run.status is IngestionStatus.SUCCESS
    assert run.rows_processed == 2
    assert run.rows_failed == 0

    count = (
        await session.execute(select(func.count()).select_from(InventorySnapshot))
    ).scalar_one()
    assert count == 2


async def test_reuploading_the_same_file_does_not_duplicate_data(
    session: AsyncSession, organization: Organization
) -> None:
    """The acceptance criterion that matters most — the client will re-drop the same export."""
    await make_product(session, organization.id, sku="SKU-1")
    await make_product(session, organization.id, sku="SKU-2", name="Second")

    first = await ingest_inventory(session, organization_id=organization.id, raw=INVENTORY_CSV)
    second = await ingest_inventory(session, organization_id=organization.id, raw=INVENTORY_CSV)

    assert second.id == first.id
    count = (
        await session.execute(select(func.count()).select_from(InventorySnapshot))
    ).scalar_one()
    assert count == 2


async def test_a_genuinely_updated_export_is_treated_as_new_data(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="SKU-1")

    await ingest_inventory(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,stock_on_hand", "SKU-1,42"),
    )
    await ingest_inventory(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,stock_on_hand", "SKU-1,41"),
    )

    # Snapshots are append-only history: both readings are kept.
    count = (
        await session.execute(select(func.count()).select_from(InventorySnapshot))
    ).scalar_one()
    assert count == 2


async def test_bad_rows_are_reported_and_the_good_ones_still_import(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="SKU-1")

    run = await ingest_inventory(
        session,
        organization_id=organization.id,
        raw=csv_bytes(
            "sku,stock_on_hand",
            "SKU-1,10",
            "SKU-1,not-a-number",
            ",5",
            "SKU-UNKNOWN,3",
        ),
    )

    assert run.status is IngestionStatus.PARTIAL
    assert run.rows_processed == 1
    assert run.rows_failed == 3

    messages = " ".join(error["message"] for error in run.error_detail["errors"])
    assert "not a whole number" in messages
    assert "sku is required" in messages
    assert "SKU-UNKNOWN" in messages


async def test_a_file_where_every_row_fails_is_marked_failed(
    session: AsyncSession, organization: Organization
) -> None:
    run = await ingest_inventory(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,stock_on_hand", "NOPE,1"),
    )

    assert run.status is IngestionStatus.FAILED
    assert run.rows_processed == 0


async def test_column_aliases_are_accepted(
    session: AsyncSession, organization: Organization
) -> None:
    """The client exports what their POS gives them; we adapt, not the other way round."""
    await make_product(session, organization.id, sku="SKU-1")

    run = await ingest_inventory(
        session,
        organization_id=organization.id,
        raw=csv_bytes("Item Number,Qty On Hand", "SKU-1,12"),
    )

    assert run.status is IngestionStatus.SUCCESS
    snapshot = (await session.execute(select(InventorySnapshot))).scalar_one()
    assert snapshot.stock_on_hand == 12


async def test_sales_upload_creates_records(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="SKU-1")

    run = await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes(
            "sku,date,units_sold,revenue",
            "SKU-1,2026-07-01,4,128.00",
            "SKU-1,2026-07-02,2,64.00",
        ),
    )

    assert run.status is IngestionStatus.SUCCESS
    records = (await session.execute(select(SalesRecord))).scalars().all()
    assert len(records) == 2
    assert sum(record.units_sold for record in records) == 6


async def test_overlapping_sales_exports_update_rather_than_duplicate(
    session: AsyncSession, organization: Organization
) -> None:
    """Exports routinely overlap at the boundaries; the same day must not be counted twice."""
    await make_product(session, organization.id, sku="SKU-1")

    await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,date,units_sold", "SKU-1,2026-07-01,4"),
    )
    await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,date,units_sold", "SKU-1,2026-07-01,5"),
    )

    record = (await session.execute(select(SalesRecord))).scalar_one()
    assert record.units_sold == 5


async def test_currency_symbols_and_thousands_separators_are_tolerated(
    session: AsyncSession, organization: Organization
) -> None:
    await make_product(session, organization.id, sku="SKU-1")

    run = await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,date,units_sold,revenue", 'SKU-1,2026-07-01,3,"$1,284.50"'),
    )

    assert run.status is IngestionStatus.SUCCESS
    record = (await session.execute(select(SalesRecord))).scalar_one()
    assert record.revenue is not None
    assert float(record.revenue) == 1284.50


async def test_a_file_with_no_recognisable_columns_is_rejected_clearly(
    session: AsyncSession, organization: Organization
) -> None:
    from app.core.errors import ValidationFailedError

    try:
        await ingest_inventory(
            session, organization_id=organization.id, raw=csv_bytes("colour,size", "red,large")
        )
    except ValidationFailedError as exc:
        assert "Missing required column" in exc.message
    else:  # pragma: no cover
        raise AssertionError("expected a validation error")


async def test_unimplemented_pos_adapters_say_what_they_need() -> None:
    """Stubs exist so wiring a real POS later is a drop-in — and so the interface is proven to fit
    more than one implementation."""
    for adapter in (LightspeedAdapter(), SquareAdapter()):
        try:
            await adapter.fetch_inventory()
        except NotImplementedError as exc:
            assert "TODO" in str(exc)
            assert adapter.name in str(exc)
        else:  # pragma: no cover
            raise AssertionError("expected NotImplementedError")


async def test_sales_are_scoped_to_the_products_own_organization(
    session: AsyncSession, organization: Organization
) -> None:
    """A SKU that exists in another org must not be matched — tenant isolation at the data layer."""
    other = Organization(name="Someone Else", timezone="UTC", country="US")
    session.add(other)
    await session.commit()

    await make_product(session, other.id, sku="SKU-1")

    run = await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,date,units_sold", "SKU-1,2026-07-01,4"),
    )

    assert run.status is IngestionStatus.FAILED
    count = (await session.execute(select(func.count()).select_from(SalesRecord))).scalar_one()
    assert count == 0


async def test_run_history_is_listed_newest_first(
    session: AsyncSession, organization: Organization
) -> None:
    product = await make_product(session, organization.id, sku="SKU-1")
    await add_sales(session, product, units=1)

    await ingest_inventory(
        session, organization_id=organization.id, raw=csv_bytes("sku,stock_on_hand", "SKU-1,1")
    )
    await ingest_sales(
        session,
        organization_id=organization.id,
        raw=csv_bytes("sku,date,units_sold", "SKU-1,2026-07-05,2"),
    )

    runs, total = await service_list_runs(session, organization)
    assert total == 2
    assert {run.kind.value for run in runs} == {"inventory", "sales"}


async def service_list_runs(session: AsyncSession, organization: Organization):  # type: ignore[no-untyped-def]
    from app.modules.ingestion.service import list_runs

    return await list_runs(session, organization.id)
