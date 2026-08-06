"""The prohibited-content vocabulary.

Taken from `03-COMPLIANCE-AND-GUARDRAILS.md`. These are defaults: the client can extend or replace any
list through `org_settings.compliance_strings`, which is the point — the terms that matter change with
the category, the platform, and whatever a regulator said last month, and none of that should need a
deploy.

Matching is done on word boundaries so "winemaking" never trips the "wine" family and "classic" never
trips "class". Over-matching trains reviewers to click past warnings, which is worse than not warning.
"""

from __future__ import annotations

#: Health and medical claims. The single most common way alcohol copy becomes illegal.
HEALTH_CLAIMS: tuple[str, ...] = (
    "healthy",
    "health benefits",
    "good for you",
    "cures",
    "cure",
    "heals",
    "medicinal",
    "medicine",
    "boosts immunity",
    "immune",
    "antioxidant",
    "detox",
    "cleanse",
    "hangover-free",
    "no hangover",
    "hangover free",
    "guilt-free",
    "low calorie",
    "calorie free",
    "sugar free",
    "keto friendly",
    "weight loss",
    "heart healthy",
    "doctor recommended",
    "therapeutic",
)

#: Overconsumption and intoxication framing.
OVERCONSUMPTION: tuple[str, ...] = (
    "get drunk",
    "getting drunk",
    "get wasted",
    "get smashed",
    "get hammered",
    "get plastered",
    "blackout",
    "black out",
    "wasted",
    "hammered",
    "plastered",
    "chug",
    "chugging",
    "shotgun",
    "binge",
    "bottoms up",
    "drink till",
    "drink until",
    "shots till you drop",
    "keep them coming",
    "one more round",
    "pre-game",
    "pregame",
    "liquid courage",
    "drown your sorrows",
    "drink your problems away",
    "need a drink",
    "deserve a drink",
    "wine mom",
    "day drinking",
    "power hour",
)

#: Appeals to minors.
MINOR_APPEAL: tuple[str, ...] = (
    "candy",
    "candies",
    "juice box",
    "cartoon",
    "kiddie",
    "kid-friendly",
    "for kids",
    "teen",
    "teens",
    "high school",
    "middle school",
    "prom",
    "spring break",
    "gummy",
    "gummies",
    "lunchbox",
    "playground",
    "underage",
)

#: Drinking paired with operating anything.
IMPAIRED_ACTIVITY: tuple[str, ...] = (
    "drink and drive",
    "drinking and driving",
    "one for the road",
    "roadie",
    "road soda",
    "behind the wheel",
    "boat day drink",
    "drive home after",
    "designated drinker",
)

#: Claims we cannot substantiate.
UNSUPPORTED_CLAIMS: tuple[str, ...] = (
    "the strongest",
    "strongest available",
    "guaranteed to",
    "guarantees",
    "proven to",
    "clinically",
    "scientifically proven",
    "world's best",
    "the best in the world",
    "unbeatable",
    "miracle",
)

#: Pregnancy.
PREGNANCY: tuple[str, ...] = (
    "pregnant",
    "pregnancy",
    "expecting mother",
    "mom-to-be",
    "baby bump",
)

#: TikTok scrutinises alcohol content especially hard, so promotional framing is flagged there even
#: when it would pass elsewhere (`03-COMPLIANCE-AND-GUARDRAILS.md` § Platform-specific).
TIKTOK_SENSITIVE: tuple[str, ...] = (
    "buy now",
    "shop now",
    "order now",
    "on sale",
    "discount",
    "% off",
    "limited time offer",
    "link in bio to buy",
)

#: Rule identifiers, stable because they are stored in `compliance_report` and rendered in the UI.
RULE_AGE_RESPONSIBILITY = "age_responsibility_present"
RULE_REQUIRED_HASHTAGS = "required_hashtags_present"
RULE_NO_HEALTH_CLAIMS = "no_health_claims"
RULE_NO_OVERCONSUMPTION = "no_overconsumption"
RULE_NO_MINOR_APPEAL = "no_minor_appeal"
RULE_NO_IMPAIRED_ACTIVITY = "no_impaired_activity"
RULE_NO_UNSUPPORTED_CLAIMS = "no_unsupported_claims"
RULE_NO_PREGNANCY = "no_pregnancy_encouragement"
RULE_ASSET_RIGHTS = "asset_rights_cleared"
RULE_PLATFORM_LIMITS = "platform_limits"
RULE_TIKTOK = "platform_specific_tiktok"
#: Phase 6 — a public reply is public content, so it gets its own length rule.
RULE_REPLY_LENGTH = "reply_length"

#: Which config key overrides which list.
CONFIG_KEYS: dict[str, tuple[str, ...]] = {
    "health_claims": HEALTH_CLAIMS,
    "overconsumption": OVERCONSUMPTION,
    "minor_appeal": MINOR_APPEAL,
    "impaired_activity": IMPAIRED_ACTIVITY,
    "unsupported_claims": UNSUPPORTED_CLAIMS,
    "pregnancy": PREGNANCY,
    "tiktok_sensitive": TIKTOK_SENSITIVE,
}
