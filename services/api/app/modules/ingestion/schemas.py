from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.ingestion.models import IngestionKind, IngestionSource, IngestionStatus


class IngestionRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    kind: IngestionKind
    source: IngestionSource
    status: IngestionStatus
    filename: str | None
    rows_processed: int
    rows_failed: int
    # {"errors": [{"row": 12, "field": "price", "message": "...", "value": "..."}], "truncated": false}
    error_detail: dict[str, Any]
    idempotency_key: str
    created_at: datetime
    updated_at: datetime


class IngestionRunResult(IngestionRunRead):
    """A run, plus whether this upload was recognised as one we had already processed."""

    duplicate: bool = False


class IngestionDeleteResult(BaseModel):
    """What was removed when an operator deletes an import."""

    deleted_run_id: UUID
    removed_inventory_snapshots: int
    removed_sales_records: int
    products_retained: bool = True


class PosAdapterInfo(BaseModel):
    name: str
    implemented: bool
    notes: str | None = None
