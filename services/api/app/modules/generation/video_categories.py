"""First-class video content categories and their eligibility/rotation policy."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.core.config import Settings
from app.modules.catalog.models import Product
from app.modules.integrations.recipes import RecipeResolution, RecipeResolver

logger = logging.getLogger(__name__)


class VideoCategory(StrEnum):
    GENERIC_PRODUCT = "generic_product"
    MIXOLOGY_TUTORIAL = "mixology_tutorial"
    ASMR_SENSORY = "asmr_sensory"
    FOOD_OCCASION_PAIRING = "food_occasion_pairing"
    TASTING_EDUCATIONAL = "tasting_educational"
    BARTENDER_SPOTLIGHT = "bartender_spotlight"


class IneligibleVideoCategoryError(ValueError):
    def __init__(self, category: VideoCategory, reason_codes: tuple[str, ...]) -> None:
        self.category = category
        self.reason_codes = reason_codes
        super().__init__(
            f"{category.value} is not eligible: {', '.join(reason_codes) or 'unknown reason'}"
        )


@dataclass(frozen=True, slots=True)
class CategorySpec:
    category: VideoCategory
    title: str
    runtime: tuple[int, int]
    aspect_ratios: tuple[str, ...]
    audio_profile: str
    compliance_profile: str
    required_roles: tuple[str, ...]


CATEGORY_SPECS: dict[VideoCategory, CategorySpec] = {
    VideoCategory.GENERIC_PRODUCT: CategorySpec(
        VideoCategory.GENERIC_PRODUCT,
        "Generic Product",
        (6, 15),
        ("9:16",),
        "licensed music or ambient SFX",
        "product_only",
        ("hero_cutout",),
    ),
    VideoCategory.MIXOLOGY_TUTORIAL: CategorySpec(
        VideoCategory.MIXOLOGY_TUTORIAL,
        "Mixology / Tutorials",
        (15, 30),
        ("9:16",),
        "music plus preparation SFX; optional evidence-bound VO",
        "strict_mixology",
        ("hero_cutout", "trusted_recipe", "generated_glassware", "generated_ingredients"),
    ),
    VideoCategory.ASMR_SENSORY: CategorySpec(
        VideoCategory.ASMR_SENSORY,
        "ASMR / Sensory",
        (8, 15),
        ("9:16",),
        "foreground SFX; music optional",
        "sensory_product_only",
        ("hero_cutout", "generated_macro_props"),
    ),
    VideoCategory.FOOD_OCCASION_PAIRING: CategorySpec(
        VideoCategory.FOOD_OCCASION_PAIRING,
        "Food & Occasion Pairing",
        (10, 20),
        ("9:16", "4:5"),
        "warm licensed music plus light SFX",
        "pairing_no_consumption",
        ("hero_cutout", "verified_pairing", "generated_food", "generated_table_setting"),
    ),
    VideoCategory.TASTING_EDUCATIONAL: CategorySpec(
        VideoCategory.TASTING_EDUCATIONAL,
        "Tasting / Educational",
        (30, 60),
        ("9:16", "16:9"),
        "VO-led with ducked licensed music",
        "education_product_only",
        ("hero_cutout", "verified_product_facts", "generated_explainer_visuals"),
    ),
    VideoCategory.BARTENDER_SPOTLIGHT: CategorySpec(
        VideoCategory.BARTENDER_SPOTLIGHT,
        "Bartender Spotlights",
        (20, 45),
        ("9:16",),
        "cleared dialogue and ambience plus licensed music",
        "real_professional_spotlight",
        (
            "hero_cutout",
            "verified_adult_footage",
            "talent_release",
            "venue_permission",
        ),
    ),
}

CATEGORY_WINDOW = 4
_RECENCY_PENALTY = 10


@dataclass(frozen=True, slots=True)
class EligibilityResult:
    category: VideoCategory
    eligible: bool
    reason_codes: tuple[str, ...]
    evidence: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "eligible": self.eligible,
            "reason_codes": list(self.reason_codes),
            "evidence": self.evidence,
        }


@dataclass(frozen=True, slots=True)
class CategorySelection:
    category: VideoCategory
    spec: CategorySpec
    eligibility: tuple[EligibilityResult, ...]
    evidence: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category.value,
            "title": self.spec.title,
            "runtime": list(self.spec.runtime),
            "aspect_ratios": list(self.spec.aspect_ratios),
            "audio_profile": self.spec.audio_profile,
            "compliance_profile": self.spec.compliance_profile,
            "eligibility": [item.as_dict() for item in self.eligibility],
            "evidence": self.evidence,
        }


def compliance_profile(category: VideoCategory, settings: Settings) -> dict[str, Any]:
    """Expose every potential relaxation without changing today's strict behaviour."""
    proposed_by_category: dict[VideoCategory, tuple[tuple[str, bool], ...]] = {
        VideoCategory.MIXOLOGY_TUTORIAL: (
            ("adult_hands", settings.video_allow_adult_hands),
            ("professional_preparation_pours", settings.video_allow_professional_preparation_pours),
        ),
        VideoCategory.ASMR_SENSORY: (
            ("craving_framing", settings.video_allow_craving_framing),
        ),
        VideoCategory.FOOD_OCCASION_PAIRING: (),
        VideoCategory.TASTING_EDUCATIONAL: (),
        VideoCategory.BARTENDER_SPOTLIGHT: (
            ("synthetic_adults", settings.video_allow_synthetic_adults),
            ("bar_environments", settings.video_allow_bar_environments),
            ("real_person_spotlights", settings.video_allow_real_person_spotlights),
        ),
        VideoCategory.GENERIC_PRODUCT: (),
    }
    proposed = proposed_by_category[category]
    return {
        "name": CATEGORY_SPECS[category].compliance_profile,
        "strict_defaults_preserved": not any(enabled for _, enabled in proposed),
        "approved_relaxations": [name for name, enabled in proposed if enabled],
        "proposed_relaxations_requiring_signoff": [
            name for name, enabled in proposed if not enabled
        ],
        "always_prohibited": [
            "consumption",
            "intoxication",
            "underage_appeal",
            "health_claims",
            "unverified_factual_claims",
        ],
    }


