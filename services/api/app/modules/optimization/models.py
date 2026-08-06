"""Phase 6 tables: what the system has learned, and what it is doing about it.

Four tables, and the split between them is the whole design:

* `performance_rollups` — **observations**. Aggregated engagement by dimension, with sample sizes.
  Recomputed from `post_insights` on a schedule; never hand-edited.
* `scoring_adjustments` — **actions**, derived from those observations. One row per thing the system is
  biasing, each carrying the sentence that justifies it and an `enabled` flag a human can flip. This is
  what makes the learning explainable and overridable rather than a black box (`PHASE-6` gotchas).
* `prompt_refinements` — versioned guidance derived from what reviewers actually edit, so the
  approval-without-edits rate can be tracked against a specific prompt version.
* `comment_replies` — a suggested public reply and its approval state. Nothing here reaches a platform
  without a human pressing send, exactly like a post.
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
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.modules.generation.models import ComplianceStatus


class RollupDimension(StrEnum):
    THEME = "theme"
    POST_TYPE = "post_type"
    ENGAGEMENT_TYPE = "engagement_type"
    POSTING_HOUR = "posting_hour"
    PRODUCT_CATEGORY = "product_category"


class ReplyStatus(StrEnum):
    #: Drafted by the model, waiting for a human.
    SUGGESTED = "suggested"
    #: A human approved it; the send is in flight or was skipped in dry run.
    APPROVED = "approved"
    SENT = "sent"
    REJECTED = "rejected"
    FAILED = "failed"


class PerformanceRollup(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Aggregated performance for one dimension value over one window."""

    __tablename__ = "performance_rollups"
    __table_args__ = (
        # A recompute of the same window replaces its rows rather than piling up duplicates.
        UniqueConstraint(
            "organization_id",
            "dimension",
            "dimension_value",
            "window_start",
            "window_end",
            name="uq_performance_rollups_window",
        ),
        Index("ix_performance_rollups_org_dimension", "organization_id", "dimension"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    dimension: Mapped[RollupDimension] = mapped_column(
        pg_enum(RollupDimension, "rollup_dimension"), nullable=False
    )
    dimension_value: Mapped[str] = mapped_column(String(120), nullable=False)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)

    avg_engagement_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    avg_reach: Mapped[int | None] = mapped_column(Integer)
    #: How many posts are behind the average. The single most important number here: without it an
    #: average of one post looks identical to an average of fifty (`PHASE-6` gotchas).
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ScoringAdjustment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One transparent, bounded nudge derived from the rollups.

    `factor` multiplies a score (or ranks a choice) — always inside a hard band, so optimization can
    tilt a decision but never dominate it. `reason` is the sentence shown to the operator; if a row
    cannot explain itself it has no business influencing what a real shop promotes.
    """

    __tablename__ = "scoring_adjustments"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "dimension", "dimension_value", name="uq_scoring_adjustments_value"
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    dimension: Mapped[RollupDimension] = mapped_column(
        pg_enum(RollupDimension, "rollup_dimension"), nullable=False
    )
    dimension_value: Mapped[str] = mapped_column(String(120), nullable=False)
    factor: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    window_start: Mapped[date | None] = mapped_column(Date)
    window_end: Mapped[date | None] = mapped_column(Date)

    #: A human can switch any adjustment off. Disabled rows are kept, not deleted, so the override is
    #: visible and survives the next recompute.
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    overridden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    overridden_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class PromptRefinement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Versioned generation guidance learned from human edits and rejections."""

    __tablename__ = "prompt_refinements"
    __table_args__ = (
        UniqueConstraint("organization_id", "version", name="uq_prompt_refinements_version"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    #: Date-and-counter, e.g. "2026-08-05.2". Stored on every draft it generated so quality can be
    #: compared across versions rather than asserted.
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: `[{"line": ..., "signal": ..., "count": n}]` — each line traceable to the feedback behind it.
    guidance: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    source_feedback_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Exactly one active version per organization, enforced by the service.
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class CommentReply(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A suggested reply to a public comment, and who did what with it.

    A reply is public content published by a licensed alcohol retailer, so it gets the same treatment
    as a post: compliance-checked, human-approved, audited.
    """

    __tablename__ = "comment_replies"
    __table_args__ = (
        Index("ix_comment_replies_org_status", "organization_id", "status"),
        Index("ix_comment_replies_comment", "comment_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    comment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("comments.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[ReplyStatus] = mapped_column(
        pg_enum(ReplyStatus, "reply_status"), nullable=False, default=ReplyStatus.SUGGESTED
    )
    #: What the model wrote. Kept even after an edit, so "how often do we rewrite the suggestion" is
    #: answerable — the same quality signal the generation loop uses.
    suggested_text: Mapped[str] = mapped_column(Text, nullable=False)
    #: What the human approved, if they changed it.
    final_text: Mapped[str | None] = mapped_column(Text)
    compliance_status: Mapped[ComplianceStatus] = mapped_column(
        pg_enum(ComplianceStatus, "compliance_status"),
        nullable=False,
        default=ComplianceStatus.UNCHECKED,
    )
    compliance_report: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    #: True when the model judged the comment needs a person, not a canned answer.
    escalate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_note: Mapped[str | None] = mapped_column(Text)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    external_reply_id: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)

    @property
    def text(self) -> str:
        """What would actually be posted."""
        return self.final_text or self.suggested_text

    @property
    def was_edited(self) -> bool:
        return (
            self.final_text is not None and self.final_text.strip() != self.suggested_text.strip()
        )
