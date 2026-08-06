from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.generation.models import ComplianceStatus
from app.modules.optimization.models import ReplyStatus, RollupDimension


class RollupEntry(BaseModel):
    """One aggregated dimension value. `sample_size` and `reliable` travel with every figure, so no UI
    can show an average without showing how much is behind it."""

    dimension: RollupDimension
    value: str
    label: str
    sample_size: int
    avg_engagement_rate: str | None
    avg_reach: int | None
    reliable: bool


class WhatsWorkingResponse(BaseModel):
    headlines: list[str]
    best_posting_hour: int | None
    best_posting_hour_label: str | None
    rollups: list[RollupEntry]
    sample_floor: int
    note: str


class AdjustmentEntry(BaseModel):
    id: UUID
    dimension: RollupDimension
    value: str
    label: str
    factor: str
    percent: str
    reason: str
    sample_size: int
    enabled: bool
    overridden: bool


class LearningResponse(BaseModel):
    feedback: dict[str, Any]
    approval_trend: list[dict[str, Any]]
    prompt_version: str | None
    prompt_guidance: list[dict[str, Any]]
    adjustments: list[AdjustmentEntry]
    bounds_note: str


class AdjustmentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class ReplyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    comment_id: UUID
    status: ReplyStatus
    suggested_text: str
    final_text: str | None
    compliance_status: ComplianceStatus
    compliance_report: dict[str, Any]
    escalate: bool
    model_note: str | None
    approved_at: datetime | None
    sent_at: datetime | None
    external_reply_id: str | None
    error: str | None
    created_at: datetime


class ReplyApprove(BaseModel):
    """The human's send action. `text` is the edited version, when they changed it."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, max_length=500)


class ReplyReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=500)


class RollupResponse(BaseModel):
    status: str
    organizations: int
    rows_written: int
    received_at: datetime


class OptimizationRunEntry(BaseModel):
    organization_id: UUID
    rollups_written: int
    adjustments_active: int
    adjustments_neutralised: int
    prompt_version: str | None


class OptimizationResponse(BaseModel):
    status: str
    organizations: int
    outcomes: list[OptimizationRunEntry]
    notes: list[str]
    received_at: datetime


class ReplyDraftResponse(BaseModel):
    status: str
    suggested: int
    received_at: datetime
