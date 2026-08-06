"""Phase 6 engagement optimization

performance_rollups, scoring_adjustments, prompt_refinements, comment_replies, and the Phase 6
audit actions (02-DATA-MODEL.md § Phase 6).

Revision ID: 0007_phase6_optimization
Revises: 0006_phase5_analytics
Create Date: 2026-08-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_phase6_optimization"
down_revision: str | None = "0006_phase5_analytics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)

ROLLUP_DIMENSION = postgresql.ENUM(
    "theme",
    "post_type",
    "engagement_type",
    "posting_hour",
    "product_category",
    name="rollup_dimension",
    create_type=False,
)
REPLY_STATUS = postgresql.ENUM(
    "suggested",
    "approved",
    "sent",
    "rejected",
    "failed",
    name="reply_status",
    create_type=False,
)

# Created in migration 0003.
COMPLIANCE_STATUS = postgresql.ENUM(
    "unchecked", "passed", "failed", name="compliance_status", create_type=False
)

NEW_ENUMS = (ROLLUP_DIMENSION, REPLY_STATUS)

#: Phase 6 actions added to the existing audit_action type. Postgres 12+ allows ADD VALUE inside a
#: transaction as long as the new value is not used in the same transaction.
NEW_AUDIT_ACTIONS = (
    "reply_suggested",
    "reply_approved",
    "reply_rejected",
    "reply_sent",
    "optimization_applied",
    "adjustment_overridden",
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in NEW_ENUMS:
        enum_type.create(bind, checkfirst=True)

    for value in NEW_AUDIT_ACTIONS:
        op.execute(f"ALTER TYPE audit_action ADD VALUE IF NOT EXISTS '{value}'")

    op.create_table(
        "performance_rollups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("dimension", ROLLUP_DIMENSION, nullable=False),
        sa.Column("dimension_value", sa.String(length=120), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=False),
        sa.Column("window_end", sa.Date(), nullable=False),
        sa.Column("avg_engagement_rate", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("avg_reach", sa.Integer(), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_performance_rollups_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_performance_rollups")),
        # A recompute of the same window replaces its rows rather than piling up duplicates.
        sa.UniqueConstraint(
            "organization_id",
            "dimension",
            "dimension_value",
            "window_start",
            "window_end",
            name="uq_performance_rollups_window",
        ),
    )
    op.create_index(
        "ix_performance_rollups_org_dimension",
        "performance_rollups",
        ["organization_id", "dimension"],
    )

    op.create_table(
        "scoring_adjustments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("dimension", ROLLUP_DIMENSION, nullable=False),
        sa.Column("dimension_value", sa.String(length=120), nullable=False),
        sa.Column("factor", sa.Numeric(precision=4, scale=3), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=True),
        sa.Column("window_end", sa.Date(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("overridden_at", TIMESTAMP, nullable=True),
        sa.Column("overridden_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_scoring_adjustments_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["overridden_by_user_id"],
            ["users.id"],
            name=op.f("fk_scoring_adjustments_overridden_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scoring_adjustments")),
        sa.UniqueConstraint(
            "organization_id", "dimension", "dimension_value", name="uq_scoring_adjustments_value"
        ),
    )

    op.create_table(
        "prompt_refinements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("guidance", postgresql.JSONB(), nullable=False),
        sa.Column("source_feedback_count", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_prompt_refinements_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prompt_refinements")),
        sa.UniqueConstraint("organization_id", "version", name="uq_prompt_refinements_version"),
    )

    op.create_table(
        "comment_replies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("comment_id", sa.Uuid(), nullable=False),
        sa.Column("status", REPLY_STATUS, nullable=False),
        sa.Column("suggested_text", sa.Text(), nullable=False),
        sa.Column("final_text", sa.Text(), nullable=True),
        sa.Column("compliance_status", COMPLIANCE_STATUS, nullable=False),
        sa.Column("compliance_report", postgresql.JSONB(), nullable=False),
        sa.Column("escalate", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("model_note", sa.Text(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("approved_at", TIMESTAMP, nullable=True),
        sa.Column("sent_at", TIMESTAMP, nullable=True),
        sa.Column("external_reply_id", sa.String(length=255), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_comment_replies_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["comments.id"],
            name=op.f("fk_comment_replies_comment_id_comments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_comment_replies_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comment_replies")),
    )
    op.create_index(
        "ix_comment_replies_org_status", "comment_replies", ["organization_id", "status"]
    )
    op.create_index("ix_comment_replies_comment", "comment_replies", ["comment_id", "created_at"])


def downgrade() -> None:
    op.drop_table("comment_replies")
    op.drop_table("prompt_refinements")
    op.drop_table("scoring_adjustments")
    op.drop_table("performance_rollups")

    bind = op.get_bind()
    for enum_type in reversed(NEW_ENUMS):
        enum_type.drop(bind, checkfirst=True)

    # The audit_action values stay. Postgres cannot drop an enum member, and rewriting the type would
    # mean rewriting audit_log — the one table in the system that must never be rewritten.
