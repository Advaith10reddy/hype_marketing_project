"""Phase 3 approvals

approvals, generation_feedback, post_drafts.scheduled_for, and the new audit actions
(02-DATA-MODEL.md § Phase 3 / Phase 6).

Revision ID: 0004_phase3_approvals
Revises: 0003_phase2_drafts
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_phase3_approvals"
down_revision: str | None = "0003_phase2_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)

APPROVAL_STAGE = postgresql.ENUM("dev", "client", name="approval_stage", create_type=False)
APPROVAL_DECISION = postgresql.ENUM(
    "approved",
    "rejected",
    "changes_requested",
    "edited",
    "regenerated",
    name="approval_decision",
    create_type=False,
)
FEEDBACK_SIGNAL = postgresql.ENUM(
    "edited_caption",
    "edited_hashtags",
    "edited_cta",
    "swapped_asset",
    "rejected_tone",
    "rejected_compliance",
    "regeneration_requested",
    "approved_as_is",
    name="feedback_signal",
    create_type=False,
)

NEW_ENUMS = (APPROVAL_STAGE, APPROVAL_DECISION, FEEDBACK_SIGNAL)

#: Phase 3 human actions added to the existing audit_action type. Postgres 12+ allows ADD VALUE
#: inside a transaction as long as the new value is not used in the same transaction.
NEW_AUDIT_ACTIONS = (
    "draft_changes_requested",
    "draft_regenerated",
    "draft_scheduled",
    "compliance_checked",
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in NEW_ENUMS:
        enum_type.create(bind, checkfirst=True)

    for value in NEW_AUDIT_ACTIONS:
        op.execute(f"ALTER TYPE audit_action ADD VALUE IF NOT EXISTS '{value}'")

    op.add_column("post_drafts", sa.Column("scheduled_for", TIMESTAMP, nullable=True))

    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("post_draft_id", sa.Uuid(), nullable=False),
        sa.Column("stage", APPROVAL_STAGE, nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("decision", APPROVAL_DECISION, nullable=False),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("edited_fields", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_approvals_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_draft_id"],
            ["post_drafts.id"],
            name=op.f("fk_approvals_post_draft_id_post_drafts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_approvals_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approvals")),
    )
    op.create_index("ix_approvals_draft_created", "approvals", ["post_draft_id", "created_at"])

    op.create_table(
        "generation_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("post_draft_id", sa.Uuid(), nullable=True),
        sa.Column("signal", FEEDBACK_SIGNAL, nullable=False),
        sa.Column("before", sa.Text(), nullable=True),
        sa.Column("after", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_generation_feedback_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_draft_id"],
            ["post_drafts.id"],
            name=op.f("fk_generation_feedback_post_draft_id_post_drafts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generation_feedback")),
    )
    op.create_index(
        "ix_generation_feedback_org_created", "generation_feedback", ["organization_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_table("generation_feedback")
    op.drop_table("approvals")
    op.drop_column("post_drafts", "scheduled_for")

    bind = op.get_bind()
    for enum_type in reversed(NEW_ENUMS):
        enum_type.drop(bind, checkfirst=True)

    # Postgres cannot remove a value from an enum type; the added audit actions stay. Harmless —
    # they are simply unused after a downgrade.
