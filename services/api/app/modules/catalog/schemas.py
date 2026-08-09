from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.catalog.models import ProductCategory
from app.modules.ingestion.metrics import MoverClass, StockBand


class ProductBase(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=300)
    category: ProductCategory
    subcategory: str | None = Field(default=None, max_length=120)
    brand: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=120)
    abv: Decimal | None = Field(default=None, ge=0, le=100)
    size_ml: int | None = Field(default=None, gt=0)
    cost: Decimal | None = Field(default=None, ge=0)
    price: Decimal | None = Field(default=None, ge=0)
    active: bool = True
    # Tasting notes, awards, pairings — raw material for Phase 2 captions. Untrusted at generation time.
    attributes: dict[str, Any] = Field(default_factory=dict)


class ProductCreate(ProductBase):
    pass


class ProductUpdate(BaseModel):
    """Every field optional — PATCH semantics."""

    model_config = ConfigDict(extra="forbid")

    sku: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=300)
    category: ProductCategory | None = None
    subcategory: str | None = Field(default=None, max_length=120)
    brand: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=120)
    abv: Decimal | None = Field(default=None, ge=0, le=100)
    size_ml: int | None = Field(default=None, gt=0)
    cost: Decimal | None = Field(default=None, ge=0)
    price: Decimal | None = Field(default=None, ge=0)
    active: bool | None = None
    attributes: dict[str, Any] | None = None


class ProductRead(ProductBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    # Computed from price minus cost rather than stored, so it can never drift out of date.
    margin: Decimal | None = None
    margin_pct: Decimal | None = None
    created_at: datetime
    updated_at: datetime


class ProductSignalsRead(BaseModel):
    """How the bottle is actually behaving — the Phase 2 scoring inputs, surfaced now so the
    products table is useful to a human."""

    stock_on_hand: int | None
    stock_captured_at: datetime | None
    stock_band: StockBand
    units_sold: int
    revenue: Decimal
    window_days: int
    velocity_per_day: Decimal
    mover_class: MoverClass
    days_of_cover: Decimal | None
    units_sold_7d: int
    units_sold_14d: int
    units_sold_30d: int
    units_sold_90d: int
    trend: Decimal
    last_positive_sale_at: datetime | None
    last_sale_precision_days: int | None
    days_since_last_sale: int | None
    history_days: int
    confidence: str
    confidence_score: float


class ProductListItem(ProductRead):
    signals: ProductSignalsRead
    cleared_asset_count: int = 0


class ProductImportRow(BaseModel):
    """One row of a bulk product CSV."""

    row: int
    sku: str | None = None
    message: str


class ProductImportResult(BaseModel):
    created: int
    updated: int
    failed: int
    errors: list[ProductImportRow]
