"""The scoring engine.

`PHASE-2` calls this "high-value, high-risk logic" and asks for thorough unit tests with fixed
fixtures. It is a pure function, so every case here is exact rather than approximate.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.enums import CampaignGoal
from app.modules.decisioning.scoring import (
    EventContext,
    HolidayContext,
    ScoringContext,
    ScoringWeights,
    build_rationale,
    score_products,
    select_commercial_candidate,
    top_matching_theme,
)
from app.modules.ingestion.metrics import ProductSignals

TARGET = date(2026, 5, 1)


def make_product(
    sku: str,
    *,
    category: ProductCategory = ProductCategory.WHISKEY,
    cost: str = "20.00",
    price: str = "40.00",
    active: bool = True,
    name: str | None = None,
) -> Product:
    product = Product(
        organization_id=uuid.uuid4(),
        sku=sku,
        name=name or f"Bottle {sku}",
        category=category,
        cost=Decimal(cost),
        price=Decimal(price),
        active=active,
    )
    product.id = uuid.uuid4()
    return product


def make_signals(product: Product, *, stock: int | None, units: int) -> ProductSignals:
    return ProductSignals(
        product_id=product.id,
        stock_on_hand=stock,
        stock_captured_at=None,
        units_sold=units,
        revenue=Decimal(0),
        window_days=28,
    )


def score(products, signals, context=None, weights=None):  # type: ignore[no-untyped-def]
    return score_products(
        products,
        {signal.product_id: signal for signal in signals},
        context or ScoringContext(target_date=TARGET),
        weights,
    )


def test_ranking_is_deterministic_for_a_fixed_dataset() -> None:
    products = [make_product("A"), make_product("B"), make_product("C")]
    signals = [make_signals(product, stock=30, units=10) for product in products]

    first = score(products, signals)
    second = score(products, signals)

    assert [c.sku for c in first.candidates] == [c.sku for c in second.candidates]
    assert [c.score for c in first.candidates] == [c.score for c in second.candidates]


def test_equal_scores_break_ties_stably_by_sku() -> None:
    """Without a tiebreak the daily post would depend on dictionary ordering."""
    products = [make_product("Z"), make_product("A"), make_product("M")]
    signals = [make_signals(product, stock=30, units=10) for product in products]

    result = score(products, signals)

    assert [c.sku for c in result.candidates] == ["A", "M", "Z"]


def test_higher_margin_outranks_lower_margin_all_else_equal() -> None:
    rich = make_product("RICH", cost="10.00", price="50.00")  # 80%
    thin = make_product("THIN", cost="45.00", price="50.00")  # 10%
    signals = [make_signals(rich, stock=30, units=10), make_signals(thin, stock=30, units=10)]

    result = score([rich, thin], signals)

    assert result.candidates[0].sku == "RICH"


def test_overstock_outranks_healthy_stock() -> None:
    """Pushing what is sitting on the shelf is the main commercial reason to post."""
    piled_up = make_product("PILE")
    normal = make_product("NORM")
    signals = [
        make_signals(piled_up, stock=400, units=8),  # deep cover = overstocked
        make_signals(normal, stock=20, units=8),
    ]

    result = score([piled_up, normal], signals)

    assert result.candidates[0].sku == "PILE"
    assert any("overstocked" in reason for reason in result.candidates[0].reasons)


def test_changing_weights_changes_the_ranking_predictably() -> None:
    """The acceptance criterion: weights are the client's strategy dial and must actually work."""
    fast = make_product("FAST", cost="30.00", price="40.00")
    slow = make_product("SLOW", cost="30.00", price="40.00")
    signals = [make_signals(fast, stock=40, units=100), make_signals(slow, stock=40, units=0)]

    push_slow = ScoringWeights(slow_mover=3.0, fast_mover=0.0, overstock=0.0, margin=0.0)
    ride_fast = ScoringWeights(slow_mover=0.0, fast_mover=3.0, overstock=0.0, margin=0.0)

    assert score([fast, slow], signals, weights=push_slow).candidates[0].sku == "SLOW"
    assert score([fast, slow], signals, weights=ride_fast).candidates[0].sku == "FAST"


def test_campaign_goal_changes_the_commercial_winner() -> None:
    profitable = make_product("PROFIT", cost="10.00", price="50.00")
    overstocked = make_product("OVERSTOCK", cost="20.00", price="30.00")
    signals = {
        profitable.id: make_signals(profitable, stock=30, units=56),
        overstocked.id: make_signals(overstocked, stock=400, units=1),
    }

    maximize = score_products(
        [profitable, overstocked],
        signals,
        ScoringContext(target_date=TARGET),
        campaign_goal=CampaignGoal.MAXIMIZE_PROFIT,
    )
    clear_stock = score_products(
        [profitable, overstocked],
        signals,
        ScoringContext(target_date=TARGET),
        campaign_goal=CampaignGoal.MOVE_OVERSTOCK,
    )

    assert maximize.candidates[0].sku == "PROFIT"
    assert clear_stock.candidates[0].sku == "OVERSTOCK"


