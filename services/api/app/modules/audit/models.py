"""`audit_log` — the paper trail for a regulated category.

Append-only by convention: rows are never updated or deleted. Later phases add members to `AuditAction`
via `ALTER TYPE ... ADD VALUE` migrations (see DECISIONS.md).
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class AuditAction(StrEnum):
    # Phase 0
    USER_SIGNED_IN = "user_signed_in"
    WORKER_INVOKED = "worker_invoked"
    # Phase 3 — the human decisions that make up the regulated-category evidence trail.
    DRAFT_APPROVED = "draft_approved"
    DRAFT_REJECTED = "draft_rejected"
    DRAFT_EDITED = "draft_edited"
    DRAFT_CHANGES_REQUESTED = "draft_changes_requested"
    DRAFT_REGENERATED = "draft_regenerated"
    DRAFT_SCHEDULED = "draft_scheduled"
    COMPLIANCE_CHECKED = "compliance_checked"
    CAMPAIGN_CREATED = "campaign_created"
    # Phase 4 onward.
    POST_PUBLISHED = "post_published"
    # Phase 6 — public replies are public content, so they carry the same trail as a post, and the
    # optimization loop is audited too: "why did the system start favouring carousels" needs an answer.
    REPLY_SUGGESTED = "reply_suggested"
    REPLY_APPROVED = "reply_approved"
    REPLY_REJECTED = "reply_rejected"
    REPLY_SENT = "reply_sent"
    OPTIMIZATION_APPLIED = "optimization_applied"
    ADJUSTMENT_OVERRIDDEN = "adjustment_overridden"


class AuditLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    # Null when the actor is the system (a scheduled job, not a person).
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[AuditAction] = mapped_column(
        pg_enum(AuditAction, "audit_action"), nullable=False
    )
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
