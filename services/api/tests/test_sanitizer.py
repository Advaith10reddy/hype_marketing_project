"""The generation-time copy sanitiser.

The checker decides what may be approved; this decides what a reviewer ever has to look at. The
tests that matter most are the ones asserting the *output is still a usable post* — a sanitiser that
produces compliant nonsense gets switched off, and then nothing is compliant.
"""

from __future__ import annotations

from app.modules.compliance import rules
from app.modules.compliance.checker import ComplianceConfig, DraftContent, check_draft
from app.modules.compliance.sanitizer import (
    safe_cta,
    sanitize_copy,
    strip_direct_commerce,
    strip_prices,
)

FOOTER = "21+ only. Please drink responsibly."


# --- Prices -----------------------------------------------------------------


def test_a_dollar_price_is_removed() -> None:
    cleaned, removed = strip_prices("A small-batch bourbon, $24.99 this week.")

    assert "$24.99" not in cleaned
    assert removed == ["$24.99"]


def test_the_dangling_preposition_goes_with_the_number() -> None:
    """ "...just $24.99 this week." must not become "...just this week." — that is not English."""
    cleaned, _ = strip_prices("Baking spice and toasted oak, just $24.99 this week.")

    assert cleaned == "Baking spice and toasted oak, this week."


def test_a_sentence_that_was_only_a_price_disappears_entirely() -> None:
    """Nothing survives worth keeping, and an empty line is tidied away rather than left as debris."""
    assert strip_prices("Yours for $24.99.")[0] == ""


def test_spelled_out_prices_are_removed() -> None:
    cleaned, removed = strip_prices("About 30 bucks on the shelf.")

    assert "30 bucks" not in cleaned
    assert removed


def test_bottle_specs_survive() -> None:
    """The false positive that would matter: ABV, volume, and age statements are not money."""
    original = "750ml, 43% ABV, aged 12 years."
    cleaned, removed = strip_prices(original)

    assert cleaned == original
    assert removed == []


def test_text_without_a_price_is_returned_untouched() -> None:
    original = "Line one.\n\nLine two."

    assert strip_prices(original) == (original, [])


# --- Direct commerce --------------------------------------------------------


def test_a_dm_to_order_sentence_is_dropped_whole() -> None:
    cleaned, removed = strip_direct_commerce(
        "Small-batch bourbon just landed. DM us to order yours. On the shelf now.",
        rules.DIRECT_COMMERCE,
    )

    assert "DM us" not in cleaned
    assert "Small-batch bourbon just landed." in cleaned
    assert "On the shelf now." in cleaned
    assert removed == ["DM us to order yours."]


def test_paragraph_breaks_survive_a_removal() -> None:
    """The blank line before the footer is load-bearing: the checker looks for it on its own line."""
    cleaned, _ = strip_direct_commerce(
        f"A lovely rye.\nWe ship nationwide.\n\n{FOOTER}", rules.DIRECT_COMMERCE
    )

    assert cleaned == f"A lovely rye.\n\n{FOOTER}"


# --- The whole post ---------------------------------------------------------


def test_sanitised_copy_passes_the_checker() -> None:
    """The end-to-end promise: a non-compliant draft comes back publishable."""
    result = sanitize_copy(
        caption=f"Small-batch bourbon, just $24.99. DM us to order.\n\n{FOOTER}",
        first_comment=None,
        cta="DM us to order",
        store_name="Westford Wine & Spirits",
    )

    report = check_draft(
        DraftContent(
            caption=result.caption,
            cta=result.cta,
            attached_asset_count=1,
            cleared_asset_count=1,
        ),
        ComplianceConfig(),
    )

    assert report.passed, report.as_dict()["blocking_failures"]


def test_a_stripped_cta_is_replaced_rather_than_emptied() -> None:
    """A post with no call to action is a worse outcome than a generic safe one."""
    result = sanitize_copy(
        caption=f"A lovely rye.\n\n{FOOTER}",
        first_comment=None,
        cta="DM us to order yours",
        store_name="Westford",
    )

    assert result.cta == safe_cta("Westford")
    assert "Westford" in (result.cta or "")


def test_safe_cta_falls_back_when_the_store_has_no_name() -> None:
    assert "bio" in safe_cta(None).lower()


def test_compliant_copy_is_left_exactly_alone() -> None:
    caption = (
        f"Small-batch bourbon with baking spice. Available now in-store at Westford.\n\n{FOOTER}"
    )
    result = sanitize_copy(
        caption=caption, first_comment=None, cta="Available in-store", store_name="Westford"
    )

    assert result.caption == caption
    assert result.cta == "Available in-store"
    assert not result.changed


def test_every_removal_is_reported_for_the_audit_trail() -> None:
    """A silent rewrite of a regulated-category post is not acceptable."""
    result = sanitize_copy(
        caption=f"Only $19.99. We ship nationwide.\n\n{FOOTER}",
        first_comment="Venmo accepted.",
        cta="Order now for $19.99",
        store_name="Westford",
    )

    assert result.changed
    joined = " | ".join(result.removals)
    assert "caption" in joined
    assert "first comment" in joined
    assert "call to action" in joined
