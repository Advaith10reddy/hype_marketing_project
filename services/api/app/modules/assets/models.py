"""`assets` — the image/video library.

Two rules from `03-COMPLIANCE-AND-GUARDRAILS.md` that this table exists to enforce:

1. **Only `rights_status='cleared'` may ever be published.** `scraped` and `unverified` are internal
   reference only — publishing a scraped brand image from a commercial account is a copyright and
   takedown risk, not a technicality.
2. **`storage_url` must be publicly reachable.** Meta and TikTok *pull* media from a URL; they do not
   accept uploads.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class AssetType(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class AssetSource(StrEnum):
    OFFICIAL_BRAND = "official_brand"
    CLIENT_SHOT = "client_shot"
    SCRAPED = "scraped"
    AI_GENERATED = "ai_generated"
    TEMPLATED = "templated"


class RightsStatus(StrEnum):
    CLEARED = "cleared"
    UNVERIFIED = "unverified"
    INTERNAL_ONLY = "internal_only"


#: The only rights status that may reach a platform. Used by the Phase 3 compliance checker.
PUBLISHABLE_RIGHTS_STATUSES = frozenset({RightsStatus.CLEARED})

#: Sources we prefer for published creative, in order.
PREFERRED_SOURCES = (AssetSource.OFFICIAL_BRAND, AssetSource.CLIENT_SHOT, AssetSource.TEMPLATED)


class Asset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "assets"
    __table_args__ = (
        Index("ix_assets_org_product", "organization_id", "product_id"),
        Index("ix_assets_org_rights", "organization_id", "rights_status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Null for generic/lifestyle imagery that isn't about one bottle.
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL")
    )
    type: Mapped[AssetType] = mapped_column(pg_enum(AssetType, "asset_type"), nullable=False)
    storage_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    thumbnail_url: Mapped[str | None] = mapped_column(String(1024))
    # Object key within the bucket — what we need to delete or re-sign it later.
    storage_path: Mapped[str | None] = mapped_column(String(1024))
    source: Mapped[AssetSource] = mapped_column(
        pg_enum(AssetSource, "asset_source"), nullable=False
    )
    rights_status: Mapped[RightsStatus] = mapped_column(
        pg_enum(RightsStatus, "rights_status"), nullable=False, default=RightsStatus.UNVERIFIED
    )
    filename: Mapped[str | None] = mapped_column(String(512))
    content_type: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_s: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    tags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    notes: Mapped[str | None] = mapped_column(String(1000))

    @property
    def is_publishable(self) -> bool:
        """Whether this asset may be attached to a publishable draft. Fail closed."""
        return self.rights_status in PUBLISHABLE_RIGHTS_STATUSES
