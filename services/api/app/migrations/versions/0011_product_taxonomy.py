"""Expand product families and backfill the two-column POS category mapping.

Revision ID: 0011_product_taxonomy
Revises: 0010_password_auth
Create Date: 2026-08-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_product_taxonomy"
down_revision: str | None = "0010_password_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_CATEGORIES = (
    "brandy",
    "mezcal",
    "cider",
    "liqueur",
    "sake_and_soju",
    "ready_to_drink",
    "vermouth",
    "moonshine",
    "non_alcoholic",
    "unclassified",
)


def upgrade() -> None:
    # PostgreSQL requires enum additions to be committed before the values can be used in an UPDATE.
    # Keep the old physical `other` label for migration safety; application code no longer exposes it.
    with op.get_context().autocommit_block():
        for category in NEW_CATEGORIES:
            op.execute(sa.text(f"ALTER TYPE product_category ADD VALUE IF NOT EXISTS '{category}'"))

    op.execute(
        sa.text(
            """
            WITH source AS (
                SELECT
                    id,
                    REGEXP_REPLACE(
                        UPPER(BTRIM(COALESCE(attributes->>'category_group_name', ''))),
                        '[^A-Z0-9]+', ' ', 'g'
                    ) AS group_name,
                    REGEXP_REPLACE(
                        UPPER(BTRIM(COALESCE(subcategory, ''))),
                        '[^A-Z0-9]+', ' ', 'g'
                    ) AS category_name
                FROM products
                WHERE attributes ? 'marketing_eligible' OR category::text = 'other'
            ), mapped AS (
                SELECT
                    id,
                    CASE
                        WHEN category_name IN (
                            'NON ALCOHOLIC', 'NON ALCOHLIC', 'NON ALCOHOLIC WINE'
                        ) THEN 'non_alcoholic'
                        WHEN group_name = 'WINE' THEN 'wine'
                        WHEN group_name = 'BEER' THEN 'beer'
                        WHEN group_name = 'LIQUOR' AND category_name IN (
                            'WHISKEY', 'WHISKY', 'BOURBON', 'BLENDED SCOTCH',
                            'SINGLE MALT SCOTCH', 'IRISH WHISKEY', 'CANADIAN WHISKEY',
                            'SCOTCH', 'RYE', 'RYE WHISKEY'
                        ) THEN 'whiskey'
                        WHEN group_name = 'LIQUOR' AND category_name = 'BRANDY' THEN 'brandy'
                        WHEN group_name = 'LIQUOR' AND category_name = 'TEQUILA' THEN 'tequila'
                        WHEN group_name = 'LIQUOR' AND category_name = 'MEZCAL' THEN 'mezcal'
                        WHEN group_name = 'LIQUOR' AND category_name = 'VODKA' THEN 'vodka'
                        WHEN group_name = 'LIQUOR' AND category_name = 'RUM' THEN 'rum'
                        WHEN group_name = 'LIQUOR' AND category_name = 'GIN' THEN 'gin'
                        WHEN group_name = 'LIQUOR' AND category_name IN (
                            'CREAM LIQUEUR', 'LIQUEUR', 'LIQUEURES CORDIALS', 'SCHNAPPS'
                        ) THEN 'liqueur'
                        WHEN group_name = 'LIQUOR' AND category_name = 'SAKE SOJU'
                            THEN 'sake_and_soju'
                        WHEN group_name = 'LIQUOR' AND category_name = 'PREMIXED DRINKS'
                            THEN 'ready_to_drink'
                        WHEN group_name = 'LIQUOR' AND category_name = 'VERMOUTH' THEN 'vermouth'
                        WHEN group_name = 'LIQUOR' AND category_name = 'MOONSHINE' THEN 'moonshine'
                        WHEN group_name = '' AND category_name = 'CIDER' THEN 'cider'
                        WHEN group_name = '' AND category_name IN ('READY TO DRINK', 'FRONT COOLER')
                            THEN 'ready_to_drink'
                        ELSE 'unclassified'
                    END AS category_value
                FROM source
            )
            UPDATE products AS product
            SET
                category = mapped.category_value::product_category,
                attributes = COALESCE(product.attributes, '{}'::jsonb) || jsonb_build_object(
                    'source_category_name', product.subcategory,
                    'source_category_group_name', product.attributes->>'category_group_name',
                    'marketing_eligible',
                        mapped.category_value NOT IN ('non_alcoholic', 'unclassified')
                )
            FROM mapped
            WHERE product.id = mapped.id
            """
        )
    )
    op.execute(sa.text("UPDATE themes SET focus_category = NULL WHERE focus_category::text = 'other'"))


def downgrade() -> None:
    values = ", ".join(f"'{category}'" for category in NEW_CATEGORIES)
    op.execute(
        sa.text(
            f"UPDATE themes SET focus_category = NULL WHERE focus_category::text IN ({values})"
        )
    )
    op.execute(
        sa.text(f"UPDATE products SET category = 'other' WHERE category::text IN ({values})")
    )
    # PostgreSQL cannot safely remove enum labels while columns still use the type. The extra labels
    # remain harmless after downgrade, as older application versions never emit them.
