"""CSV parsing helpers shared by product, inventory, and sales imports.

The client's exports will be messy — that is a certainty, not a risk (Phase 1 gotchas). So every
converter raises a `ValueError` carrying a message a human can act on, and the callers collect those
per row instead of aborting the file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

#: Header row plus 50k data rows is a generous ceiling for a single store's export.
MAX_ROWS = 50_000

_TRUE = {"true", "t", "yes", "y", "1", "active"}
_FALSE = {"false", "f", "no", "n", "0", "inactive"}

_CURRENCY_NOISE = re.compile(r"[^0-9.\-]")

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%m-%d-%Y",
    "%d-%b-%Y",
    "%b %d, %Y",
)


@dataclass(slots=True)
class RowError:
    row: int
    message: str
    field: str | None = None
    value: str | None = None

    def as_dict(self) -> dict[str, str | int | None]:
        return {"row": self.row, "field": self.field, "message": self.message, "value": self.value}


@dataclass(slots=True)
class ParsedCsv:
    headers: list[str]
    rows: list[dict[str, str]]
    errors: list[RowError] = field(default_factory=list)


def content_fingerprint(raw: bytes) -> str:
    """Stable identity for an uploaded file — the basis of ingestion idempotency.

    Byte-level, so re-uploading the identical export is a no-op while a genuinely updated export
    (even one differing by a single unit) is treated as new data.
    """
    return hashlib.sha256(raw).hexdigest()


def decode(raw: bytes) -> str:
    """Decode an upload. `utf-8-sig` strips the BOM Excel loves to add."""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("File is not readable as text in any supported encoding")


def normalize_header(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def parse(raw: bytes) -> ParsedCsv:
    """Parse an uploaded CSV into normalized-header dicts, collecting structural errors."""
    text = decode(raw)
    if not text.strip():
        raise ValueError("File is empty")

    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.get_dialect("excel")  # type: ignore[assignment]

    reader = csv.reader(io.StringIO(text), dialect)
    try:
        raw_headers = next(reader)
    except StopIteration as exc:
        raise ValueError("File has no header row") from exc

    headers = [normalize_header(h) for h in raw_headers]
    if not any(headers):
        raise ValueError("Header row is blank")

    rows: list[dict[str, str]] = []
    errors: list[RowError] = []

    for index, values in enumerate(reader, start=2):  # row 1 is the header
        if not any(v.strip() for v in values):
            continue
        if len(rows) >= MAX_ROWS:
            errors.append(RowError(row=index, message=f"File exceeds {MAX_ROWS} rows; truncated"))
            break
        if len(values) > len(headers):
            errors.append(
                RowError(row=index, message="Row has more columns than the header; extras ignored")
            )
        record = {
            header: (values[position].strip() if position < len(values) else "")
            for position, header in enumerate(headers)
            if header
        }
        record["__row__"] = str(index)
        rows.append(record)

    return ParsedCsv(headers=[h for h in headers if h], rows=rows, errors=errors)


def require_columns(parsed: ParsedCsv, *, any_of: dict[str, tuple[str, ...]]) -> dict[str, str]:
    """Resolve logical column names against the actual header, accepting common aliases.

    Returns a mapping of logical name → real header. Raises if a required column is absent, naming
    what it looked for — an error the person who exported the file can act on.
    """
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for logical, aliases in any_of.items():
        for alias in aliases:
            if alias in parsed.headers:
                resolved[logical] = alias
                break
        else:
            missing.append(f"{logical} (accepted: {', '.join(aliases)})")
    if missing:
        raise ValueError(f"Missing required column(s): {'; '.join(missing)}")
    return resolved


def get(record: dict[str, str], column: str | None) -> str:
    if column is None:
        return ""
    return (record.get(column) or "").strip()


def parse_int(value: str, *, field_name: str) -> int:
    cleaned = _CURRENCY_NOISE.sub("", value)
    if not cleaned:
        raise ValueError(f"{field_name} is required")
    try:
        # Tolerate "12.0" from spreadsheets that store everything as a float.
        return int(Decimal(cleaned))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} is not a whole number: {value!r}") from exc


def parse_positive_components(value: str, *, field_name: str) -> int:
    """Sum the positive whole-number components in a POS inventory cell.

    Some POS exports put adjustments from multiple locations in one field, for example
    ``"14.00, -5.00"``. The retailer's import policy is to ignore the negative adjustments,
    so that value becomes 14. A wholly negative value becomes zero, which correctly records an
    out-of-stock item without allowing negative stock into the database.
    """
    text = value.strip()
    if not text:
        raise ValueError(f"{field_name} is required")

    total = 0
    for component in text.split(","):
        cleaned = _CURRENCY_NOISE.sub("", component)
        if not cleaned:
            raise ValueError(f"{field_name} is not a whole number: {value!r}")
        try:
            parsed = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name} is not a whole number: {value!r}") from exc
        if parsed != parsed.to_integral_value():
            raise ValueError(f"{field_name} is not a whole number: {value!r}")
        total += max(int(parsed), 0)
    return total


def parse_decimal(value: str, *, field_name: str) -> Decimal:
    cleaned = _CURRENCY_NOISE.sub("", value)
    if not cleaned:
        raise ValueError(f"{field_name} is required")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"{field_name} is not a number: {value!r}") from exc


def parse_optional_decimal(value: str, *, field_name: str) -> Decimal | None:
    if not value.strip():
        return None
    return parse_decimal(value, field_name=field_name)


def parse_optional_int(value: str, *, field_name: str) -> int | None:
    if not value.strip():
        return None
    return parse_int(value, field_name=field_name)


def parse_bool(value: str, *, default: bool = True) -> bool:
    text = value.strip().lower()
    if not text:
        return default
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"Expected a yes/no value, got {value!r}")


def parse_date(value: str, *, field_name: str) -> date:
    text = value.strip()
    if not text:
        raise ValueError(f"{field_name} is required")
    # ISO first, including full timestamps.
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"{field_name} is not a recognisable date: {value!r}")


def parse_datetime(value: str, *, field_name: str) -> datetime:
    """Parse to an aware UTC datetime. Naive input is assumed UTC (CONVENTIONS.md: store UTC)."""
    text = value.strip()
    if not text:
        raise ValueError(f"{field_name} is required")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime.combine(parse_date(text, field_name=field_name), datetime.min.time())
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
