"""Concept selection: occasion leads, the bottle leads when the calendar is quiet, and consecutive
posts do not converge on one look.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.generation.creative_direction import (
    _FAMILIES,
    ARCHETYPE_GUIDE,
    CreativeDirection,
    _Family,
    archetype_uses_serif,
    creative_director_prompt,
    fallback_direction,
    select_family,
    theme_signals,
)

WARM_DARK_PALETTE = ["#3A1F0B", "#6B3410", "#12100E"]
COOL_BRIGHT_PALETTE = ["#DCE9F2", "#B9D4E8", "#F2F6FA"]


def _direction(
    *,
    category: str,
    holidays: list[str],
    theme: str | None,
    palette: list[str],
    recent: list[dict[str, Any]] | None = None,
    target_date: str = "2026-11-26",
    product_name: str = "Test Reserve",
) -> CreativeDirection:
    signals = theme_signals(holidays=holidays, theme=theme, palette=palette)
    return fallback_direction(
        category=category,
        product_name=product_name,
        signals=signals,
        palette=palette,
        post_type="single_image",
        target_date=target_date,
        recent_creatives=recent or [],
    )


def test_every_concept_in_the_library_satisfies_the_schema() -> None:
    """A concept whose copy overruns a field would only fail at render time, mid-request."""
    for family in _FAMILIES:
        CreativeDirection(
            concept_title=family.title,
            poster_headline="Raise The Moment",
            poster_kicker="Featured",
            poster_cta=family.cta,
            archetype=family.archetype,
            visual_story=family.story,
            mood=family.mood,
            palette=["#111111", "#222222", "#333333"],
            environment=family.environment,
            props=list(family.props),
            lighting=family.lighting,
            camera="commercial product photography",
            composition="asymmetrical campaign composition",
            bottle_placement="left",
            # Story posts add a scale nudge, so the stored value must leave room for it.
            bottle_scale=min(0.86, family.scale + 0.06),
            bottle_rotation_degrees=0,
            copy_position="right",
            typography_style="bold display paired with a clean sans",
            holiday_connection="Expressed through materials rather than clip art.",
            category_connection="Category cues without product claims.",
        )


def test_every_archetype_is_described_and_reachable() -> None:
    described = set(ARCHETYPE_GUIDE)
    built = {family.archetype for family in _FAMILIES}
    assert built == described, "every archetype needs both a concept and a menu description"


def test_the_calendar_leads_when_an_occasion_is_in_range() -> None:
    signals = theme_signals(
        holidays=["Thanksgiving"], theme="Wine Myth Monday", palette=WARM_DARK_PALETTE
    )
    assert signals.basis == "occasion"
    assert {"gathering", "autumn"} <= signals.occasions

    family = select_family(
        category="wine",
        product_name="Test Reserve",
        signals=signals,
        post_type="single_image",
        target_date="2026-11-26",
        recent_creatives=[],
    )
    assert family.occasions & signals.occasions, (
        f"{family.title!r} was chosen for Thanksgiving but serves no matching occasion"
    )


def test_a_category_only_day_falls_through_to_the_bottle() -> None:
    """ "National Whiskey Day" says nothing about *mood*, so the pack should decide the look."""
    signals = theme_signals(
        holidays=["National Whiskey Day"], theme=None, palette=WARM_DARK_PALETTE
    )
    assert signals.occasions == frozenset()
    assert signals.basis == "bottle"


def test_the_bottle_leads_when_nothing_is_on_the_calendar() -> None:
    signals = theme_signals(holidays=[], theme=None, palette=COOL_BRIGHT_PALETTE)
    assert signals.basis == "bottle"
    assert {"cool", "bright"} <= signals.tones

    family = select_family(
        category="vodka",
        product_name="Test Vodka",
        signals=signals,
        post_type="single_image",
        target_date="2026-03-03",
        recent_creatives=[],
    )
    assert family.tones & signals.tones, (
        f"{family.title!r} was chosen with no occasion but does not suit the pack's colours"
    )


def test_opposite_bottles_on_the_same_quiet_day_get_different_looks() -> None:
    dark = _direction(category="whiskey", holidays=[], theme=None, palette=WARM_DARK_PALETTE)
    bright = _direction(category="whiskey", holidays=[], theme=None, palette=COOL_BRIGHT_PALETTE)
    assert dark.archetype != bright.archetype


def test_recent_archetypes_are_pushed_to_the_back() -> None:
    recent = [{"archetype": "warm_hearth"}, {"archetype": "festive_still_life"}]
    direction = _direction(
        category="whiskey",
        holidays=["Christmas Eve"],
        theme=None,
        palette=WARM_DARK_PALETTE,
        recent=recent,
    )
    assert direction.archetype not in {"warm_hearth", "festive_still_life"}


def test_a_fortnight_of_posts_does_not_converge_on_one_look() -> None:
    """The diversity memory is fed back exactly as the generation service supplies it."""
    recent: list[dict[str, Any]] = []
    archetypes: list[str] = []
    for day in range(1, 15):
        direction = _direction(
            category="whiskey",
            holidays=[],
            theme=None,
            palette=WARM_DARK_PALETTE,
            recent=recent,
            target_date=f"2026-03-{day:02d}",
        )
        archetypes.append(direction.archetype)
        recent.insert(0, {"archetype": direction.archetype})

    assert len(set(archetypes)) >= 5, f"only {len(set(archetypes))} distinct looks in 14 posts"
    assert not any(
        archetypes[index] == archetypes[index + 1] for index in range(len(archetypes) - 1)
    ), "two consecutive posts used the same archetype"


def test_selection_is_deterministic_for_the_same_inputs() -> None:
    first = _direction(
        category="rum", holidays=["Memorial Day"], theme=None, palette=WARM_DARK_PALETTE
    )
    second = _direction(
        category="rum", holidays=["Memorial Day"], theme=None, palette=WARM_DARK_PALETTE
    )
    assert first.model_dump() == second.model_dump()


@pytest.mark.parametrize(
    ("holiday", "expected"),
    [
        ("New Year's Eve", "celebration"),
        ("Valentine's Day", "romance"),
        ("Father's Day", "gifting"),
        ("Super Bowl Sunday", "gameday"),
        ("Independence Day", "summer"),
        ("Halloween", "spooky"),
        ("Black Friday", "deal"),
        ("Oktoberfest (start)", "heritage"),
    ],
)
def test_seeded_holidays_map_to_occasion_tags(holiday: str, expected: str) -> None:
    signals = theme_signals(holidays=[holiday], theme=None, palette=WARM_DARK_PALETTE)
    assert expected in signals.occasions


def test_weekday_themes_carry_signal_of_their_own() -> None:
    signals = theme_signals(
        holidays=[], theme="Sunday Sipper (cocktail / pairing)", palette=WARM_DARK_PALETTE
    )
    assert {"cocktail", "gathering"} <= signals.occasions
    assert signals.basis == "occasion"


def test_serif_pairing_is_declared_for_known_archetypes_only() -> None:
    assert archetype_uses_serif("heritage_craft")
    assert archetype_uses_serif("terroir_landscape")
    assert not archetype_uses_serif("high_speed_motion")
    assert not archetype_uses_serif("not_an_archetype")


def test_the_director_prompt_carries_the_menu_and_the_selection_rule() -> None:
    signals = theme_signals(holidays=["Thanksgiving"], theme=None, palette=WARM_DARK_PALETTE)
    fallback = fallback_direction(
        category="wine",
        product_name="Test Reserve",
        signals=signals,
        palette=WARM_DARK_PALETTE,
        post_type="single_image",
        target_date="2026-11-26",
        recent_creatives=[],
    )
    prompt = creative_director_prompt(
        request_data={"theme_signals": signals.as_dict()}, fallback=fallback
    )

    assert "ARCHETYPE MENU" in prompt
    for archetype in ARCHETYPE_GUIDE:
        assert archetype in prompt
    assert "the calendar leads" in prompt
    assert "let the bottle lead" in prompt
    # The compliance floor has to survive every prompt rewrite.
    assert "never place a person, hand, or face in the scene" in prompt


def test_story_posts_get_a_larger_product_without_breaking_the_bound() -> None:
    signals = theme_signals(holidays=[], theme=None, palette=WARM_DARK_PALETTE)
    for family in _FAMILIES:
        assert isinstance(family, _Family)
        assert family.scale + 0.06 <= 0.86

    story = fallback_direction(
        category="whiskey",
        product_name="Test Reserve",
        signals=signals,
        palette=WARM_DARK_PALETTE,
        post_type="story",
        target_date="2026-03-01",
        recent_creatives=[],
    )
    single = fallback_direction(
        category="whiskey",
        product_name="Test Reserve",
        signals=signals,
        palette=WARM_DARK_PALETTE,
        post_type="single_image",
        target_date="2026-03-01",
        recent_creatives=[],
    )
    assert story.bottle_scale > single.bottle_scale
