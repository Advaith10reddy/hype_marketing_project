"""Canonical product-family mapping for the client's POS taxonomy.

The POS fields have different jobs: ``Category Group Name`` establishes whether a product is in a
marketable alcohol department, while ``Category Name`` supplies the useful family within LIQUOR.
Keeping that distinction prevents a miscellaneous item containing a word such as "vodka" from being
promoted, without flattening bourbon, single malt, and the other whiskey styles into unrelated rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.modules.catalog.models import ProductCategory

MARKETABLE_PRODUCT_CATEGORIES = frozenset(
    {
        ProductCategory.WINE,
        ProductCategory.WHISKEY,
        ProductCategory.BRANDY,
        ProductCategory.TEQUILA,
        ProductCategory.MEZCAL,
        ProductCategory.VODKA,
        ProductCategory.BEER,
        ProductCategory.CIDER,
        ProductCategory.RUM,
        ProductCategory.GIN,
        ProductCategory.LIQUEUR,
        ProductCategory.SAKE_AND_SOJU,
        ProductCategory.READY_TO_DRINK,
        ProductCategory.VERMOUTH,
        ProductCategory.MOONSHINE,
    }
)

_NON_ALCOHOLIC_NAMES = {
    "NON ALCOHOLIC",
    "NON ALCOHLIC",  # spelling in the supplied inventory export
    "NON ALCOHOLIC WINE",
}

_WHISKEY_NAMES = {
    "WHISKEY",
    "WHISKY",
    "BOURBON",
    "BLENDED SCOTCH",
    "SINGLE MALT SCOTCH",
    "IRISH WHISKEY",
    "CANADIAN WHISKEY",
    "SCOTCH",
    "RYE",
    "RYE WHISKEY",
}

_LIQUOR_NAME_MAP: dict[str, ProductCategory] = {
    **dict.fromkeys(_WHISKEY_NAMES, ProductCategory.WHISKEY),
    "BRANDY": ProductCategory.BRANDY,
    "TEQUILA": ProductCategory.TEQUILA,
    "MEZCAL": ProductCategory.MEZCAL,
    "VODKA": ProductCategory.VODKA,
    "RUM": ProductCategory.RUM,
    "GIN": ProductCategory.GIN,
    "CREAM LIQUEUR": ProductCategory.LIQUEUR,
    "LIQUEUR": ProductCategory.LIQUEUR,
    "LIQUEURES CORDIALS": ProductCategory.LIQUEUR,
    "SCHNAPPS": ProductCategory.LIQUEUR,
    "SAKE SOJU": ProductCategory.SAKE_AND_SOJU,
    "PREMIXED DRINKS": ProductCategory.READY_TO_DRINK,
    "VERMOUTH": ProductCategory.VERMOUTH,
    "MOONSHINE": ProductCategory.MOONSHINE,
}

_UNGROUPED_NAME_MAP: dict[str, ProductCategory] = {
    "CIDER": ProductCategory.CIDER,
    "READY TO DRINK": ProductCategory.READY_TO_DRINK,
    "FRONT COOLER": ProductCategory.READY_TO_DRINK,
}


@dataclass(frozen=True, slots=True)
class CategoryClassification:
    category: ProductCategory
    marketing_eligible: bool


def _normalized(value: str | None) -> str:
    """Normalize POS punctuation and whitespace without using fuzzy substring matches."""
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", (value or "").upper()).split())


def classify_pos_category(
    *, category_group_name: str | None, category_name: str | None
) -> CategoryClassification:
    """Map both raw POS category columns to one deliberate marketing family.

    Unknown and ambiguous rows remain stored as ``unclassified`` but cannot enter automatic product
    selection. In particular, broad values such as LIQUOR, ALLOCATED, and MINIATURES are not guessed.
    """
    group = _normalized(category_group_name)
    name = _normalized(category_name)

    if name in _NON_ALCOHOLIC_NAMES:
        return CategoryClassification(ProductCategory.NON_ALCOHOLIC, False)

    if group == "WINE":
        return CategoryClassification(ProductCategory.WINE, True)
    if group == "BEER":
        return CategoryClassification(ProductCategory.BEER, True)
    if group == "LIQUOR":
        category = _LIQUOR_NAME_MAP.get(name)
        if category is not None:
            return CategoryClassification(category, True)
        return CategoryClassification(ProductCategory.UNCLASSIFIED, False)

    # The supplied export leaves the group blank for these alcohol families. Do not apply this map
    # under MISC, GROCERY, or tobacco groups: both source columns must agree.
    if not group and (category := _UNGROUPED_NAME_MAP.get(name)) is not None:
        return CategoryClassification(category, True)

    return CategoryClassification(ProductCategory.UNCLASSIFIED, False)
