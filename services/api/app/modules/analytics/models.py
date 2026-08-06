"""Analytics and attribution tables.

`post_insights` is an **append-only time series**, not a mutable current-value row. A post's numbers
change as it matures, and overwriting them would destroy the only record of how it got there
(`PHASE-5` gotchas).

`comments` deliberately stores as little about the commenter as it can: platform data-retention rules
apply, the text is untrusted input to any LLM that reads it, and none of the product needs to know who
said something — only what was said and whether it needs a reply.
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
from app.modules.integrations.models import Platform


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class CommentIntent(StrEnum):
    QUESTION_PRICE = "question_price"
    QUESTION_STOCK = "question_stock"
    QUESTION_OTHER = "question_other"
    PRAISE = "praise"
    COMPLAINT = "complaint"
    SPAM = "spam"
    OTHER = "other"


#: Intents a human should answer. A price or stock question left hanging is a lost sale; a complaint
#: left hanging is worse.
NEEDS_REPLY_INTENTS = frozenset(
    {
        CommentIntent.QUESTION_PRICE,
        CommentIntent.QUESTION_STOCK,
        CommentIntent.QUESTION_OTHER,
        CommentIntent.COMPLAINT,
    }
)


class PostInsight(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One measurement of one post on one platform at one moment."""

    __tablename__ = "post_insights"
    __table_args__ = (
        Index("ix_post_insights_draft_captured", "post_draft_id", "captured_at"),
        Index("ix_post_insights_org_captured", "organization_id", "captured_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[Platform] = mapped_column(pg_enum(Platform, "platform"), nullable=False)
    external_post_id: Mapped[str] = mapped_column(String(255), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    reach: Mapped[int | None] = mapped_column(Integer)
    impressions: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments_count: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    saves: Mapped[int | None] = mapped_column(Integer)
    video_views: Mapped[int | None] = mapped_column(Integer)
    # Platform metric names and availability change constantly; keeping the payload means a new metric
    # is a backfill rather than lost history (`PHASE-5` gotchas).
    raw: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    @property
    def engagements(self) -> int:
        return sum(
            value or 0 for value in (self.likes, self.comments_count, self.shares, self.saves)
        )

    @property
    def engagement_rate(self) -> Decimal | None:
        """Engagements per person reached. `None` rather than zero when reach is unknown."""
        if not self.reach:
            return None
        return (Decimal(self.engagements) / Decimal(self.reach) * 100).quantize(Decimal("0.01"))


class Comment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "comments"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "platform", "external_comment_id", name="uq_comments_org_external"
        ),
        Index("ix_comments_org_needs_reply", "organization_id", "needs_reply"),
        Index("ix_comments_draft_posted", "post_draft_id", "posted_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="CASCADE")
    )
    platform: Mapped[Platform] = mapped_column(pg_enum(Platform, "platform"), nullable=False)
    external_comment_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Minimal PII: a handle so a reply can be addressed, and nothing else about the person.
    author_handle: Mapped[str | None] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text, nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Null until classified; classification is a separate job so collection never blocks on the LLM.
    sentiment: Mapped[Sentiment | None] = mapped_column(pg_enum(Sentiment, "sentiment"))
    intent: Mapped[CommentIntent | None] = mapped_column(pg_enum(CommentIntent, "comment_intent"))
    needs_reply: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    replied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PromoCode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A code tied to a post or campaign. The only attribution signal here that is genuinely causal:
    someone had to see the post to know the code."""

    __tablename__ = "promo_codes"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_promo_codes_org_code"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    post_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="SET NULL")
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    discount: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)


class PromoRedemption(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "promo_redemptions"
    __table_args__ = (
        # Matching runs repeatedly over the same sales data, so the order reference is the dedupe key.
        UniqueConstraint("promo_code_id", "order_ref", name="uq_promo_redemptions_code_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    promo_code_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("promo_codes.id", ondelete="CASCADE"), nullable=False
    )
    redeemed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    order_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))


class LinkClick(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A click through the short-link redirector. Stores no visitor identity."""

    __tablename__ = "link_clicks"
    __table_args__ = (Index("ix_link_clicks_org_clicked", "organization_id", "clicked_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    post_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="SET NULL")
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    short_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    utm: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    clicked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ShortLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The target a short code resolves to. Separate from the clicks so the destination can change
    without rewriting history."""

    __tablename__ = "short_links"
    __table_args__ = (UniqueConstraint("short_code", name="uq_short_links_short_code"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    short_code: Mapped[str] = mapped_column(String(32), nullable=False)
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    post_draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("post_drafts.id", ondelete="SET NULL")
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    utm: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)


class FollowerSnapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "follower_snapshots"
    __table_args__ = (
        Index("ix_follower_snapshots_account_captured", "platform_account_id", "captured_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    platform_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("platform_accounts.id", ondelete="CASCADE"), nullable=False
    )
    followers: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
