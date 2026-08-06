"""Phase 0 core tables

organizations, users, org_settings, platform_accounts, platform_credentials, platform_api_calls,
audit_log (02-DATA-MODEL.md § Phase 0 / Core).

Revision ID: 0001_core_tables
Revises:
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_core_tables"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORGANIZATION_STATUS = sa.Enum("active", "paused", name="organization_status")
USER_ROLE = sa.Enum(
    "dev_admin", "dev_reviewer", "client_admin", "client_viewer", name="user_role"
)
PLATFORM = sa.Enum("instagram", "facebook", "tiktok", name="platform")
PLATFORM_ACCOUNT_STATUS = sa.Enum("connected", "expired", "error", name="platform_account_status")
TOKEN_TYPE = sa.Enum(
    "system_user", "long_lived_user", "page", "tiktok_oauth", name="token_type"
)
EXTERNAL_SERVICE = sa.Enum(
    "instagram", "facebook", "tiktok", "llm", "events", "pos", "renderer", name="external_service"
)
AUDIT_ACTION = sa.Enum(
    "user_signed_in",
    "worker_invoked",
    "draft_approved",
    "draft_rejected",
    "draft_edited",
    "post_published",
    "campaign_created",
    name="audit_action",
)

TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("legal_name", sa.String(length=200), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("state", sa.String(length=64), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("status", ORGANIZATION_STATUS, nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("role", USER_ROLE, nullable=False),
        sa.Column("auth_provider_id", sa.String(length=255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_users_organization_id_organizations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index(op.f("ix_users_organization_id"), "users", ["organization_id"])
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_auth_provider_id"), "users", ["auth_provider_id"], unique=True)

    op.create_table(
        "org_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("posting_windows", postgresql.JSONB(), nullable=False),
        sa.Column("scoring_weights", postgresql.JSONB(), nullable=False),
        sa.Column("compliance_strings", postgresql.JSONB(), nullable=False),
        sa.Column(
            "client_approval_required", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("default_hashtags", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_org_settings_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_settings")),
        sa.UniqueConstraint("organization_id", name=op.f("uq_org_settings_organization_id")),
    )

    op.create_table(
        "platform_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("platform", PLATFORM, nullable=False),
        sa.Column("external_account_id", sa.String(length=128), nullable=False),
        sa.Column("handle", sa.String(length=128), nullable=True),
        sa.Column("status", PLATFORM_ACCOUNT_STATUS, nullable=False),
        sa.Column("meta", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_platform_accounts_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_accounts")),
        sa.UniqueConstraint(
            "organization_id",
            "platform",
            "external_account_id",
            name="uq_platform_accounts_org_platform_external",
        ),
    )
    op.create_index(
        op.f("ix_platform_accounts_organization_id"), "platform_accounts", ["organization_id"]
    )

    op.create_table(
        "platform_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("platform_account_id", sa.Uuid(), nullable=False),
        sa.Column("token_type", TOKEN_TYPE, nullable=False),
        # Envelope ciphertext, never a raw token — see app/core/crypto.py.
        sa.Column("access_token_encrypted", sa.String(length=4096), nullable=False),
        sa.Column("refresh_token_encrypted", sa.String(length=4096), nullable=True),
        sa.Column("expires_at", TIMESTAMP, nullable=True),
        sa.Column("scopes", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["platform_account_id"],
            ["platform_accounts.id"],
            name=op.f("fk_platform_credentials_platform_account_id_platform_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_credentials")),
    )
    op.create_index(
        op.f("ix_platform_credentials_platform_account_id"),
        "platform_credentials",
        ["platform_account_id"],
    )

    op.create_table(
        "platform_api_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("platform", EXTERNAL_SERVICE, nullable=False),
        sa.Column("endpoint", sa.String(length=512), nullable=False),
        sa.Column("request_summary", postgresql.JSONB(), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_platform_api_calls_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_api_calls")),
    )
    op.create_index(
        "ix_platform_api_calls_org_created",
        "platform_api_calls",
        ["organization_id", "created_at"],
    )

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("action", AUDIT_ACTION, nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_audit_log_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_audit_log_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index("ix_audit_log_org_created", "audit_log", ["organization_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_log_org_created", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("ix_platform_api_calls_org_created", table_name="platform_api_calls")
    op.drop_table("platform_api_calls")
    op.drop_index(
        op.f("ix_platform_credentials_platform_account_id"), table_name="platform_credentials"
    )
    op.drop_table("platform_credentials")
    op.drop_index(op.f("ix_platform_accounts_organization_id"), table_name="platform_accounts")
    op.drop_table("platform_accounts")
    op.drop_table("org_settings")
    op.drop_index(op.f("ix_users_auth_provider_id"), table_name="users")
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_index(op.f("ix_users_organization_id"), table_name="users")
    op.drop_table("users")
    op.drop_table("organizations")

    bind = op.get_bind()
    for enum_type in (
        AUDIT_ACTION,
        EXTERNAL_SERVICE,
        TOKEN_TYPE,
        PLATFORM_ACCOUNT_STATUS,
        PLATFORM,
        USER_ROLE,
        ORGANIZATION_STATUS,
    ):
        enum_type.drop(bind, checkfirst=True)
