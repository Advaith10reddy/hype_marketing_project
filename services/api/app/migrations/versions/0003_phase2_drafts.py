"""Phase 2 decision and generation

campaigns, post_drafts, decision_runs (02-DATA-MODEL.md § Phase 2 / Phase 3).

`campaigns` arrives here rather than with the rest of Phase 3 because `post_drafts.campaign_id`
needs the foreign key target to exist (see DECISIONS.md).

Revision ID: 0003_phase2_drafts
Revises: 0002_phase1_data
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_phase2_drafts"
down_revision: str | None = "0002_phase1_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)

CAMPAIGN_ORIGIN = postgresql.ENUM(
    "prompted", "holiday_auto", "event_auto", name="campaign_origin", create_type=False
)
CAMPAIGN_STATUS = postgresql.ENUM(
    "draft", "active", "completed", "cancelled", name="campaign_status", create_type=False
)
DRAFT_ORIGIN = postgresql.ENUM("auto", "prompted", name="draft_origin", create_type=False)
DRAFT_STATUS = postgresql.ENUM(
    "draft",
    "pending_dev_review",
    "pending_client_review",
    "approved",
    "rejected",
    "scheduled",
    "published",
    "failed",
    name="draft_status",
    create_type=False,
)
COMPLIANCE_STATUS = postgresql.ENUM(
    "unchecked", "passed", "failed", name="compliance_status", create_type=False
)
DECISION_RUN_STATUS = postgresql.ENUM(
    "success", "no_candidates", "failed", name="decision_run_status", create_type=False
)

# Reused from migration 0002 — created there, referenced here.
POST_TYPE = postgresql.ENUM(
    "single_image", "carousel", "reel", "video", "story", name="post_type", create_type=False
)
ENGAGEMENT_TYPE = postgresql.ENUM(
    "none",
    "caption_poll",
    "guess_price",
    "choose_this",
    "quiz",
    name="engagement_type",
    create_type=False,
)

NEW_ENUMS = (
    CAMPAIGN_ORIGIN,
    CAMPAIGN_STATUS,
    DRAFT_ORIGIN,
    DRAFT_STATUS,
    COMPLIANCE_STATUS,
    DECISION_RUN_STATUS,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in NEW_ENUMS:
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "campaigns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("origin", CAMPAIGN_ORIGIN, nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("status", CAMPAIGN_STATUS, nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_campaigns_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_campaigns")),
    )
    op.create_index(op.f("ix_campaigns_organization_id"), "campaigns", ["organization_id"])

    op.create_table(
        "post_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=True),
        sa.Column("origin", DRAFT_ORIGIN, nullable=False),
        sa.Column("theme_id", sa.Uuid(), nullable=True),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("post_type", POST_TYPE, nullable=False),
        sa.Column("engagement_type", ENGAGEMENT_TYPE, nullable=False),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column("hashtags", postgresql.JSONB(), nullable=False),
        sa.Column("first_comment", sa.Text(), nullable=True),
        sa.Column("cta", sa.Text(), nullable=True),
        sa.Column("target_platforms", postgresql.JSONB(), nullable=False),
        sa.Column("asset_ids", postgresql.JSONB(), nullable=False),
        sa.Column("needs_manual_asset", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("generation_meta", postgresql.JSONB(), nullable=False),
        sa.Column("status", DRAFT_STATUS, nullable=False),
        sa.Column("compliance_status", COMPLIANCE_STATUS, nullable=False),
        sa.Column("compliance_report", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_post_drafts_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            name=op.f("fk_post_drafts_campaign_id_campaigns"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"],
            ["themes.id"],
            name=op.f("fk_post_drafts_theme_id_themes"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_post_drafts_product_id_products"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_drafts")),
    )
    op.create_index(op.f("ix_post_drafts_organization_id"), "post_drafts", ["organization_id"])
    op.create_index(op.f("ix_post_drafts_campaign_id"), "post_drafts", ["campaign_id"])
    op.create_index(op.f("ix_post_drafts_product_id"), "post_drafts", ["product_id"])
    op.create_index("ix_post_drafts_org_status", "post_drafts", ["organization_id", "status"])
    op.create_index(
        "ix_post_drafts_org_target_date", "post_drafts", ["organization_id", "target_date"]
    )

    op.create_table(
        "decision_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("run_date", sa.Date(), nullable=False),
        sa.Column("candidates", postgresql.JSONB(), nullable=False),
        sa.Column("selected_product_id", sa.Uuid(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("status", DECISION_RUN_STATUS, nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_decision_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["selected_product_id"],
            ["products.id"],
            name=op.f("fk_decision_runs_selected_product_id_products"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_decision_runs")),
    )
    op.create_index(
        "ix_decision_runs_org_run_date", "decision_runs", ["organization_id", "run_date"]
    )


def downgrade() -> None:
    op.drop_table("decision_runs")
    op.drop_table("post_drafts")
    op.drop_table("campaigns")

    bind = op.get_bind()
    for enum_type in reversed(NEW_ENUMS):
        enum_type.drop(bind, checkfirst=True)
