from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.errors import ValidationFailedError
from app.core.schemas import Page
from app.modules.catalog.router import read_upload
from app.modules.ingestion import service
from app.modules.ingestion.adapters import POS_ADAPTERS, CsvPosAdapter
from app.modules.ingestion.csv_utils import content_fingerprint
from app.modules.ingestion.models import IngestionKind, IngestionStatus
from app.modules.ingestion.schemas import (
    IngestionDeleteResult,
    IngestionRunRead,
    IngestionRunResult,
    PosAdapterInfo,
)

router = APIRouter(prefix="/ingestion", tags=["ingestion"])

Session = Annotated[AsyncSession, Depends(get_session)]


@router.post(
    "/inventory",
    response_model=IngestionRunResult,
    summary="Upload an inventory CSV",
    description=(
        "Creates append-only inventory snapshots. Re-uploading a byte-identical file is a no-op and "
        "returns the original run with `duplicate: true`."
    ),
)
async def upload_inventory(
    organization_id: EditorOrgId,
    session: Session,
    file: Annotated[UploadFile, File()],
) -> IngestionRunResult:
    raw = await read_upload(file)
    key = f"inventory:{content_fingerprint(raw)}"
    already_ran = await service.find_run_by_key(session, organization_id, key) is not None

    run = await service.ingest_inventory(
        session, organization_id=organization_id, raw=raw, filename=file.filename
    )
    return IngestionRunResult(
        **IngestionRunRead.model_validate(run).model_dump(), duplicate=already_ran
    )


@router.post(
    "/sales",
    response_model=IngestionRunResult,
    summary="Upload a sales CSV",
    description=(
        "Creates or updates per-product period aggregates. Rows for a product and period already "
        "imported are updated rather than duplicated, because exports overlap at the boundaries."
    ),
)
async def upload_sales(
    organization_id: EditorOrgId,
    session: Session,
    file: Annotated[UploadFile, File()],
    period_start: Annotated[date | None, Form()] = None,
    period_end: Annotated[date | None, Form()] = None,
) -> IngestionRunResult:
    if (period_start is None) != (period_end is None):
        raise ValidationFailedError(
            "Select both the sales report start and end date", code="invalid_sales_period"
        )
    if period_start is not None and period_end is not None and period_end < period_start:
        raise ValidationFailedError(
            "Sales report end date is before its start date", code="invalid_sales_period"
        )

    default_start = (
        datetime.combine(period_start, time.min, tzinfo=UTC) if period_start is not None else None
    )
    # Date inputs are inclusive; persisted periods are end-exclusive, matching daily sales rows.
    default_end = (
        datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=UTC)
        if period_end is not None
        else None
    )
    raw = await read_upload(file)
    key = service.sales_idempotency_key(raw, default_start, default_end)
    previous = await service.find_run_by_key(session, organization_id, key)
    already_ran = previous is not None and previous.status is not IngestionStatus.FAILED

    run = await service.ingest_sales(
        session,
        organization_id=organization_id,
        raw=raw,
        filename=file.filename,
        default_start=default_start,
        default_end=default_end,
    )
    return IngestionRunResult(
        **IngestionRunRead.model_validate(run).model_dump(), duplicate=already_ran
    )


@router.get("/runs", response_model=Page[IngestionRunRead], summary="Import history and row errors")
async def list_runs(
    organization_id: OrgId,
    session: Session,
    kind: IngestionKind | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[IngestionRunRead]:
    runs, total = await service.list_runs(
        session, organization_id, kind=kind, limit=limit, offset=offset
    )
    return Page(
        items=[IngestionRunRead.model_validate(run) for run in runs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/runs/{run_id}",
    response_model=IngestionDeleteResult,
    summary="Delete an import and its imported data",
    description=(
        "Removes the import history record and inventory or sales rows introduced by that import. "
        "Products are retained. Deleting a sales import does not restore an earlier value that this "
        "import replaced."
    ),
)
async def delete_run(
    run_id: UUID, organization_id: EditorOrgId, session: Session
) -> IngestionDeleteResult:
    deleted = await service.delete_run(session, organization_id, run_id)
    return IngestionDeleteResult(
        deleted_run_id=deleted.run_id,
        removed_inventory_snapshots=deleted.inventory_snapshots,
        removed_sales_records=deleted.sales_records,
    )


@router.get(
    "/adapters",
    response_model=list[PosAdapterInfo],
    summary="Which POS integrations exist",
    description="CSV is the shipping path. The rest are stubs against the same interface.",
)
async def list_adapters(organization_id: OrgId) -> list[PosAdapterInfo]:
    adapters = [
        PosAdapterInfo(
            name=CsvPosAdapter.name,
            implemented=True,
            notes="POS-agnostic: works with any system that can export a CSV.",
        )
    ]
    adapters.extend(
        PosAdapterInfo(
            name=name,
            implemented=False,
            notes="Stubbed against PosAdapter; needs the client's credentials to implement.",
        )
        for name in sorted(POS_ADAPTERS)
    )
    return adapters
