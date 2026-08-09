"""`users` — everyone who logs in, agency staff and client staff alike.

Roles are transferable by design: at handover the `dev_admin`/`dev_reviewer` rows are reassigned to
client staff with no code change (`05-OWNERSHIP-AND-HANDOVER.md`).
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.db import Base, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum

if TYPE_CHECKING:
    from app.modules.organizations.models import Organization


class UserRole(StrEnum):
    DEV_ADMIN = "dev_admin"
    DEV_REVIEWER = "dev_reviewer"
    CLIENT_ADMIN = "client_admin"
    CLIENT_VIEWER = "client_viewer"


DEV_ROLES = frozenset({UserRole.DEV_ADMIN, UserRole.DEV_REVIEWER})
CLIENT_ROLES = frozenset({UserRole.CLIENT_ADMIN, UserRole.CLIENT_VIEWER})


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    # Nullable only for internal super-admins who span orgs (02-DATA-MODEL.md).
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL"), index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[UserRole] = mapped_column(pg_enum(UserRole, "user_role"), nullable=False)
    # Argon2id hash of the sign-in password, parameters included. Null for a provisioned account that
    # has not been given a password yet — such a row is reachable by an administrator but cannot log
    # in, which is the safe default for a control room.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # Retained for the local `Bearer dev:<subject>` bypass and for historical rows created under the
    # external-identity-provider flow. Not part of password authentication.
    auth_provider_id: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    organization: Mapped[Organization | None] = relationship(back_populates="users")

    @property
    def is_dev(self) -> bool:
        return self.role in DEV_ROLES

    @property
    def is_client(self) -> bool:
        return self.role in CLIENT_ROLES
