from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.approvals.models import ApprovalDecision, ApprovalStage
from app.modules.audit.models import AuditAction
from app.modules.generation.enums import EngagementType, PostType


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    post_draft_id: UUID
    stage: ApprovalStage
    actor_user_id: UUID | None
    decision: ApprovalDecision
    feedback: str | None
    edited_fields: dict[str, Any]
    created_at: datetime


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Optional scheduling intent set at approval time. Publishes nothing.
    scheduled_for: datetime | None = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback: str | None = Field(default=None, max_length=4000)


class ChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback: str = Field(min_length=1, max_length=4000)


class RegenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback: str = Field(min_length=1, max_length=4000)


class DraftEditRequest(BaseModel):
    """Inline edit. Every field is optional; compliance is re-run on whatever changes."""

    model_config = ConfigDict(extra="forbid")

    caption: str | None = Field(default=None, max_length=2200)
    hashtags: list[str] | None = Field(default=None, max_length=30)
    first_comment: str | None = Field(default=None, max_length=2200)
    cta: str | None = Field(default=None, max_length=300)
    engagement_type: EngagementType | None = None
    asset_ids: list[str] | None = None
    target_platforms: list[str] | None = None


class ScheduleIntentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_for: datetime


class ComplianceCheckResponse(BaseModel):
    compliance_status: str
    report: dict[str, Any]


class CampaignPromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    prompt_text: str = Field(min_length=1, max_length=4000)
    post_count: int = Field(default=3, ge=1, le=10)
    starts_on: date | None = None
    ends_on: date | None = None
    focus_category: str | None = None
    post_type: PostType | None = None
    target_platforms: list[str] | None = None


class CampaignPromptResponse(BaseModel):
    campaign_id: UUID
    name: str
    draft_ids: list[UUID]
    requested: int
    created: int
    #: Populated when some posts could not be generated; the rest of the series is still usable.
    failures: list[str] = Field(default_factory=list)


class AuditEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    actor_user_id: UUID | None
    action: AuditAction
    entity_type: str | None
    entity_id: UUID | None
    detail: dict[str, Any]
    created_at: datetime