def test_manual_category_selection_never_falls_back_to_another_category() -> None:
    whiskey = make_product("WHI", category=ProductCategory.WHISKEY, cost="5", price="50")
    rum = make_product("RUM", category=ProductCategory.RUM, cost="25", price="30")
    result = score(
        [whiskey, rum],
        [make_signals(whiskey, stock=40, units=20), make_signals(rum, stock=40, units=2)],
    )

    chosen, opportunities = select_commercial_candidate(result, ProductCategory.RUM)

    assert chosen is not None
    assert chosen.sku == "RUM"
    assert {item.category for item in opportunities} == {
        ProductCategory.WHISKEY,
        ProductCategory.RUM,
    }


def test_inactive_and_out_of_stock_products_are_excluded() -> None:
    live = make_product("LIVE")
    retired = make_product("RETIRED", active=False)
    empty = make_product("EMPTY")
    signals = [
        make_signals(live, stock=30, units=5),
        make_signals(retired, stock=30, units=5),
        make_signals(empty, stock=0, units=5),
    ]

    result = score([live, retired, empty], signals)

    assert [c.sku for c in result.candidates] == ["LIVE"]
    reasons = {exclusion.sku: exclusion.reason for exclusion in result.excluded}
    assert reasons["RETIRED"] == "inactive"
    assert reasons["EMPTY"] == "out of stock"


def test_non_alcohol_inventory_items_are_never_marketing_candidates() -> None:
    whiskey = make_product("WHISKEY")
    cigarettes = make_product("CIGARETTES", category=ProductCategory.UNCLASSIFIED)
    cigarettes.attributes = {"category_group_name": "CIGARETTES"}

    result = score(
        [whiskey, cigarettes],
        [make_signals(whiskey, stock=10, units=2), make_signals(cigarettes, stock=500, units=100)],
    )

    assert [candidate.sku for candidate in result.candidates] == ["WHISKEY"]
    assert result.excluded[0].reason == "not eligible for alcohol marketing"


def test_out_of_stock_can_be_allowed_by_configuration() -> None:
    empty = make_product("EMPTY")
    result = score(
        [empty],
        [make_signals(empty, stock=0, units=5)],
        weights=ScoringWeights(exclude_out_of_stock=False),
    )

    assert [c.sku for c in result.candidates] == ["EMPTY"]


def test_theme_focus_category_biases_selection() -> None:
    tequila = make_product("TEQ", category=ProductCategory.TEQUILA)
    whiskey = make_product("WHI", category=ProductCategory.WHISKEY, cost="5.00", price="50.00")
    signals = [make_signals(tequila, stock=30, units=5), make_signals(whiskey, stock=30, units=5)]

    context = ScoringContext(
        target_date=TARGET,
        focus_category=ProductCategory.TEQUILA,
        theme_label="Tequila Tuesday",
    )
    result = score([tequila, whiskey], signals, context)

    # The whiskey has a far better margin, so it may still score higher overall...
    chosen = top_matching_theme(result, ProductCategory.TEQUILA)
    # ...but a themed day is a promise to the audience, so the tequila is what gets picked.
    assert chosen is not None
    assert chosen.sku == "TEQ"


def test_theme_selection_falls_back_when_no_product_matches() -> None:
    """An empty tequila shelf should mean a different post, not no post."""
    whiskey = make_product("WHI", category=ProductCategory.WHISKEY)
    result = score([whiskey], [make_signals(whiskey, stock=30, units=5)])

    chosen = top_matching_theme(result, ProductCategory.TEQUILA)

    assert chosen is not None
    assert chosen.sku == "WHI"


def test_upcoming_holiday_boosts_its_categories() -> None:
    tequila = make_product("TEQ", category=ProductCategory.TEQUILA)
    gin = make_product("GIN", category=ProductCategory.GIN)
    signals = [make_signals(tequila, stock=30, units=5), make_signals(gin, stock=30, units=5)]

    context = ScoringContext(
        target_date=TARGET,
        holidays=(
            HolidayContext(
                slug="cinco-de-mayo",
                name="Cinco de Mayo",
                observed_on=TARGET + timedelta(days=4),
                categories=(ProductCategory.TEQUILA,),
                boost=1.9,
            ),
        ),
    )
    result = score([tequila, gin], signals, context)

    assert result.candidates[0].sku == "TEQ"
    assert any("Cinco de Mayo in 4 days" in reason for reason in result.candidates[0].reasons)


