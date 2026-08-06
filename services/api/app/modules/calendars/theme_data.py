"""Seed values for the day-of-week theme map (`00-PROJECT-OVERVIEW.md`).

Seeds, not logic. The client edits these in the dashboard and the decision engine reads whatever is in
the database — nothing here is referenced by name anywhere in the scoring or generation code.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.modules.catalog.models import ProductCategory
from app.modules.generation.enums import EngagementType, PostType


@dataclass(frozen=True, slots=True)
class ThemeDefinition:
    day_of_week: int  # 0 = Monday
    label: str
    focus_category: ProductCategory | None = None
    default_post_type: PostType | None = None
    default_engagement_type: EngagementType | None = None


DEFAULT_THEMES: tuple[ThemeDefinition, ...] = (
    ThemeDefinition(
        0, "Wine Myth Monday", ProductCategory.WINE, PostType.SINGLE_IMAGE, EngagementType.QUIZ
    ),
    ThemeDefinition(
        1, "Tequila Tuesday", ProductCategory.TEQUILA, PostType.SINGLE_IMAGE, EngagementType.NONE
    ),
    ThemeDefinition(
        2, "Whiskey Wednesday", ProductCategory.WHISKEY, PostType.SINGLE_IMAGE, EngagementType.NONE
    ),
    ThemeDefinition(
        3, "Throwback / Thirsty Thursday", None, PostType.CAROUSEL, EngagementType.CAPTION_POLL
    ),
    ThemeDefinition(
        4,
        "Feature Friday (staff pick / new arrival)",
        None,
        PostType.SINGLE_IMAGE,
        EngagementType.NONE,
    ),
    # Saturday is the engagement day: interactive posts are caption-based, because native Story polls
    # and quiz stickers cannot be posted through the Instagram or TikTok APIs.
    ThemeDefinition(
        5, "Interactive Saturday", None, PostType.SINGLE_IMAGE, EngagementType.GUESS_PRICE
    ),
    ThemeDefinition(
        6, "Sunday Sipper (cocktail / pairing)", None, PostType.REEL, EngagementType.NONE
    ),
)
