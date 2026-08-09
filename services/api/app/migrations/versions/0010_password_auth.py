"""Add a password hash to users for database-backed authentication.

Nullable on purpose. Existing rows were provisioned under the external identity provider and have no
password; they stay in place, remain administrable, and simply cannot sign in until an administrator
sets one (`python -m app.seeds.set_password`). Backfilling a placeholder hash would have been the
worse choice — a shared or guessable credential on a live account.

Revision ID: 0010_password_auth
Revises: 0009_ai_configuration
Create Date: 2026-08-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_password_auth"
down_revision = "0009_ai_configuration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "password_hash")