def _nonempty_attributes(product: Product, keys: tuple[str, ...]) -> list[str]:
    attributes = product.attributes if isinstance(product.attributes, dict) else {}
    return [key for key in keys if attributes.get(key) not in (None, "", [], {})]


_FACT_ATTRIBUTE_KEYS = (
    "tasting_notes",
    "tasting_note",
    "age_statement",
    "age",
    "origin",
    "provenance",
    "cask",
    "barrel",
    "awards",
    "award",
    "vintage",
    "style",
)


def _verified_facts(product: Product) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    if product.region:
        facts["region"] = product.region
    if product.abv is not None:
        facts["abv"] = str(product.abv)
    if product.size_ml is not None:
        facts["size_ml"] = product.size_ml
    attributes = product.attributes if isinstance(product.attributes, dict) else {}
    for key in _nonempty_attributes(product, _FACT_ATTRIBUTE_KEYS):
        facts[key] = attributes[key]
    return facts


async def evaluate_categories(
    *,
    product: Product,
    has_cutout: bool,
    recipe_resolver: RecipeResolver,
    settings: Settings,
) -> tuple[EligibilityResult, ...]:
    """Evaluate every category and retain why any candidate was skipped."""
    cutout_reasons = () if has_cutout else ("missing_cutout",)
    results: list[EligibilityResult] = []

    results.append(
        EligibilityResult(
            VideoCategory.GENERIC_PRODUCT, has_cutout, cutout_reasons, {}
        )
    )
    results.append(
        EligibilityResult(VideoCategory.ASMR_SENSORY, has_cutout, cutout_reasons, {})
    )

    pairing_keys = _nonempty_attributes(product, ("pairing", "pairings"))
    attributes = product.attributes if isinstance(product.attributes, dict) else {}
    pairing_reasons = list(cutout_reasons)
    if not pairing_keys:
        pairing_reasons.append("missing_verified_pairing")
    results.append(
        EligibilityResult(
            VideoCategory.FOOD_OCCASION_PAIRING,
            not pairing_reasons,
            tuple(pairing_reasons),
            {"catalog_pairings": {key: attributes[key] for key in pairing_keys}},
        )
    )

    verified_facts = _verified_facts(product)
    fact_count = len(verified_facts)
    education_reasons = list(cutout_reasons)
    if fact_count < 2:
        education_reasons.append("missing_verified_facts")
    results.append(
        EligibilityResult(
            VideoCategory.TASTING_EDUCATIONAL,
            not education_reasons,
            tuple(education_reasons),
            {"verified_fact_count": fact_count, "verified_product_facts": verified_facts},
        )
    )

    recipe: RecipeResolution = await recipe_resolver.resolve(
        product_name=product.name,
        product_category=product.category.value,
        subcategory=product.subcategory,
    )
    mixology_reasons = list(cutout_reasons)
    if recipe.recipe is None:
        mixology_reasons.extend(recipe.reason_codes or ("missing_trusted_recipe",))
    results.append(
        EligibilityResult(
            VideoCategory.MIXOLOGY_TUTORIAL,
            not mixology_reasons,
            tuple(dict.fromkeys(mixology_reasons)),
            {"recipe_resolution": recipe.as_dict()},
        )
    )

    bartender_reasons = list(cutout_reasons)
    synthetic_allowed = settings.video_allow_synthetic_adults and settings.video_allow_adult_hands
    real_allowed = settings.video_allow_real_person_spotlights
    if not synthetic_allowed and not real_allowed:
        bartender_reasons.extend(("missing_human_footage", "policy_disabled"))
    elif real_allowed:
        # There is not yet a footage/release relation on Product. The setting can approve the policy,
        # but it cannot fabricate the required rights records.
        bartender_reasons.extend(
            ("missing_human_footage", "missing_talent_release", "missing_venue_permission")
        )
    results.append(
        EligibilityResult(
            VideoCategory.BARTENDER_SPOTLIGHT,
            not bartender_reasons,
            tuple(dict.fromkeys(bartender_reasons)),
            {
                "person_mode": "synthetic_adult" if synthetic_allowed else "real_released_adult",
                "generated_supporting_visuals": synthetic_allowed,
            },
        )
    )

    for result in results:
        if not result.eligible:
            logger.info(
                "video_category_skipped",
                extra={
                    "category": result.category.value,
                    "reason_codes": list(result.reason_codes),
                    "product_id": str(product.id),
                },
            )
    return tuple(results)


