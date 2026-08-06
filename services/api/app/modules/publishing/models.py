"""`publish_jobs` and `media_uploads`.

One job is one approved draft going to one platform. Splitting per platform matters: Instagram can
succeed while TikTok is rate-limited, and a single combined record would have to lie about one of them.

Every job carries an `idempotency_key`. Publishing is the one operation in this system that cannot be
undone — a duplicate post is visible to the client's customers — so retry safety is designed in rather
than hoped for (`04-EXTERNAL-INTEGRATIONS.md`, `PHASE-4` task 18).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.modules.integrations.models import Platform


class PublishJobStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    #: Media accepted by the platform but not yet live — the middle of a container flow.
    CONTAINER_CREATED = "container_created"
    PUBLISHED = "published"
    FAILED = "failed"
    CANCELLED = "cancelled"
    #: Held because the account is rate-limited or circuit-broken; picked up again later.
    THROTTLED = "throttled"


class PublishMode(StrEnum):
    """How a post reaches the platform.

    TikTok's two-gate model makes this necessary: base app review only unlocks upload-to-inbox, and
    public direct posting needs a second audit that takes weeks. Inbox is the shipping default.
    """

    DIRECT = "direct"
    INBOX = "inbox"


#: Statuses from which a job may still be retried by a human.
RETRYABLE_STATUSES = frozenset({PublishJobStatus.FAILED, PublishJobStatus.THROTTLED})

#: Statuses that mean the platform has the post; re-running must never create a second one.
COMPLETED_STATUSES = frozenset({PublishJobStatus.PUBLISHED, PublishJobStatus.CANCELLED})


class PublishJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "publish_jobs"
    __table_args__ = (
        # The database-level guarantee behind idempotency: the same logical job cannot exist twice.
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_publish_jobs_org_idempotency_key"
        ),
        Index("ix_publish_jobs_status_scheduled", "status", "scheduled_for"),
        Index("ix_publish_jobs_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("post_drafts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[Platform] = mapped_column(pg_enum(Platform, "platform"), nullable=False)
    platform_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_accounts.id", ondelete="SET NULL")
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[PublishJobStatus] = mapped_column(
        pg_enum(PublishJobStatus, "publish_job_status"),
        nullable=False,
        default=PublishJobStatus.QUEUED,
    )
    mode: Mapped[PublishMode] = mapped_column(
        pg_enum(PublishMode, "publish_mode"), nullable=False, default=PublishMode.DIRECT
    )
    # Containers expire 24h after creation, so this is short-lived state, not a permanent id.
    external_container_id: Mapped[str | None] = mapped_column(String(255))
    #: Child container ids for a carousel, kept so a mid-flow failure can reuse finished children
    #: instead of orphaning them and paying for the uploads twice.
    external_child_ids: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    external_post_id: Mapped[str | None] = mapped_column(String(255))
    permalink: Mapped[str | None] = mapped_column(String(1024))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Run the whole flow except the final publish call. This is the controlled go-live path from
    #: `PHASE-4` task 8 — prove the media, the caption, and the credentials work before anything is
    #: visible to the client's customers.
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)

    media_uploads: Mapped[list[MediaUpload]] = relationship(
        back_populates="publish_job", cascade="all, delete-orphan"
    )

    @property
    def is_complete(self) -> bool:
        return self.status in COMPLETED_STATUSES

    @property
    def already_published(self) -> bool:
        """The single most important guard in the system: has the platform already got this post?"""
        return self.status is PublishJobStatus.PUBLISHED or bool(self.external_post_id)


class MediaUpload(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A record that an asset was exposed at a public URL for a specific publish.

    Meta and TikTok *pull* media from a URL, so the URL used for each publish is worth keeping: when a
    post renders wrong, the first question is always which file the platform actually fetched.
    """

    __tablename__ = "media_uploads"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("assets.id", ondelete="SET NULL")
    )
    publish_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publish_jobs.id", ondelete="CASCADE"), index=True
    )
    cdn_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    publish_job: Mapped[PublishJob | None] = relationship(back_populates="media_uploads")
