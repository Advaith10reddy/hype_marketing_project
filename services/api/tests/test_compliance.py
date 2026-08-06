"""The compliance checker.

Alongside the scoring engine this is the highest-risk logic in the system, and it is the one whose
failure mode is legal rather than merely embarrassing. Every rule from
`03-COMPLIANCE-AND-GUARDRAILS.md` gets a test.
"""

from __future__ import annotations

from app.modules.compliance import rules
from app.modules.compliance.checker import (
    ComplianceConfig,
    DraftContent,
    check_draft,
    find_terms,
)
from app.modules.generation.enums import EngagementType

COMPLIANT_CAPTION = (
    "Our Friday staff pick is a small-batch bourbon with baking spice and toasted oak.\n\n"
    "21+ only. Please drink responsibly."
)


def content(caption: str = COMPLIANT_CAPTION, **overrides: object) -> DraftContent:
    defaults: dict[str, object] = {
        "caption": caption,
        "hashtags": ["#DrinkResponsibly", "#21Plus"],
        "attached_asset_count": 1,
        "cleared_asset_count": 1,
        "needs_manual_asset": False,
    }
    return DraftContent(**{**defaults, **overrides})  # type: ignore[arg-type]


def config(**overrides: object) -> ComplianceConfig:
    defaults: dict[str, object] = {"required_hashtags": ("#DrinkResponsibly", "#21Plus")}
    return ComplianceConfig(**{**defaults, **overrides})  # type: ignore[arg-type]


def failed_rules(report) -> set[str]:  # type: ignore[no-untyped-def]
    return {check.rule for check in report.blocking_failures}


# --- The happy path ---------------------------------------------------------


def test_a_compliant_draft_passes() -> None:
    report = check_draft(content(), config())

    assert report.passed
    assert report.as_dict()["overall"] == "passed"


# --- Must include -----------------------------------------------------------


def test_a_missing_responsibility_line_fails() -> None:
    report = check_draft(content("Great bourbon, come and get it."), config())

    assert not report.passed
    assert rules.RULE_AGE_RESPONSIBILITY in failed_rules(report)


def test_adding_the_responsibility_line_flips_the_check_to_pass() -> None:
    """Acceptance criterion: fixing the copy must actually unblock approval."""
    before = check_draft(content("Great bourbon."), config())
    after = check_draft(content("Great bourbon.\n\n21+ only. Please drink responsibly."), config())

    assert rules.RULE_AGE_RESPONSIBILITY in failed_rules(before)
    assert rules.RULE_AGE_RESPONSIBILITY not in failed_rules(after)


def test_the_disclaimer_is_accepted_from_the_first_comment_too() -> None:
    report = check_draft(
        content("Great bourbon.", first_comment="21+ only. Please drink responsibly."),
        config(),
    )

    assert rules.RULE_AGE_RESPONSIBILITY not in failed_rules(report)


def test_line_breaks_do_not_defeat_the_disclaimer_check() -> None:
    report = check_draft(
        content("Great bourbon.\n\n21+ only.\nPlease drink responsibly."), config()
    )

    assert rules.RULE_AGE_RESPONSIBILITY not in failed_rules(report)


def test_missing_required_hashtags_fail() -> None:
    report = check_draft(content(hashtags=["#Bourbon"]), config())

    assert rules.RULE_REQUIRED_HASHTAGS in failed_rules(report)


# --- Must not include -------------------------------------------------------


def test_overconsumption_language_is_blocked() -> None:
    """The acceptance criterion names this one explicitly."""
    report = check_draft(
        content(f"Let's get wasted this weekend.\n\n{COMPLIANT_CAPTION}"), config()
    )

    assert not report.passed
    assert rules.RULE_NO_OVERCONSUMPTION in failed_rules(report)
    matched = next(
        check.matched for check in report.checks if check.rule == rules.RULE_NO_OVERCONSUMPTION
    )
    assert "get wasted" in matched


def test_health_claims_are_blocked() -> None:
    report = check_draft(
        content(f"Full of antioxidants and good for you.\n\n{COMPLIANT_CAPTION}"), config()
    )

    assert rules.RULE_NO_HEALTH_CLAIMS in failed_rules(report)


def test_minor_appeal_is_blocked() -> None:
    report = check_draft(content(f"Tastes like candy.\n\n{COMPLIANT_CAPTION}"), config())

    assert rules.RULE_NO_MINOR_APPEAL in failed_rules(report)


def test_drink_driving_association_is_blocked() -> None:
    report = check_draft(content(f"Grab one for the road.\n\n{COMPLIANT_CAPTION}"), config())

    assert rules.RULE_NO_IMPAIRED_ACTIVITY in failed_rules(report)


def test_unsupported_superlatives_are_blocked() -> None:
    report = check_draft(
        content(f"Guaranteed to be the strongest.\n\n{COMPLIANT_CAPTION}"), config()
    )

    assert rules.RULE_NO_UNSUPPORTED_CLAIMS in failed_rules(report)


def test_pregnancy_references_are_blocked() -> None:
    report = check_draft(content(f"Perfect for the mom-to-be.\n\n{COMPLIANT_CAPTION}"), config())

    assert rules.RULE_NO_PREGNANCY in failed_rules(report)


def test_prohibited_terms_are_caught_in_the_first_comment_and_cta_too() -> None:
    """Every field the audience can read is checked, not just the caption."""
    from_comment = check_draft(content(first_comment="get hammered"), config())
    from_cta = check_draft(content(cta="Come get wasted"), config())

    assert rules.RULE_NO_OVERCONSUMPTION in failed_rules(from_comment)
    assert rules.RULE_NO_OVERCONSUMPTION in failed_rules(from_cta)


