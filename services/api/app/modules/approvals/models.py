"""`approvals` and `generation_feedback`.

`approvals` is append-only: every decision a human makes on a draft is a new row, never an update.
For a regulated category the question "who approved this, when, and what did they change" must have an
answer that cannot be quietly rewritten.

`generation_feedback` captures what reviewers actually change and why. Phase 6 turns that into a
learning signal; Phase 3 just has to make sure it is recorded while the context still exists.
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.modules.generation.models import PostDraft


class ApprovalStage(StrEnum):
    DEV = "dev"
    CLIENT = "client"


class ApprovalDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    EDITED = "edited"
    REGENERATED = "regenerated"


class FeedbackSignal(StrEnum):
    EDITED_CAPTION = "edited_caption"
    EDITED_HASHTAGS = "edited_hashtags"
    EDITED_CTA = "edited_cta"
    SWAPPED_ASSET = "swapped_asset"
    REJECTED_TONE = "rejected_tone"
    REJECTED_COMPLIANCE = "rejected_compliance"
    REGENERATION_REQUESTED = "regeneration_requested"
    APPROVED_AS_IS = "approved_as_is"


class Approval(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approvals_draft_created", "post_draft_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[ApprovalStage] = mapped_column(
        pg_enum(ApprovalStage, "approval_stage"), nullable=False
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decision: Mapped[ApprovalDecision] = mapped_column(
        pg_enum(ApprovalDecision, "approval_decision"), nullable=False
    )
    # Free text from the reviewer. When they ask for a regeneration, this feeds the prompt.
    feedback: Mapped[str | None] = mapped_column(Text)
    # Before/after snapshot of whatever the human changed.
    edited_fields: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    post_draft: Mapped[PostDraft] = relationship()


class GenerationFeedback(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured learning signal from human edits and rejections (`02-DATA-MODEL.md` § Phase 6)."""

    __tablename__ = "generation_feedback"
    __table_args__ = (Index("ix_generation_feedback_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="SET NULL")
    )
    signal: Mapped[FeedbackSignal] = mapped_column(
        pg_enum(FeedbackSignal, "feedback_signal"), nullable=False
    )
    before: Mapped[str | None] = mapped_column(Text)
    after: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
