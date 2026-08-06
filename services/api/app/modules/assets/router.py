from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.schemas import Page
from app.modules.assets import service
from app.modules.assets.models import AssetSource, AssetType, RightsStatus
from app.modules.assets.schemas import AssetRead, AssetRegister, AssetUpdate, ProductNeedingAsset
from app.modules.assets.storage import MediaStorage, get_storage

router = APIRouter(prefix="/assets", tags=["assets"])

Session = Annotated[AsyncSession, Depends(get_session)]
Storage = Annotated[MediaStorage, Depends(get_storage)]


@router.get("", response_model=Page[AssetRead], summary="Browse the asset library")
async def list_assets(
    organization_id: OrgId,
    session: Session,
    product_id: UUID | None = None,
    rights_status: RightsStatus | None = None,
    source: AssetSource | None = None,
    asset_type: AssetType | None = None,
    unassigned: Annotated[
        bool | None, Query(description="Only assets not tied to a product")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AssetRead]:
    assets, total = await service.list_assets(
        session,
        organization_id,
        product_id=product_id,
        rights_status=rights_status,
        source=source,
        asset_type=asset_type,
        unassigned=unassigned,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[AssetRead.model_validate(asset) for asset in assets],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/upload",
    response_model=AssetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Upload media to the CDN bucket",
    description=(
        "Stores the file at a publicly reachable URL — platforms pull media from URLs rather than "
        "accepting uploads. Defaults to `unverified`: a human clears an asset before it can be published."
    ),
)
async def upload_asset(
    organization_id: EditorOrgId,
    session: Session,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    source: Annotated[AssetSource, Form()] = AssetSource.CLIENT_SHOT,
    rights_status: Annotated[RightsStatus, Form()] = RightsStatus.UNVERIFIED,
    product_id: Annotated[UUID | None, Form()] = None,
    notes: Annotated[str | None, Form()] = None,
) -> AssetRead:
    data = await file.read()
    asset = await service.upload_asset(
        session,
        storage,
        organization_id=organization_id,
        data=data,
        filename=file.filename,
        content_type=file.content_type,
        source=source,
        rights_status=rights_status,
        product_id=product_id,
        notes=notes,
    )
    return AssetRead.model_validate(asset)


@router.post(
    "",
    response_model=AssetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register media that already has a public URL",
)
async def register_asset(
    payload: AssetRegister, organization_id: EditorOrgId, session: Session
) -> AssetRead:
    asset = await service.register_asset(session, organization_id, payload)
    return AssetRead.model_validate(asset)


@router.get(
    "/needs-image",
    response_model=list[ProductNeedingAsset],
    summary="Active products with no cleared asset",
)
async def needs_image(
    organization_id: OrgId,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ProductNeedingAsset]:
    return await service.products_needing_assets(session, organization_id, limit=limit)


@router.get("/{asset_id}", response_model=AssetRead)
async def get_asset(asset_id: UUID, organization_id: OrgId, session: Session) -> AssetRead:
    asset = await service.get_asset(session, organization_id, asset_id)
    return AssetRead.model_validate(asset)


@router.patch(
    "/{asset_id}",
    response_model=AssetRead,
    summary="Update an asset's rights status, product, tags, or notes",
)
async def update_asset(
    asset_id: UUID, payload: AssetUpdate, organization_id: EditorOrgId, session: Session
) -> AssetRead:
    asset = await service.update_asset(session, organization_id, asset_id, payload)
    return AssetRead.model_validate(asset)
