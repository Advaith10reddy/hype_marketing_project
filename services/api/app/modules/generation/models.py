"""`post_drafts` and `campaigns` — the central objects of the whole system.

A draft is what the decision engine and the generator produce, and what a human must approve before
anything reaches a platform. `status` is the spine of that workflow; nothing skips it.

`campaigns` lives here rather than in a Phase 3 module because `post_drafts.campaign_id` needs the
foreign key to exist (see DECISIONS.md).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.modules.generation.enums import EngagementType, PostType


class DraftOrigin(StrEnum):
    AUTO = "auto"
    PROMPTED = "prompted"


class DraftStatus(StrEnum):
    DRAFT = "draft"
    PENDING_DEV_REVIEW = "pending_dev_review"
    PENDING_CLIENT_REVIEW = "pending_client_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    FAILED = "failed"


class ComplianceStatus(StrEnum):
    UNCHECKED = "unchecked"
    PASSED = "passed"
    FAILED = "failed"


class CampaignOrigin(StrEnum):
    PROMPTED = "prompted"
    HOLIDAY_AUTO = "holiday_auto"
    EVENT_AUTO = "event_auto"


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


#: Statuses from which a draft may still be edited or regenerated.
EDITABLE_STATUSES = frozenset(
    {DraftStatus.DRAFT, DraftStatus.PENDING_DEV_REVIEW, DraftStatus.PENDING_CLIENT_REVIEW}
)

#: Statuses that mean the draft is done moving through review.
TERMINAL_STATUSES = frozenset({DraftStatus.PUBLISHED, DraftStatus.REJECTED})


class Campaign(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "campaigns"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    origin: Mapped[CampaignOrigin] = mapped_column(
        pg_enum(CampaignOrigin, "campaign_origin"), nullable=False
    )
    # The operator's original free-text brief, kept so a regeneration can reuse the same intent.
    prompt_text: Mapped[str | None] = mapped_column(Text)
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[CampaignStatus] = mapped_column(
        pg_enum(CampaignStatus, "campaign_status"), nullable=False, default=CampaignStatus.DRAFT
    )

    drafts: Mapped[list[PostDraft]] = relationship(back_populates="campaign")


class PostDraft(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "post_drafts"
    __table_args__ = (
        Index("ix_post_drafts_org_status", "organization_id", "status"),
        Index("ix_post_drafts_org_target_date", "organization_id", "target_date"),
        UniqueConstraint("organization_id", "automation_key", name="uq_post_drafts_org_auto_key"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL"), index=True
    )
    automation_key: Mapped[str | None] = mapped_column(String(120))
    # auto = the daily engine; prompted = a human described what they wanted.
    origin: Mapped[DraftOrigin] = mapped_column(
        pg_enum(DraftOrigin, "draft_origin"), nullable=False, default=DraftOrigin.AUTO
    )
    theme_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("themes.id", ondelete="SET NULL")
    )
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), index=True
    )
    post_type: Mapped[PostType] = mapped_column(
        pg_enum(PostType, "post_type"), nullable=False, default=PostType.SINGLE_IMAGE
    )
    engagement_type: Mapped[EngagementType] = mapped_column(
        pg_enum(EngagementType, "engagement_type"), nullable=False, default=EngagementType.NONE
    )

    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    hashtags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    # Hashtags conventionally go in the first comment to keep the caption readable.
    first_comment: Mapped[str | None] = mapped_column(Text)
    cta: Mapped[str | None] = mapped_column(Text)
    target_platforms: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    # Ordered — carousel item order is meaningful, and IG crops every item to the first one's ratio.
    asset_ids: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    # True when no *cleared* asset could be found. Such a draft cannot be scheduled until a human
    # supplies one (03-COMPLIANCE-AND-GUARDRAILS.md).
    needs_manual_asset: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # model, prompt_version, token usage, scoring rationale — how this draft came to exist.
    generation_meta: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    status: Mapped[DraftStatus] = mapped_column(
        pg_enum(DraftStatus, "draft_status"), nullable=False, default=DraftStatus.DRAFT
    )
    compliance_status: Mapped[ComplianceStatus] = mapped_column(
        pg_enum(ComplianceStatus, "compliance_status"),
        nullable=False,
        default=ComplianceStatus.UNCHECKED,
    )
    compliance_report: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    # Scheduling *intent*, set at approval time. Phase 4 turns this into real publish jobs; on its own
    # it publishes nothing.
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    campaign: Mapped[Campaign | None] = relationship(back_populates="drafts")

    @property
    def is_publishable(self) -> bool:
        """A draft may only move toward a platform when compliance passed and it has media.

        Fails closed: anything unchecked is treated as not publishable.
        """
        return (
            self.compliance_status is ComplianceStatus.PASSED
            and not self.needs_manual_asset
            and bool(self.asset_ids)
        )
