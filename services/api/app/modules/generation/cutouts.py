"""Resolve the local SKU-named bottle-cutout library.

SKU is tried first; POS stock-code aliases remain as a compatibility fallback. Paths are constrained
to the configured directory. During the current local evaluation, the generation service also uses
the identifier index here to limit automatic image-post candidates to products with cutouts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.modules.catalog.models import Product

CONTENT_TYPES = {
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True, slots=True)
class BottleCutout:
    path: Path
    identifier: str
    content_type: str


def product_identifiers(product: Product) -> list[str]:
    values: list[Any] = [product.sku]
    attributes = product.attributes or {}
    raw_codes = attributes.get("stock_codes") or []
    if isinstance(raw_codes, str):
        raw_codes = [raw_codes]
    if isinstance(raw_codes, list):
        values.extend(raw_codes)
    legacy = attributes.get("stock_code")
    if isinstance(legacy, str):
        values.append(legacy)

    identifiers: list[str] = []
    for raw in values:
        value = str(raw).strip()
        if not value:
            continue
        for candidate in _identifier_variants(value):
            if candidate not in identifiers and _SAFE_IDENTIFIER.fullmatch(candidate):
                identifiers.append(candidate)
    return identifiers


def find_bottle_cutout(directory: str | Path | None, product: Product) -> BottleCutout | None:
    if not directory:
        return None
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        return None

    for identifier in product_identifiers(product):
        for extension, content_type in CONTENT_TYPES.items():
            candidate = (root / f"{identifier}{extension}").resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.is_file():
                return BottleCutout(
                    path=candidate,
                    identifier=identifier,
                    content_type=content_type,
                )
    return None


def available_cutout_identifiers(directory: str | Path | None) -> set[str]:
    """Return normalized image basenames without loading the image files."""
    if not directory:
        return set()
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        return set()

    return {
        candidate.stem.casefold()
        for candidate in root.iterdir()
        if candidate.is_file()
        and candidate.suffix.lower() in CONTENT_TYPES
        and _SAFE_IDENTIFIER.fullmatch(candidate.stem)
    }


def product_has_cutout(product: Product, available_identifiers: set[str]) -> bool:
    """Whether SKU or a POS stock-code alias is present in a pre-built cutout index."""
    return any(
        identifier.casefold() in available_identifiers
        for identifier in product_identifiers(product)
    )


def _identifier_variants(value: str) -> list[str]:
    variants = [value]
    try:
        numeric = Decimal(value)
    except InvalidOperation:
        return variants
    if numeric == numeric.to_integral_value():
        integer = str(int(numeric))
        if integer != value:
            variants.append(integer)
    return variants
