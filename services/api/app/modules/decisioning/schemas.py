from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.decisioning.models import DecisionRunStatus


class DecisionRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    run_date: date
    # The scored shortlist, the signals used, and what was excluded and why.
    candidates: dict[str, Any]
    selected_product_id: UUID | None
    rationale: str
    status: DecisionRunStatus
    created_at: datetime


class ScorePreviewRequest(BaseModel):
    """Score the catalogue without persisting anything — for tuning weights."""

    model_config = ConfigDict(extra="forbid")

    target_date: date
    limit: int = 20


class CandidateRead(BaseModel):
    product_id: UUID
    sku: str
    name: str
    category: str
    score: float
    components: dict[str, float]
    reasons: list[str]
    confidence: str
    confidence_score: float
    metrics: dict[str, Any]


class ScorePreviewResponse(BaseModel):
    target_date: date
    theme: str | None
    focus_category: str | None
    weights: dict[str, Any]
    campaign_goal: str
    category_opportunities: list[dict[str, Any]]
    candidates: list[CandidateRead]
    excluded: list[dict[str, Any]]