def test_a_holiday_beyond_the_lookahead_is_ignored() -> None:
    tequila = make_product("TEQ", category=ProductCategory.TEQUILA)
    context = ScoringContext(
        target_date=TARGET,
        holidays=(
            HolidayContext(
                slug="far",
                name="Far Away Day",
                observed_on=TARGET + timedelta(days=60),
                categories=(ProductCategory.TEQUILA,),
                boost=2.0,
            ),
        ),
    )

    result = score([tequila], [make_signals(tequila, stock=30, units=5)], context)

    assert result.candidates[0].components["holiday"] == 0.0


def test_nearby_event_boosts_hinted_categories() -> None:
    beer = make_product("BEER", category=ProductCategory.BEER)
    wine = make_product("WINE", category=ProductCategory.WINE)
    signals = [make_signals(beer, stock=30, units=5), make_signals(wine, stock=30, units=5)]

    context = ScoringContext(
        target_date=TARGET,
        events=(
            EventContext(
                title="Rangers vs Astros", starts_at=TARGET + timedelta(days=2), category="Sports"
            ),
        ),
    )
    result = score([beer, wine], signals, context)

    assert result.candidates[0].sku == "BEER"


def test_cooldown_excludes_a_recently_featured_product() -> None:
    """The acceptance criterion that keeps the feed from repeating itself."""
    recent = make_product("RECENT")
    fresh = make_product("FRESH")
    signals = [make_signals(recent, stock=30, units=5), make_signals(fresh, stock=30, units=5)]

    context = ScoringContext(
        target_date=TARGET,
        last_featured={recent.id: TARGET - timedelta(days=3)},
    )
    result = score([recent, fresh], signals, context)

    assert [c.sku for c in result.candidates] == ["FRESH"]
    assert "cooldown" in result.excluded[0].reason


def test_a_product_outside_the_cooldown_returns_but_slightly_damped() -> None:
    older = make_product("OLDER")
    never = make_product("NEVER")
    signals = [make_signals(older, stock=30, units=5), make_signals(never, stock=30, units=5)]

    context = ScoringContext(
        target_date=TARGET,
        last_featured={older.id: TARGET - timedelta(days=30)},
    )
    result = score([older, never], signals, context)

    by_sku = {candidate.sku: candidate for candidate in result.candidates}
    assert by_sku["OLDER"].components["recency_multiplier"] < 1.0
    assert by_sku["NEVER"].components["recency_multiplier"] == 1.0
    assert by_sku["NEVER"].score > by_sku["OLDER"].score


def test_unknown_cost_scores_neutrally_rather_than_zero() -> None:
    """A product with no cost recorded is unknown, not worthless."""
    unpriced = make_product("NOCOST")
    unpriced.cost = None

    result = score([unpriced], [make_signals(unpriced, stock=30, units=5)])

    assert result.candidates[0].components["margin"] > 0


def test_weights_from_settings_ignores_rubbish() -> None:
    """Weights are client-editable config; bad values must not crash the daily job."""
    weights = ScoringWeights.from_settings(
        {"margin": 2.5, "overstock": "very high", "cooldown_days": -4, "nonsense": True}
    )

    assert weights.margin == 2.5
    assert weights.overstock == ScoringWeights().overstock
    assert weights.cooldown_days == ScoringWeights().cooldown_days


def test_weights_from_settings_handles_missing_config() -> None:
    assert ScoringWeights.from_settings(None) == ScoringWeights()
    assert ScoringWeights.from_settings({}) == ScoringWeights()


def test_rationale_reads_like_a_sentence() -> None:
    tequila = make_product("TEQ", category=ProductCategory.TEQUILA, cost="20.00", price="60.00")
    context = ScoringContext(
        target_date=TARGET,
        focus_category=ProductCategory.TEQUILA,
        theme_label="Tequila Tuesday",
        holidays=(
            HolidayContext(
                slug="cinco-de-mayo",
                name="Cinco de Mayo",
                observed_on=TARGET + timedelta(days=4),
                categories=(ProductCategory.TEQUILA,),
                boost=1.9,
            ),
        ),
    )
    result = score([tequila], [make_signals(tequila, stock=400, units=6)], context)

    rationale = build_rationale(result.candidates[0], context)

    assert rationale.startswith("Bottle TEQ — ")
    assert "67% margin" in rationale
    assert "overstocked" in rationale
    assert "matches Tequila Tuesday" in rationale
    assert "Cinco de Mayo in 4 days" in rationale
    assert rationale.endswith(".")


def test_products_with_no_signals_are_excluded_not_crashed_on() -> None:
    orphan = make_product("ORPHAN")

    result = score_products([orphan], {}, ScoringContext(target_date=TARGET))

    assert result.candidates == []
    assert result.excluded[0].reason == "no signals available"
