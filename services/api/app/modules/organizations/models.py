"""Tenant tables: `organizations` and `org_settings` (`02-DATA-MODEL.md` § Phase 0 / Core)."""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum

if TYPE_CHECKING:
    from app.modules.users.models import User


class OrganizationStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    legal_name: Mapped[str | None] = mapped_column(String(200))
    # Drives posting windows and what "day of week" means for the theme map — never assume UTC here.
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/Chicago")
    city: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str | None] = mapped_column(String(64))
    country: Mapped[str] = mapped_column(String(2), nullable=False, default="US")
    status: Mapped[OrganizationStatus] = mapped_column(
        pg_enum(OrganizationStatus, "organization_status"),
        nullable=False,
        default=OrganizationStatus.ACTIVE,
    )

    settings: Mapped[OrgSettings | None] = relationship(
        back_populates="organization", uselist=False, cascade="all, delete-orphan"
    )
    users: Mapped[list[User]] = relationship(back_populates="organization")


class OrgSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-org configuration. Everything tunable lives here, not in code (`config over code`)."""

    __tablename__ = "org_settings"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    posting_windows: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    scoring_weights: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    # Age/responsibility text and required hashtags. The compliance checker (Phase 3) reads these, so
    # they are tunable per org without a redeploy — see 03-COMPLIANCE-AND-GUARDRAILS.md.
    compliance_strings: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    client_approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_hashtags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)

    organization: Mapped[Organization] = relationship(back_populates="settings")
