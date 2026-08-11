from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.calendars.models import EventSafetyStatus, EventSource
from app.modules.catalog.models import ProductCategory
from app.modules.generation.enums import EngagementType, PostType

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class ThemeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    day_of_week: int
    label: str
    focus_category: ProductCategory | None
    default_post_type: PostType | None
    default_engagement_type: EngagementType | None

    @property
    def day_name(self) -> str:
        return WEEKDAY_NAMES[self.day_of_week]


class ThemeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=120)
    focus_category: ProductCategory | None = None
    default_post_type: PostType | None = None
    default_engagement_type: EngagementType | None = None


class HolidayRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID | None
    slug: str
    name: str
    observed_on: date
    # {"categories": ["tequila"], "boost": 1.6}
    relevance: dict[str, Any]


class HolidayCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    observed_on: date
    relevance: dict[str, Any] = Field(default_factory=dict)


class LocalEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    title: str
    starts_at: datetime
    ends_at: datetime | None
    venue: str | None
    distance_km: Decimal | None
    category: str | None
    source: EventSource
    external_id: str
    url: str | None
    marketing_eligible: bool
    safety_status: EventSafetyStatus
    relevance: dict[str, Any]
    active: bool


class EventRefreshResult(BaseModel):
    provider: str
    fetched: int
    created: int
    updated: int
    rejected: int = 0
    deduplicated: int = 0
    skipped: bool = False
    window_days: int
    message: str | None = None


class HolidaySeedResult(BaseModel):
    created: int
    existing: int
    years: list[int]
