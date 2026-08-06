"""Inventory snapshots, sales records, and the ingestion audit trail.

`inventory_snapshots` is **append-only** — a history, not a mutable "current stock" column. The decision
engine cares about the trend (is this bottle moving?), not just today's number (Phase 1 gotchas).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class IngestionKind(StrEnum):
    INVENTORY = "inventory"
    SALES = "sales"


class IngestionSource(StrEnum):
    CSV = "csv"
    POS_API = "pos_api"


class IngestionStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class InventorySnapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (
        Index("ix_inventory_snapshots_product_captured", "product_id", "captured_at"),
        Index("ix_inventory_snapshots_org_captured", "organization_id", "captured_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    stock_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[IngestionSource] = mapped_column(
        pg_enum(IngestionSource, "ingestion_source"), nullable=False
    )
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )


class SalesRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A daily (or arbitrary-period) aggregate per product. Line items would also fit here — the
    period columns collapse to a single day when a row represents one."""

    __tablename__ = "sales_records"
    __table_args__ = (
        Index("ix_sales_records_product_period", "product_id", "period_start"),
        Index("ix_sales_records_org_period", "organization_id", "period_start"),
        # Re-importing an overlapping export must update, not duplicate.
        UniqueConstraint(
            "product_id", "period_start", "period_end", name="uq_sales_records_product_period"
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    units_sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    source: Mapped[IngestionSource] = mapped_column(
        pg_enum(IngestionSource, "ingestion_source"), nullable=False
    )
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )


class IngestionRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One import attempt. The client's data will be messy — row-level errors are surfaced here
    rather than failing the whole upload silently (Phase 1 gotchas)."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        # What makes re-uploading the same file a no-op.
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_ingestion_runs_org_idempotency_key"
        ),
        Index("ix_ingestion_runs_org_created", "organization_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[IngestionKind] = mapped_column(
        pg_enum(IngestionKind, "ingestion_kind"), nullable=False
    )
    source: Mapped[IngestionSource] = mapped_column(
        pg_enum(IngestionSource, "ingestion_source"), nullable=False
    )
    status: Mapped[IngestionStatus] = mapped_column(
        pg_enum(IngestionStatus, "ingestion_status"), nullable=False
    )
    filename: Mapped[str | None] = mapped_column(String(512))
    rows_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # [{"row": 12, "field": "price", "message": "...", "value": "..."}]
    error_detail: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