async def select_video_category(
    *,
    product: Product,
    has_cutout: bool,
    recipe_resolver: RecipeResolver,
    settings: Settings,
    recent_videos: list[dict[str, Any]],
    target_date: str,
    requested: VideoCategory | None = None,
) -> CategorySelection:
    eligibility = await evaluate_categories(
        product=product,
        has_cutout=has_cutout,
        recipe_resolver=recipe_resolver,
        settings=settings,
    )
    eligible = [item for item in eligibility if item.eligible]
    if not eligible:
        # This is normally unreachable because the planner already requires a cutout, but retaining a
        # structured error here prevents a future caller from silently inventing an asset.
        raise ValueError("No video category is eligible for this product")

    by_category = {item.category: item for item in eligibility}
    if requested is not None:
        requested_result = by_category.get(requested)
        if requested_result is None or not requested_result.eligible:
            reasons = requested_result.reason_codes if requested_result else ("unknown_category",)
            logger.info(
                "requested_video_category_skipped",
                extra={
                    "category": requested.value,
                    "reason_codes": list(reasons),
                    "product_id": str(product.id),
                },
            )
            raise IneligibleVideoCategoryError(requested, reasons)
        chosen = requested_result
    else:
        recent = {
            str(item.get("content_category"))
            for item in recent_videos[:CATEGORY_WINDOW]
            if isinstance(item, dict) and item.get("content_category")
        }
        scored: list[tuple[int, str, EligibilityResult]] = []
        for item in eligible:
            score = -_RECENCY_PENALTY if item.category.value in recent else 0
            digest = hashlib.sha256(
                f"{product.id}|{target_date}|{item.category.value}".encode()
            ).hexdigest()
            scored.append((score, digest, item))
        chosen = max(scored, key=lambda value: (value[0], value[1]))[2]

    return CategorySelection(
        category=chosen.category,
        spec=CATEGORY_SPECS[chosen.category],
        eligibility=eligibility,
        evidence=chosen.evidence,
    )


__all__ = [
    "CATEGORY_SPECS",
    "CategorySelection",
    "CategorySpec",
    "EligibilityResult",
    "IneligibleVideoCategoryError",
    "VideoCategory",
    "compliance_profile",
    "evaluate_categories",
    "select_video_category",
]
