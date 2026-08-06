from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.schemas import Page
from app.modules.catalog.router import read_upload
from app.modules.ingestion import service
from app.modules.ingestion.adapters import POS_ADAPTERS, CsvPosAdapter
from app.modules.ingestion.csv_utils import content_fingerprint
from app.modules.ingestion.models import IngestionKind
from app.modules.ingestion.schemas import IngestionRunRead, IngestionRunResult, PosAdapterInfo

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
) -> IngestionRunResult:
    raw = await read_upload(file)
    key = f"sales:{content_fingerprint(raw)}"
    already_ran = await service.find_run_by_key(session, organization_id, key) is not None

    run = await service.ingest_sales(
        session, organization_id=organization_id, raw=raw, filename=file.filename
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
