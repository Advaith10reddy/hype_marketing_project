from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.catalog.models import ProductCategory
from app.modules.decisioning.enums import CampaignGoal
from app.modules.generation.enums import EngagementType, PostType
from app.modules.generation.models import (
    CampaignOrigin,
    CampaignStatus,
    ComplianceStatus,
    DraftOrigin,
    DraftStatus,
)
from app.modules.generation.video_categories import VideoCategory


class PostDraftRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    campaign_id: UUID | None
    automation_key: str | None
    origin: DraftOrigin
    theme_id: UUID | None
    target_date: date
    product_id: UUID | None
    post_type: PostType
    engagement_type: EngagementType
    caption: str
    hashtags: list[Any]
    first_comment: str | None
    cta: str | None
    target_platforms: list[Any]
    asset_ids: list[Any]
    # True when no cleared asset was available; such a draft cannot be scheduled until one is attached.
    needs_manual_asset: bool
    generation_meta: dict[str, Any]
    status: DraftStatus
    compliance_status: ComplianceStatus
    compliance_report: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class GenerateDraftRequest(BaseModel):
    """On-demand generation. Overriding `product_id` skips the decision engine entirely."""

    model_config = ConfigDict(extra="forbid")

    target_date: date
    product_id: UUID | None = None
    theme_id: UUID | None = None
    post_type: PostType | None = None
    engagement_type: EngagementType | None = None
    campaign_id: UUID | None = None
    operator_brief: str | None = Field(default=None, max_length=4000)
    target_platforms: list[str] | None = None
    focus_category: ProductCategory | None = None
    campaign_goal: CampaignGoal = CampaignGoal.AUTO
    video_category: VideoCategory | None = None


class CampaignRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    origin: CampaignOrigin
    prompt_text: str | None
    starts_on: date | None
    ends_on: date | None
    status: CampaignStatus
    created_at: datetime
    updated_at: datetime
