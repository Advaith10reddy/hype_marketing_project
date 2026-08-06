from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.assets.models import AssetSource, AssetType, RightsStatus


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    product_id: UUID | None
    type: AssetType
    storage_url: str
    thumbnail_url: str | None
    source: AssetSource
    rights_status: RightsStatus
    filename: str | None
    content_type: str | None
    size_bytes: int | None
    width: int | None
    height: int | None
    duration_s: Decimal | None
    tags: list[Any]
    notes: str | None
    # Whether this asset may be attached to a publishable draft. Only `cleared` qualifies.
    is_publishable: bool
    created_at: datetime
    updated_at: datetime


class AssetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID | None = None
    rights_status: RightsStatus | None = None
    source: AssetSource | None = None
    tags: list[Any] | None = None
    notes: str | None = Field(default=None, max_length=1000)


class AssetRegister(BaseModel):
    """Record an asset that already lives at a public URL, rather than uploading bytes."""

    storage_url: str = Field(min_length=1, max_length=1024)
    type: AssetType = AssetType.IMAGE
    source: AssetSource = AssetSource.SCRAPED
    # Defaults to the safest value: an asset is not publishable until a human says so.
    rights_status: RightsStatus = RightsStatus.UNVERIFIED
    product_id: UUID | None = None
    filename: str | None = Field(default=None, max_length=512)
    tags: list[Any] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=1000)


class ProductNeedingAsset(BaseModel):
    """A product with no cleared asset — Phase 2 will mark its drafts `needs_manual_asset`."""

    product_id: UUID
    sku: str
    name: str
    total_assets: int
    cleared_assets: int
