from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.analytics.models import CommentIntent, Sentiment
from app.modules.integrations.models import Platform


class OverviewResponse(BaseModel):
    window_days: int
    posts_published: int
    posts_measured: int
    total_reach: int
    total_engagements: int
    engagement_rate: str | None
    follower_growth: int | None
    followers_latest: int | None
    comments_needing_reply: int


class EngagementPoint(BaseModel):
    post_draft_id: UUID
    platform: str
    target_date: date | None
    post_type: str | None
    engagement_type: str | None
    captured_at: datetime
    reach: int | None
    impressions: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    saves: int | None
    engagements: int
    engagement_rate: str | None


class ThemePerformance(BaseModel):
    dimension: str
    value: str
    sample_size: int
    avg_engagement_rate: str | None
    avg_reach: int | None
    #: False when the sample is a single post — an anecdote, not a trend.
    reliable: bool


class PostInsightRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    platform: Platform
    external_post_id: str
    captured_at: datetime
    reach: int | None
    impressions: int | None
    likes: int | None
    comments_count: int | None
    shares: int | None
    saves: int | None
    video_views: int | None


class CommentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    post_draft_id: UUID | None
    platform: Platform
    author_handle: str | None
    text: str
    posted_at: datetime | None
    sentiment: Sentiment | None
    intent: CommentIntent | None
    needs_reply: bool
    replied: bool


class CommentSummaryResponse(BaseModel):
    window_days: int
    total: int
    unclassified: int
    by_sentiment: dict[str, int]
    by_intent: dict[str, int]
    needs_reply: int


class PromoSummaryEntry(BaseModel):
    promo_code_id: UUID
    code: str
    post_draft_id: UUID | None
    campaign_id: UUID | None
    redemptions: int
    revenue: str


class PromoCodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=64)
    post_draft_id: UUID | None = None
    campaign_id: UUID | None = None
    discount: dict[str, Any] = Field(default_factory=dict)
    valid_from: date | None = None
    valid_to: date | None = None


class PromoCodeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    post_draft_id: UUID | None
    campaign_id: UUID | None
    discount: dict[str, Any]
    valid_from: date | None
    valid_to: date | None


class RedemptionImportResult(BaseModel):
    matched: int
    unknown_codes: int
    duplicates: int
    failed: int
    errors: list[str] = Field(default_factory=list)


class CorrelationEntry(BaseModel):
    """Deliberately verbose. Every consumer gets the caveats alongside the number, so no UI can render
    the figure without its framing."""

    product_id: UUID
    product_name: str
    posted_on: date
    window_days: int
    baseline_days: int
    window_units: int
    baseline_units_total: int
    baseline_daily_average: str
    expected_units: str
    difference_units: str
    change_percent: str | None
    direction: str
    confidence: str
    caveats: list[str]
    interpretation: str
    summary: str


class ShortLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_url: str = Field(min_length=1, max_length=2048)
    post_draft_id: UUID | None = None
    campaign_id: UUID | None = None
    utm: dict[str, Any] = Field(default_factory=dict)


class ShortLinkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    short_code: str
    target_url: str
    post_draft_id: UUID | None
    campaign_id: UUID | None
    utm: dict[str, Any]


class LinkClickSummary(BaseModel):
    short_code: str
    clicks: int
    post_draft_id: UUID | None
    campaign_id: UUID | None


class CollectionResponse(BaseModel):
    status: str
    posts_considered: int
    snapshots_written: int
    comments_written: int
    followers_written: int
    errors: list[str]
    received_at: datetime


class ClassificationResponse(BaseModel):
    status: str
    classified: int
    received_at: datetime


def decimal_str(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None