def test_matching_is_case_insensitive() -> None:
    report = check_draft(content(f"GET WASTED tonight.\n\n{COMPLIANT_CAPTION}"), config())

    assert rules.RULE_NO_OVERCONSUMPTION in failed_rules(report)


# --- Matching precision -----------------------------------------------------


def test_word_boundaries_prevent_false_positives() -> None:
    """A checker that cries wolf trains reviewers to click past it."""
    assert find_terms("a classic cocktail", ("class",)) == []
    assert find_terms("winemaking traditions", ("wine",)) == []
    assert find_terms("scandinavian", ("candy",)) == []
    # But the real word is still caught.
    assert find_terms("a class of its own", ("class",)) == ["class"]


def test_multi_word_phrases_tolerate_extra_whitespace() -> None:
    assert find_terms("let's get    wasted", ("get wasted",)) == ["get wasted"]
    assert find_terms("get\nwasted", ("get wasted",)) == ["get wasted"]


# --- Assets -----------------------------------------------------------------


def test_a_draft_with_no_media_fails() -> None:
    """Fails closed — no media is a failure, not a pass."""
    report = check_draft(content(attached_asset_count=0, cleared_asset_count=0), config())

    assert rules.RULE_ASSET_RIGHTS in failed_rules(report)


def test_a_draft_needing_a_manual_asset_fails() -> None:
    report = check_draft(content(needs_manual_asset=True), config())

    assert rules.RULE_ASSET_RIGHTS in failed_rules(report)


def test_uncleared_media_fails_even_when_attached() -> None:
    """Scraped media is a copyright risk, not a formatting detail."""
    report = check_draft(content(attached_asset_count=2, cleared_asset_count=1), config())

    assert rules.RULE_ASSET_RIGHTS in failed_rules(report)


# --- Platform mechanics -----------------------------------------------------


def test_an_over_length_caption_fails() -> None:
    report = check_draft(content("x" * 2300 + COMPLIANT_CAPTION), config())

    assert rules.RULE_PLATFORM_LIMITS in failed_rules(report)


def test_too_many_hashtags_fail() -> None:
    report = check_draft(
        content(hashtags=["#DrinkResponsibly", "#21Plus"] + [f"#tag{i}" for i in range(30)]),
        config(),
    )

    assert rules.RULE_PLATFORM_LIMITS in failed_rules(report)


def test_an_empty_caption_fails() -> None:
    report = check_draft(content("", first_comment="21+ only. Please drink responsibly."), config())

    assert rules.RULE_PLATFORM_LIMITS in failed_rules(report)


# --- Advisory (never blocking) ---------------------------------------------


def test_tiktok_promotional_wording_is_advisory_not_blocking() -> None:
    """TikTok risk deserves a reviewer's attention, but blocking it would stop legitimate posts."""
    report = check_draft(
        content(f"Shop now while stocks last.\n\n{COMPLIANT_CAPTION}", target_platforms=["tiktok"]),
        config(),
    )

    assert report.passed
    tiktok = next(check for check in report.checks if check.rule == rules.RULE_TIKTOK)
    assert tiktok.passed is False
    assert tiktok.advisory is True


def test_the_tiktok_rule_is_skipped_when_tiktok_is_not_targeted() -> None:
    report = check_draft(content(target_platforms=["instagram"]), config())

    assert all(check.rule != rules.RULE_TIKTOK for check in report.checks)


def test_a_guess_price_post_that_states_the_price_is_flagged() -> None:
    report = check_draft(
        content(
            f"Only $42.99 — guess the price!\n\n{COMPLIANT_CAPTION}",
            engagement_type=EngagementType.GUESS_PRICE,
        ),
        config(),
    )

    assert report.passed  # advisory only: broken mechanic, not a legal breach
    flagged = next(check for check in report.checks if check.rule == "guess_price_hides_price")
    assert flagged.passed is False


# --- Configuration ----------------------------------------------------------


def test_the_client_can_extend_the_blocked_vocabulary() -> None:
    custom = ComplianceConfig.from_settings(
        {
            "age_disclaimer": "21+ only.",
            "responsibility_line": "Please drink responsibly.",
            "extra_overconsumption": ["send it"],
        }
    )

    report = check_draft(content(f"Send it this weekend.\n\n{COMPLIANT_CAPTION}"), custom)

    assert rules.RULE_NO_OVERCONSUMPTION in failed_rules(report)
    # The defaults still apply alongside the addition.
    assert "get wasted" in custom.overconsumption


def test_the_client_can_customise_the_disclaimer_wording() -> None:
    custom = ComplianceConfig.from_settings(
        {"age_disclaimer": "Must be 21+.", "responsibility_line": "Sip smart."}
    )

    report = check_draft(content("A fine bottle.\n\nMust be 21+. Sip smart."), custom)

    assert rules.RULE_AGE_RESPONSIBILITY not in failed_rules(report)


def test_malformed_config_falls_back_to_the_safe_default() -> None:
    """A broken value must never turn into 'no rule'."""
    custom = ComplianceConfig.from_settings({"overconsumption": "not-a-list"})

    assert custom.overconsumption == rules.OVERCONSUMPTION


def test_the_report_lists_every_blocking_failure_for_the_reviewer() -> None:
    report = check_draft(
        content("Get wasted, it's good for you.", attached_asset_count=0, cleared_asset_count=0),
        config(),
    )
    payload = report.as_dict()

    assert payload["overall"] == "failed"
    assert set(payload["blocking_failures"]) >= {
        rules.RULE_AGE_RESPONSIBILITY,
        rules.RULE_NO_OVERCONSUMPTION,
        rules.RULE_NO_HEALTH_CLAIMS,
        rules.RULE_ASSET_RIGHTS,
    }
    # Every failure explains itself.
    for check in report.blocking_failures:
        assert check.detail or check.matched
