"""Add safe, deduplicated SerpApi event discovery fields.

Revision ID: 0012_serp_events
Revises: 0011_product_taxonomy
Create Date: 2026-08-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_serp_events"
down_revision: str | None = "0011_product_taxonomy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_SAFETY_STATUS = postgresql.ENUM(
    "approved",
    "rejected",
    "manual_review",
    name="event_safety_status",
    create_type=False,
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(sa.text("ALTER TYPE event_source ADD VALUE IF NOT EXISTS 'serpapi'"))

    EVENT_SAFETY_STATUS.create(op.get_bind(), checkfirst=True)
    op.add_column("local_events", sa.Column("fingerprint", sa.String(64), nullable=True))
    op.add_column(
        "local_events",
        sa.Column("marketing_eligible", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "local_events",
        sa.Column(
            "safety_status",
            EVENT_SAFETY_STATUS,
            server_default="manual_review",
            nullable=False,
        ),
    )
    op.add_column(
        "local_events",
        sa.Column(
            "relevance", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
    )
    op.add_column(
        "local_events", sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "local_events", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "local_events",
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    # Automated legacy providers remain for audit but cannot enter decisioning. Manual events require
    # an explicit approval path before they become eligible.
    op.execute(
        sa.text(
            "UPDATE local_events SET active = false, marketing_eligible = false "
            "WHERE source::text IN ('ticketmaster', 'eventbrite')"
        )
    )
    op.create_unique_constraint(
        "uq_local_events_org_fingerprint", "local_events", ["organization_id", "fingerprint"]
    )
    op.create_index(
        "ix_local_events_org_active_starts_at",
        "local_events",
        ["organization_id", "active", "starts_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_local_events_org_active_starts_at", table_name="local_events")
    op.drop_constraint("uq_local_events_org_fingerprint", "local_events", type_="unique")
    for column in (
        "active",
        "last_seen_at",
        "first_seen_at",
        "relevance",
        "safety_status",
        "marketing_eligible",
        "fingerprint",
    ):
        op.drop_column("local_events", column)
    EVENT_SAFETY_STATUS.drop(op.get_bind(), checkfirst=True)
    # PostgreSQL enums cannot safely remove `serpapi`; older code simply never emits it.
