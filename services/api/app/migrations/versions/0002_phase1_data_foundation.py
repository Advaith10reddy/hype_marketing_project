"""Phase 1 data foundation

products, ingestion_runs, inventory_snapshots, sales_records, themes, holidays, local_events, assets
(02-DATA-MODEL.md § Phase 1).

Revision ID: 0002_phase1_data
Revises: 0001_core_tables
Create Date: 2026-08-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase1_data"
down_revision: str | None = "0001_core_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime(timezone=True)

# create_type=False everywhere: the types are created once, explicitly, below. Several of them are used
# by more than one table (product_category by both products and themes), and letting create_table emit
# CREATE TYPE would try to create them twice.
PRODUCT_CATEGORY = postgresql.ENUM(
    "wine",
    "whiskey",
    "tequila",
    "vodka",
    "beer",
    "rum",
    "gin",
    "other",
    name="product_category",
    create_type=False,
)
INGESTION_SOURCE = postgresql.ENUM("csv", "pos_api", name="ingestion_source", create_type=False)
INGESTION_KIND = postgresql.ENUM("inventory", "sales", name="ingestion_kind", create_type=False)
INGESTION_STATUS = postgresql.ENUM(
    "success", "partial", "failed", name="ingestion_status", create_type=False
)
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
EVENT_SOURCE = postgresql.ENUM(
    "ticketmaster", "eventbrite", "manual", name="event_source", create_type=False
)
ASSET_TYPE = postgresql.ENUM("image", "video", name="asset_type", create_type=False)
ASSET_SOURCE = postgresql.ENUM(
    "official_brand",
    "client_shot",
    "scraped",
    "ai_generated",
    "templated",
    name="asset_source",
    create_type=False,
)
RIGHTS_STATUS = postgresql.ENUM(
    "cleared", "unverified", "internal_only", name="rights_status", create_type=False
)

ALL_ENUMS = (
    PRODUCT_CATEGORY,
    INGESTION_SOURCE,
    INGESTION_KIND,
    INGESTION_STATUS,
    POST_TYPE,
    ENGAGEMENT_TYPE,
    EVENT_SOURCE,
    ASSET_TYPE,
    ASSET_SOURCE,
    RIGHTS_STATUS,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in ALL_ENUMS:
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "products",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("category", PRODUCT_CATEGORY, nullable=False),
        sa.Column("subcategory", sa.String(length=120), nullable=True),
        sa.Column("brand", sa.String(length=200), nullable=True),
        sa.Column("region", sa.String(length=120), nullable=True),
        sa.Column("abv", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("size_ml", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("attributes", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_products_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint("organization_id", "sku", name="uq_products_organization_id_sku"),
    )
    op.create_index(op.f("ix_products_organization_id"), "products", ["organization_id"])
    op.create_index("ix_products_org_category", "products", ["organization_id", "category"])

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("kind", INGESTION_KIND, nullable=False),
        sa.Column("source", INGESTION_SOURCE, nullable=False),
        sa.Column("status", INGESTION_STATUS, nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=True),
        sa.Column("rows_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_detail", postgresql.JSONB(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ingestion_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_runs")),
        sa.UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_ingestion_runs_org_idempotency_key"
        ),
    )
    op.create_index(
        "ix_ingestion_runs_org_created", "ingestion_runs", ["organization_id", "created_at"]
    )

    op.create_table(
        "inventory_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("stock_on_hand", sa.Integer(), nullable=False),
        sa.Column("captured_at", TIMESTAMP, nullable=False),
        sa.Column("source", INGESTION_SOURCE, nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_inventory_snapshots_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_inventory_snapshots_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
            name=op.f("fk_inventory_snapshots_ingestion_run_id_ingestion_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_snapshots")),
    )
    op.create_index(
        "ix_inventory_snapshots_product_captured",
        "inventory_snapshots",
        ["product_id", "captured_at"],
    )
    op.create_index(
        "ix_inventory_snapshots_org_captured",
        "inventory_snapshots",
        ["organization_id", "captured_at"],
    )

    op.create_table(
        "sales_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", TIMESTAMP, nullable=False),
        sa.Column("period_end", TIMESTAMP, nullable=False),
        sa.Column("units_sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("revenue", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("source", INGESTION_SOURCE, nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_sales_records_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_sales_records_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
            name=op.f("fk_sales_records_ingestion_run_id_ingestion_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_records")),
        sa.UniqueConstraint(
            "product_id", "period_start", "period_end", name="uq_sales_records_product_period"
        ),
    )
    op.create_index("ix_sales_records_product_period", "sales_records", ["product_id", "period_start"])
    op.create_index("ix_sales_records_org_period", "sales_records", ["organization_id", "period_start"])

    op.create_table(
        "themes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("day_of_week", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("focus_category", PRODUCT_CATEGORY, nullable=True),
        sa.Column("default_post_type", POST_TYPE, nullable=True),
        sa.Column("default_engagement_type", ENGAGEMENT_TYPE, nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_themes_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_themes")),
        sa.UniqueConstraint("organization_id", "day_of_week", name="uq_themes_org_day_of_week"),
    )
    op.create_index(op.f("ix_themes_organization_id"), "themes", ["organization_id"])

    op.create_table(
        "holidays",
        sa.Column("id", sa.Uuid(), nullable=False),
        # Null = shared default, available to every org.
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("observed_on", sa.Date(), nullable=False),
        sa.Column("relevance", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_holidays_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_holidays")),
        sa.UniqueConstraint(
            "organization_id", "slug", "observed_on", name="uq_holidays_org_slug_observed_on"
        ),
    )
    op.create_index(op.f("ix_holidays_organization_id"), "holidays", ["organization_id"])
    op.create_index("ix_holidays_observed_on", "holidays", ["observed_on"])

    op.create_table(
        "local_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=400), nullable=False),
        sa.Column("starts_at", TIMESTAMP, nullable=False),
        sa.Column("ends_at", TIMESTAMP, nullable=True),
        sa.Column("venue", sa.String(length=300), nullable=True),
        sa.Column("distance_km", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("category", sa.String(length=120), nullable=True),
        sa.Column("source", EVENT_SOURCE, nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("raw", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_local_events_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_local_events")),
        sa.UniqueConstraint(
            "organization_id", "source", "external_id", name="uq_local_events_org_source_external"
        ),
    )
    op.create_index(
        "ix_local_events_org_starts_at", "local_events", ["organization_id", "starts_at"]
    )

    op.create_table(
        "assets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("type", ASSET_TYPE, nullable=False),
        sa.Column("storage_url", sa.String(length=1024), nullable=False),
        sa.Column("thumbnail_url", sa.String(length=1024), nullable=True),
        sa.Column("storage_path", sa.String(length=1024), nullable=True),
        sa.Column("source", ASSET_SOURCE, nullable=False),
        sa.Column("rights_status", RIGHTS_STATUS, nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_s", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("tags", postgresql.JSONB(), nullable=False),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("created_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TIMESTAMP, server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_assets_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_assets_product_id_products"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
    )
    op.create_index(op.f("ix_assets_organization_id"), "assets", ["organization_id"])
    op.create_index("ix_assets_org_product", "assets", ["organization_id", "product_id"])
    op.create_index("ix_assets_org_rights", "assets", ["organization_id", "rights_status"])


def downgrade() -> None:
    op.drop_table("assets")
    op.drop_table("local_events")
    op.drop_table("holidays")
    op.drop_table("themes")
    op.drop_table("sales_records")
    op.drop_table("inventory_snapshots")
    op.drop_table("ingestion_runs")
    op.drop_table("products")

    bind = op.get_bind()
    for enum_type in reversed(ALL_ENUMS):
        enum_type.drop(bind, checkfirst=True)
