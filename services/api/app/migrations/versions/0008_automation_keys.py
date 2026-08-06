"""Add idempotency keys for automated draft slots.

Revision ID: 0008_automation_keys
Revises: 0007_phase6_optimization
Create Date: 2026-08-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_automation_keys"
down_revision = "0007_phase6_optimization"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("post_drafts", sa.Column("automation_key", sa.String(length=120), nullable=True))
    op.create_unique_constraint(
        "uq_post_drafts_org_auto_key",
        "post_drafts",
        ["organization_id", "automation_key"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_post_drafts_org_auto_key", "post_drafts", type_="unique")
    op.drop_column("post_drafts", "automation_key")
