"""Themes, holidays, and local events — the "what day is it, and what's happening" inputs.

All three are seed data the client edits, never logic baked into code (`00-PROJECT-OVERVIEW.md`:
"Treat these as seed data the client can edit. Do not bake them into code logic.").
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.modules.catalog.models import ProductCategory
from app.modules.generation.enums import EngagementType, PostType


class EventSource(StrEnum):
    SERPAPI = "serpapi"
    TICKETMASTER = "ticketmaster"
    EVENTBRITE = "eventbrite"
    MANUAL = "manual"


class EventSafetyStatus(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    MANUAL_REVIEW = "manual_review"


class Theme(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per weekday per org: Tequila Tuesday, Whiskey Wednesday, and so on."""

    __tablename__ = "themes"
    __table_args__ = (
        UniqueConstraint("organization_id", "day_of_week", name="uq_themes_org_day_of_week"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 0 = Monday .. 6 = Sunday, resolved in the org's timezone, never UTC.
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    focus_category: Mapped[ProductCategory | None] = mapped_column(
        pg_enum(ProductCategory, "product_category")
    )
    default_post_type: Mapped[PostType | None] = mapped_column(pg_enum(PostType, "post_type"))
    default_engagement_type: Mapped[EngagementType | None] = mapped_column(
        pg_enum(EngagementType, "engagement_type")
    )


class Holiday(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Seeded calendar. `organization_id` is null for the shared defaults; an org row of the same
    slug and date overrides it, which is how a client tunes relevance without touching the defaults."""

    __tablename__ = "holidays"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "slug", "observed_on", name="uq_holidays_org_slug_observed_on"
        ),
        Index("ix_holidays_observed_on", "observed_on"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    observed_on: Mapped[date] = mapped_column(Date, nullable=False)
    # {"categories": ["tequila"], "boost": 1.6, "notes": "..."} — read by the Phase 2 scoring engine.
    relevance: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)


class LocalEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Nearby events. Only active, marketing-eligible, safety-approved rows affect posts."""

    __tablename__ = "local_events"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "source", "external_id", name="uq_local_events_org_source_external"
        ),
        UniqueConstraint("organization_id", "fingerprint", name="uq_local_events_org_fingerprint"),
        Index("ix_local_events_org_starts_at", "organization_id", "starts_at"),
        Index(
            "ix_local_events_org_active_starts_at",
            "organization_id",
            "active",
            "starts_at",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    venue: Mapped[str | None] = mapped_column(String(300))
    distance_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    category: Mapped[str | None] = mapped_column(String(120))
    source: Mapped[EventSource] = mapped_column(
        pg_enum(EventSource, "event_source"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)
    # Stable across overlapping SerpApi queries and refreshes. Null only on legacy rows.
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(1024))
    raw: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    marketing_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    safety_status: Mapped[EventSafetyStatus] = mapped_column(
        pg_enum(EventSafetyStatus, "event_safety_status"),
        nullable=False,
        default=EventSafetyStatus.MANUAL_REVIEW,
    )
    # {"kind": "sports_watch_party", "affinities": {"beer": 1.0, ...}, "reasons": [...]}
    relevance: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
