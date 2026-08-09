"""Add encrypted per-organization AI provider configuration.

Revision ID: 0009_ai_configuration
Revises: 0008_automation_keys
Create Date: 2026-08-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_ai_configuration"
down_revision = "0008_automation_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_configurations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("openai_api_key", sa.String(length=16384), nullable=True),
        sa.Column("gemini_api_key", sa.String(length=16384), nullable=True),
        sa.Column("custom_api_key", sa.String(length=16384), nullable=True),
        sa.Column("vertex_service_account_json", sa.String(length=65535), nullable=True),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ai_configurations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_configurations")),
        sa.UniqueConstraint(
            "organization_id", name=op.f("uq_ai_configurations_organization_id")
        ),
    )
    op.create_index(
        op.f("ix_ai_configurations_organization_id"),
        "ai_configurations",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ai_configurations_organization_id"), table_name="ai_configurations"
    )
    op.drop_table("ai_configurations")
