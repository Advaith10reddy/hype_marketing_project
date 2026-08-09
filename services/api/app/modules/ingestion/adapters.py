"""POS adapters.

`04-EXTERNAL-INTEGRATIONS.md`: CSV import ships first because it works for *any* POS and unblocks
everything else. Concrete POS adapters land later against the same interface, so wiring the client's
actual till system is a drop-in rather than a rewrite.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.modules.ingestion import csv_utils
from app.modules.ingestion.csv_utils import RowError

# Column aliases seen in the wild. Add to these rather than asking the client to reshape their export.
INVENTORY_COLUMNS: dict[str, tuple[str, ...]] = {
    "sku": ("sku", "item_number", "item_id", "product_code", "upc", "barcode"),
    "stock_on_hand": (
        "stock_on_hand",
        "stock",
        "quantity",
        "qty",
        "qty_on_hand",
        "on_hand",
        "count",
    ),
}
INVENTORY_OPTIONAL: dict[str, tuple[str, ...]] = {
    "captured_at": ("captured_at", "as_of", "date", "snapshot_date", "timestamp"),
    "stock_code": ("stock_code", "item_number", "product_code", "upc", "barcode"),
    "name": ("name", "description", "product_name", "item_name", "title"),
    "category": ("category_name", "category"),
    "category_group": ("category_group_name", "category_group"),
    "size": ("size", "size_ml"),
    "cost": ("unit_cost", "cost"),
    "price": ("unit_price", "price"),
    "supplier": ("supplier_name", "supplier", "vendor"),
}

SALES_COLUMNS: dict[str, tuple[str, ...]] = {
    "sku": (
        "sku",
        "stock_code",
        "item_number",
        "item_id",
        "product_code",
        "upc",
        "barcode",
    ),
    "units_sold": ("units_sold", "units", "quantity", "qty", "quantity_sold", "sold"),
}
SALES_OPTIONAL: dict[str, tuple[str, ...]] = {
    "period_start": ("period_start", "date", "sold_at", "sale_date", "start_date", "day"),
    "period_end": ("period_end", "end_date"),
    "revenue": ("revenue", "total", "total_sales", "amount", "net_sales", "sales", "gross"),
}


@dataclass(frozen=True, slots=True)
class InventoryRecord:
    sku: str
    stock_on_hand: int
    captured_at: datetime
    stock_codes: tuple[str, ...] = ()
    name: str | None = None
    category: str | None = None
    category_group: str | None = None
    size: str | None = None
    cost: Decimal | None = None
    price: Decimal | None = None
    supplier: str | None = None


@dataclass(frozen=True, slots=True)
class SaleRecord:
    sku: str
    period_start: datetime
    period_end: datetime
    units_sold: int
    revenue: Decimal | None


@dataclass(slots=True)
class AdapterResult:
    """Normalized rows plus the rows we could not read. Never one without the other — a silent
    partial import is how bad data reaches a caption."""

    inventory: list[InventoryRecord] = field(default_factory=list)
    sales: list[SaleRecord] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)


class PosAdapter(ABC):
    """The interface every POS integration implements."""

    name: str

    @abstractmethod
    async def fetch_inventory(self) -> AdapterResult:
        """Current stock levels, normalized."""

    @abstractmethod
    async def fetch_sales(self, start: datetime | None, end: datetime | None) -> AdapterResult:
        """Sales over a period, normalized."""


class CsvPosAdapter(PosAdapter):
    """Parses an uploaded export. The POS-agnostic path, and the one that ships first."""

    name = "csv"

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    async def fetch_inventory(self) -> AdapterResult:
        parsed = csv_utils.parse(self._raw)
        columns = csv_utils.require_columns(parsed, any_of=INVENTORY_COLUMNS)
        optional = _resolve_optional(parsed.headers, INVENTORY_OPTIONAL)
        default_captured_at = datetime.now(tz=UTC)

        result = AdapterResult(errors=list(parsed.errors))
        for record in parsed.rows:
            row = int(record["__row__"])
            try:
                sku = csv_utils.get(record, columns["sku"])
                if not sku:
                    raise ValueError("sku is required")
                stock = csv_utils.parse_positive_components(
                    csv_utils.get(record, columns["stock_on_hand"]), field_name="stock_on_hand"
                )
                captured_raw = csv_utils.get(record, optional.get("captured_at"))
                captured_at = (
                    csv_utils.parse_datetime(captured_raw, field_name="captured_at")
                    if captured_raw
                    else default_captured_at
                )
                stock_codes = _split_codes(csv_utils.get(record, optional.get("stock_code")))
                name = csv_utils.get(record, optional.get("name")) or None
                category = csv_utils.get(record, optional.get("category")) or None
                category_group = csv_utils.get(record, optional.get("category_group")) or None
                size = csv_utils.get(record, optional.get("size")) or None
                cost = csv_utils.parse_optional_decimal(
                    csv_utils.get(record, optional.get("cost")), field_name="cost"
                )
                price = csv_utils.parse_optional_decimal(
                    csv_utils.get(record, optional.get("price")), field_name="price"
                )
                supplier = csv_utils.get(record, optional.get("supplier")) or None
            except ValueError as exc:
                result.errors.append(RowError(row=row, message=str(exc)))
                continue

            result.inventory.append(
                InventoryRecord(
                    sku=sku,
                    stock_on_hand=stock,
                    captured_at=captured_at,
                    stock_codes=stock_codes,
                    name=name,
                    category=category,
                    category_group=category_group,
                    size=size,
                    cost=cost,
                    price=price,
                    supplier=supplier,
                )
            )
        return result

    async def fetch_sales(
        self, start: datetime | None, end: datetime | None
    ) -> AdapterResult:
        parsed = csv_utils.parse(self._raw)
        columns = csv_utils.require_columns(parsed, any_of=SALES_COLUMNS)
        optional = _resolve_optional(parsed.headers, SALES_OPTIONAL)

        result = AdapterResult(errors=list(parsed.errors))
        for record in parsed.rows:
            row = int(record["__row__"])
            try:
                sku = csv_utils.get(record, columns["sku"])
                if not sku:
                    raise ValueError("sku is required")
                units = csv_utils.parse_int(
                    csv_utils.get(record, columns["units_sold"]), field_name="units_sold"
                )
                if units < 0:
                    raise ValueError(f"units_sold cannot be negative: {units}")

                start_raw = csv_utils.get(record, optional.get("period_start"))
                if start_raw:
                    period_start = csv_utils.parse_datetime(start_raw, field_name="period_start")
                    end_raw = csv_utils.get(record, optional.get("period_end"))
                    period_end = (
                        csv_utils.parse_datetime(end_raw, field_name="period_end")
                        if end_raw
                        else period_start + timedelta(days=1)
                    )
                elif start is not None and end is not None:
                    period_start = start
                    period_end = end
                else:
                    raise ValueError(
                        "period_start is required when the file has no date column; "
                        "select the report's covered dates before uploading"
                    )
                if period_end < period_start:
                    raise ValueError("period_end is before period_start")

                revenue = csv_utils.parse_optional_decimal(
                    csv_utils.get(record, optional.get("revenue")), field_name="revenue"
                )
            except ValueError as exc:
                result.errors.append(RowError(row=row, message=str(exc)))
                continue

            result.sales.append(
                SaleRecord(
                    sku=sku,
                    period_start=period_start,
                    period_end=period_end,
                    units_sold=units,
                    revenue=revenue,
                )
            )
        return result


def _split_codes(value: str) -> tuple[str, ...]:
    """Keep every POS stock-code alias so historical sales can use any of them."""
    return tuple(code for code in (part.strip() for part in value.split(",")) if code)


class _UnimplementedPosAdapter(PosAdapter):
    """Base for the POS integrations we have not built yet.

    They exist so the shape of the work is obvious and the interface is proven to fit more than one
    implementation — not as dead weight.
    """

    vendor_docs: str = ""

    async def fetch_inventory(self) -> AdapterResult:
        raise NotImplementedError(self._todo("fetch_inventory"))

    async def fetch_sales(self, start: datetime | None, end: datetime | None) -> AdapterResult:
        raise NotImplementedError(self._todo("fetch_sales"))

    def _todo(self, method: str) -> str:
        return (
            f"TODO: implement {type(self).__name__}.{method}. Needs the client's {self.name} "
            f"credentials and their export capabilities confirmed. Docs: {self.vendor_docs or 'TBD'}"
        )


class LightspeedAdapter(_UnimplementedPosAdapter):
    name = "lightspeed"
    vendor_docs = "https://developers.lightspeedhq.com/"


class SquareAdapter(_UnimplementedPosAdapter):
    name = "square"
    vendor_docs = "https://developer.squareup.com/docs/inventory-api/what-it-does"


class KoronaAdapter(_UnimplementedPosAdapter):
    name = "korona"
    vendor_docs = "https://www.koronapos.com/developers/"


POS_ADAPTERS: dict[str, type[PosAdapter]] = {
    LightspeedAdapter.name: LightspeedAdapter,
    SquareAdapter.name: SquareAdapter,
    KoronaAdapter.name: KoronaAdapter,
}


def _resolve_optional(
    headers: list[str], candidates: dict[str, tuple[str, ...]]
) -> dict[str, str | None]:
    resolved: dict[str, str | None] = {}
    for logical, aliases in candidates.items():
        resolved[logical] = next((alias for alias in aliases if alias in headers), None)
    return resolved
