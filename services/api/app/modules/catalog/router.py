from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.errors import ValidationFailedError
from app.core.schemas import Page
from app.modules.catalog import service
from app.modules.catalog.models import ProductCategory
from app.modules.catalog.schemas import (
    ProductCreate,
    ProductImportResult,
    ProductListItem,
    ProductRead,
    ProductUpdate,
)
from app.modules.ingestion.metrics import DEFAULT_SALES_WINDOW_DAYS, MoverClass, StockBand

router = APIRouter(prefix="/products", tags=["catalog"])

#: 10 MB is far more than a single store's catalogue export; beyond that something is wrong.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

Session = Annotated[AsyncSession, Depends(get_session)]


async def read_upload(file: UploadFile) -> bytes:
    raw = await file.read()
    if not raw:
        raise ValidationFailedError("The uploaded file is empty", code="empty_file")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValidationFailedError(
            f"File is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB", code="file_too_large"
        )
    return raw


@router.get("", response_model=Page[ProductListItem], summary="List products with stock and sales")
async def list_products(
    organization_id: OrgId,
    session: Session,
    search: Annotated[
        str | None, Query(description="Matches name, SKU, brand, subcategory")
    ] = None,
    category: ProductCategory | None = None,
    brand: str | None = None,
    active: bool | None = None,
    stock_band: StockBand | None = None,
    mover_class: MoverClass | None = None,
    window_days: Annotated[int, Query(ge=1, le=365)] = DEFAULT_SALES_WINDOW_DAYS,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ProductListItem]:
    items, total = await service.list_products(
        session,
        organization_id,
        search=search,
        category=category,
        brand=brand,
        active=active,
        stock_band=stock_band,
        mover_class=mover_class,
        window_days=window_days,
        limit=limit,
        offset=offset,
    )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreate, organization_id: EditorOrgId, session: Session
) -> ProductRead:
    product = await service.create_product(session, organization_id, payload)
    return ProductRead.model_validate(product)


@router.get("/{product_id}", response_model=ProductRead)
async def get_product(product_id: UUID, organization_id: OrgId, session: Session) -> ProductRead:
    product = await service.get_product(session, organization_id, product_id)
    return ProductRead.model_validate(product)


@router.patch("/{product_id}", response_model=ProductRead)
async def update_product(
    product_id: UUID, payload: ProductUpdate, organization_id: EditorOrgId, session: Session
) -> ProductRead:
    product = await service.update_product(session, organization_id, product_id, payload)
    return ProductRead.model_validate(product)


@router.post(
    "/import-csv",
    response_model=ProductImportResult,
    summary="Bulk create/update products from a CSV, keyed on SKU",
)
async def import_products(
    organization_id: EditorOrgId,
    session: Session,
    file: Annotated[UploadFile, File()],
) -> ProductImportResult:
    raw = await read_upload(file)
    return await service.import_products_csv(session, organization_id, raw)
