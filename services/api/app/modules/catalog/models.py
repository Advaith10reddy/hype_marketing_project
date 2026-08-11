"""`products` — the SKUs the decision engine ranks (`02-DATA-MODEL.md` § Phase 1).

`attributes` is deliberately open-ended: tasting notes, awards, pairings, anything the LLM can use to
write a caption worth reading (Phase 1 gotchas). Treat everything in it as *untrusted data* at
generation time — it must never be able to act as an instruction (`03-COMPLIANCE-AND-GUARDRAILS.md`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class ProductCategory(StrEnum):
    WINE = "wine"
    WHISKEY = "whiskey"
    BRANDY = "brandy"
    TEQUILA = "tequila"
    MEZCAL = "mezcal"
    VODKA = "vodka"
    BEER = "beer"
    CIDER = "cider"
    RUM = "rum"
    GIN = "gin"
    LIQUEUR = "liqueur"
    SAKE_AND_SOJU = "sake_and_soju"
    READY_TO_DRINK = "ready_to_drink"
    VERMOUTH = "vermouth"
    MOONSHINE = "moonshine"
    NON_ALCOHOLIC = "non_alcoholic"
    UNCLASSIFIED = "unclassified"


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("organization_id", "sku", name="uq_products_organization_id_sku"),
        Index("ix_products_org_category", "organization_id", "category"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[ProductCategory] = mapped_column(
        pg_enum(ProductCategory, "product_category"), nullable=False
    )
    subcategory: Mapped[str | None] = mapped_column(String(120))
    brand: Mapped[str | None] = mapped_column(String(200))
    region: Mapped[str | None] = mapped_column(String(120))
    abv: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    size_ml: Mapped[int | None] = mapped_column(Integer)
    # Money is Numeric/Decimal, never float (CONVENTIONS.md).
    cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    @property
    def margin(self) -> Decimal | None:
        """Absolute margin. Computed rather than stored — one less column to keep truthful."""
        if self.price is None or self.cost is None:
            return None
        return self.price - self.cost

    @property
    def margin_pct(self) -> Decimal | None:
        """Margin as a percentage of price. `None` rather than a divide-by-zero on a free item."""
        margin = self.margin
        if margin is None or not self.price:
            return None
        return (margin / self.price * Decimal(100)).quantize(Decimal("0.01"))
