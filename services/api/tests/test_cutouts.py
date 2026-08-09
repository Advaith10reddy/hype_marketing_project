from __future__ import annotations

import uuid

from app.modules.catalog.models import Product, ProductCategory
from app.modules.generation.cutouts import (
    available_cutout_identifiers,
    find_bottle_cutout,
    product_has_cutout,
    product_identifiers,
)


def _product(*, sku: str = "SKU-1", stock_codes: list[str] | None = None) -> Product:
    return Product(
        organization_id=uuid.uuid4(),
        sku=sku,
        name="Test Bottle",
        category=ProductCategory.WINE,
        attributes={"stock_codes": stock_codes or []},
    )


def test_cutout_is_resolved_by_inventory_stock_code(tmp_path) -> None:
    (tmp_path / "10181.png").write_bytes(b"png")
    product = _product(stock_codes=["10181"])

    match = find_bottle_cutout(tmp_path, product)

    assert match is not None
    assert match.identifier == "10181"
    assert match.path.name == "10181.png"
    assert match.content_type == "image/png"


def test_numeric_export_suffix_is_normalized_for_filename_matching(tmp_path) -> None:
    (tmp_path / "10181.webp").write_bytes(b"webp")

    match = find_bottle_cutout(tmp_path, _product(stock_codes=["10181.00"]))

    assert match is not None
    assert match.path.name == "10181.webp"


def test_unsafe_stock_codes_cannot_escape_the_configured_directory(tmp_path) -> None:
    product = _product(sku="../outside", stock_codes=["../../secret"])

    assert product_identifiers(product) == []
    assert find_bottle_cutout(tmp_path, product) is None


def test_available_cutout_index_matches_sku_and_ignores_unsupported_files(tmp_path) -> None:
    (tmp_path / "ABC-123.PNG").write_bytes(b"image")
    (tmp_path / "ABC-124.txt").write_text("not an image")
    product = _product(sku="abc-123")

    available = available_cutout_identifiers(tmp_path)

    assert available == {"abc-123"}
    assert product_has_cutout(product, available) is True
