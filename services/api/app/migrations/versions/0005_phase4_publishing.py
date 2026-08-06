"""Phase 4 publishing

publish_jobs, media_uploads, and the platform_accounts go-live/capability columns
(02-DATA-MODEL.md § Phase 4).

Revision ID: 0005_phase4_publishing
Revises: 0004_phase3_approvals
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_phase4_publishing"
down_revision: str | None = "0004_phase3_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)

PUBLISH_JOB_STATUS = postgresql.ENUM(
    "queued",
    "processing",
    "container_created",
    "published",
    "failed",
    "cancelled",
    "throttled",
    name="publish_job_status",
    create_type=False,
)
PUBLISH_MODE = postgresql.ENUM("direct", "inbox", name="publish_mode", create_type=False)

# Created in migration 0001.
PLATFORM = postgresql.ENUM(
    "instagram", "facebook", "tiktok", name="platform", create_type=False
)

NEW_ENUMS = (PUBLISH_JOB_STATUS, PUBLISH_MODE)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in NEW_ENUMS:
        enum_type.create(bind, checkfirst=True)

    # Go-live and capability flags. Both default to the safe position: dry run on, direct posting off.
    op.add_column(
        "platform_accounts",
        sa.Column("can_direct_post", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "platform_accounts",
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("platform_accounts", sa.Column("status_detail", sa.String(length=500), nullable=True))
    op.add_column("platform_accounts", sa.Column("last_checked_at", TIMESTAMP, nullable=True))

    op.create_table(
        "publish_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("post_draft_id", sa.Uuid(), nullable=False),
        sa.Column("platform", PLATFORM, nullable=False),
        sa.Column("platform_account_id", sa.Uuid(), nullable=True),
        sa.Column("scheduled_for", TIMESTAMP, nullable=False),
        sa.Column("status", PUBLISH_JOB_STATUS, nullable=False),
        sa.Column("mode", PUBLISH_MODE, nullable=False),
        sa.Column("external_container_id", sa.String(length=255), nullable=True),
        sa.Column("external_child_ids", postgresql.JSONB(), nullable=False),
        sa.Column("external_post_id", sa.String(length=255), nullable=True),
        sa.Column("permalink", sa.String(length=1024), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", postgresql.JSONB(), nullable=False),
        sa.Column("published_at", TIMESTAMP, nullable=True),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_publish_jobs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_draft_id"],
            ["post_drafts.id"],
            name=op.f("fk_publish_jobs_post_draft_id_post_drafts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["platform_account_id"],
            ["platform_accounts.id"],
            name=op.f("fk_publish_jobs_platform_account_id_platform_accounts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publish_jobs")),
        # The database-level idempotency guarantee.
        sa.UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_publish_jobs_org_idempotency_key"
        ),
    )
    op.create_index(op.f("ix_publish_jobs_post_draft_id"), "publish_jobs", ["post_draft_id"])
    op.create_index(
        "ix_publish_jobs_status_scheduled", "publish_jobs", ["status", "scheduled_for"]
    )
    op.create_index("ix_publish_jobs_org_status", "publish_jobs", ["organization_id", "status"])

    op.create_table(
        "media_uploads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("publish_job_id", sa.Uuid(), nullable=True),
        sa.Column("cdn_url", sa.String(length=1024), nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_media_uploads_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_media_uploads_asset_id_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["publish_job_id"],
            ["publish_jobs.id"],
            name=op.f("fk_media_uploads_publish_job_id_publish_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_uploads")),
    )
    op.create_index(op.f("ix_media_uploads_publish_job_id"), "media_uploads", ["publish_job_id"])


def downgrade() -> None:
    op.drop_table("media_uploads")
    op.drop_table("publish_jobs")

    op.drop_column("platform_accounts", "last_checked_at")
    op.drop_column("platform_accounts", "status_detail")
    op.drop_column("platform_accounts", "dry_run")
    op.drop_column("platform_accounts", "can_direct_post")

    bind = op.get_bind()
    for enum_type in reversed(NEW_ENUMS):
        enum_type.drop(bind, checkfirst=True)
