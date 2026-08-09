"""Connected social accounts, their (encrypted) tokens, and the outbound-call audit table.

Nothing writes to these tables in Phase 0 — they exist now because Phase 4 assumes they do, and because
retrofitting the token-encryption column type later would mean migrating live credentials.

The credentials here belong to **client-owned** platform accounts. We never store passwords, only tokens,
and only encrypted (`00-PROJECT-OVERVIEW.md`, `03-COMPLIANCE-AND-GUARDRAILS.md`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.core.crypto import EncryptedText
from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class Platform(StrEnum):
    INSTAGRAM = "instagram"
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"


class ExternalService(StrEnum):
    """Everything we call out to. Wider than `Platform` because the call audit covers the LLM,
    events, POS, and renderer providers too (`01-ARCHITECTURE.md` § Observability)."""

    INSTAGRAM = "instagram"
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"
    LLM = "llm"
    EVENTS = "events"
    POS = "pos"
    RENDERER = "renderer"


class PlatformAccountStatus(StrEnum):
    CONNECTED = "connected"
    EXPIRED = "expired"
    ERROR = "error"


class TokenType(StrEnum):
    SYSTEM_USER = "system_user"
    LONG_LIVED_USER = "long_lived_user"
    PAGE = "page"
    TIKTOK_OAUTH = "tiktok_oauth"


class ConfiguredAIProvider(StrEnum):
    ENVIRONMENT = "environment"
    OPENAI = "openai"
    GEMINI = "gemini"
    VERTEX = "vertex"
    CUSTOM = "custom"


class AIConfiguration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Encrypted per-organization model/provider configuration.

    Secret columns are transparently encrypted by :class:`EncryptedText`; API schemas expose only
    boolean configured flags. Non-secret provider options live in ``config`` so new model knobs do
    not require a schema migration every time a provider adds one.
    """

    __tablename__ = "ai_configurations"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ConfiguredAIProvider.ENVIRONMENT.value
    )
    # Ciphertext is larger than plaintext because each value carries an encrypted data key,
    # nonces, an authentication tag, and base64 encoding.
    openai_api_key: Mapped[str | None] = mapped_column(EncryptedText(16384))
    gemini_api_key: Mapped[str | None] = mapped_column(EncryptedText(16384))
    custom_api_key: Mapped[str | None] = mapped_column(EncryptedText(16384))
    vertex_service_account_json: Mapped[str | None] = mapped_column(EncryptedText(65535))
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)


class PlatformAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "platform_accounts"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "platform",
            "external_account_id",
            name="uq_platform_accounts_org_platform_external",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[Platform] = mapped_column(pg_enum(Platform, "platform"), nullable=False)
    # IG user id / FB page id / TikTok open id.
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    handle: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[PlatformAccountStatus] = mapped_column(
        pg_enum(PlatformAccountStatus, "platform_account_status"),
        nullable=False,
        default=PlatformAccountStatus.CONNECTED,
    )
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    # TikTok's second audit gates public posting. Until it passes, direct posts are forced to
    # SELF_ONLY by the platform, so we ship inbox mode and flip this only once audited
    # (`04-EXTERNAL-INTEGRATIONS.md` § The two-gate reality).
    can_direct_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Publish everything for this account as a dry run. The controlled go-live switch.
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Why the account was last marked expired or error, for the health panel.
    status_detail: Mapped[str | None] = mapped_column(String(500))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    credentials: Mapped[list[PlatformCredential]] = relationship(
        back_populates="platform_account", cascade="all, delete-orphan"
    )


class PlatformCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Token rows. The `*_encrypted` columns are envelope ciphertext at rest and plaintext in Python."""

    __tablename__ = "platform_credentials"

    platform_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("platform_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_type: Mapped[TokenType] = mapped_column(pg_enum(TokenType, "token_type"), nullable=False)
    access_token_encrypted: Mapped[str] = mapped_column(EncryptedText(4096), nullable=False)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(EncryptedText(4096))
    # Null for non-expiring system-user tokens.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)

    platform_account: Mapped[PlatformAccount] = relationship(back_populates="credentials")


class PlatformApiCall(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per outbound call. Invaluable when Meta/TikTok misbehave, and the basis for
    rate-limit accounting. `request_summary` must be redacted — never log tokens."""

    __tablename__ = "platform_api_calls"
    __table_args__ = (Index("ix_platform_api_calls_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[ExternalService] = mapped_column(
        pg_enum(ExternalService, "external_service"), nullable=False
    )
    endpoint: Mapped[str] = mapped_column(String(512), nullable=False)
    request_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    response_status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(128))
