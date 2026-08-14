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

#: Direct peer-to-peer commerce. Meta prohibits the sale or transfer of alcohol between individuals
#: and does not allow an unverified transaction to be arranged inside a post or a DM thread. The
#: account must read as *brand awareness* — discovery, education, foot traffic — and hand any actual
#: transaction to an age-gated external storefront.
#:
#: These phrases arrange a transaction in-channel, so they block rather than warn.
DIRECT_COMMERCE: tuple[str, ...] = (
    "dm us to order",
    "dm to order",
    "dm us to buy",
    "dm to buy",
    "dm for price",
    "dm for pricing",
    "dm us for price",
    "dm me",
    "dm us",
    "dms are open",
    "slide into our dms",
    "message us to order",
    "message us to buy",
    "message to order",
    "pm us",
    "inbox us",
    "whatsapp us",
    "text us to order",
    "call to order",
    "call us to order",
    "order in the comments",
    "comment to order",
    "comment sold",
    "first come first served in the comments",
    "venmo",
    "cash app",
    "cashapp",
    "zelle",
    "paypal",
    "pay on delivery",
    "cash on delivery",
    "we deliver to your door",
    "delivered to your door",
    "ships to your door",
    "we ship",
    "we ship nationwide",
    "free shipping",
    "add to cart",
    "checkout with us",
    "reserve yours by dm",
    "hold one for you",
)

#: Purchase prompts that are legal but only safe when they point at an age-gated storefront rather
#: than at us. Advisory: "shop now" over a bio link to a 21+ checkout is normal retail, so blocking it
#: would stop legitimate posts — but a reviewer should confirm where it actually points.
PURCHASE_PROMPT: tuple[str, ...] = (
    "buy now",
    "order now",
    "shop now",
    "buy it now",
    "place your order",
    "purchase now",
    "grab yours now",
    "order today",
    "on sale now",
)

#: Wording that keeps the account on the safe side of the line: availability, discovery, education,
#: and foot traffic. Used by the prompt builder, and by the sanitiser when it has to replace a
#: transactional CTA with something publishable.
SAFE_CTA_PATTERNS: tuple[str, ...] = (
    "Available now in-store at {store}.",
    "On the shelf at {store} this week.",
    "Come find it at {store}.",
    "Check the link in our bio for current inventory.",
    "Ask our team in-store — we will point you to the right shelf.",
    "See what's in stock through the link in our bio.",
)

#: The stock phrases that make a caption read as machine-written.
#:
#: This one is a *quality* list rather than a legal one, and it is advisory for that reason: nothing
#: here is prohibited, it is just the vocabulary every AI-written alcohol post on the platform
#: already uses. The prompt bans these shapes (`ANTI_GENERIC_RULES`); this catches what slips
#: through, so the reviewer sees it before the client does. Paid placement is the reason it earns a
#: check at all — generic copy in an ad set costs money per scroll-past.
AI_TELLS: tuple[str, ...] = (
    "elevate your",
    "elevate the",
    "unlock the",
    "discover the difference",
    "indulge in",
    "treat yourself",
    "say hello to",
    "look no further",
    "whether you're",
    "whether you are",
    "picture this",
    "cheers to",
    "here's to",
    "raise a glass to",
    "perfect for",
    "the perfect",
    "must-have",
    "must have",
    "game-changer",
    "game changer",
    "curated",
    "crafted to perfection",
    "a symphony of",
    "notes of pure",
    "experience like no other",
    "next level",
    "hidden gem",
    "your new go-to",
    "let's dive in",
    "in today's world",
    "look no further than",
    "when it comes to",
    "nothing beats",
    "we've got you covered",
    "level up",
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
RULE_NO_DIRECT_COMMERCE = "no_direct_commerce"
RULE_NO_PRICE_IN_COPY = "no_price_in_copy"
RULE_PURCHASE_PROMPT = "purchase_prompt_needs_age_gate"
RULE_COPY_READS_AS_AI = "copy_reads_as_ai"
RULE_ASSET_RIGHTS = "asset_rights_cleared"
#: A video that does not move. The text rules and the asset check both pass on a frozen clip, so
#: without this a still image with grain reaches a reviewer as a finished Reel.
RULE_VIDEO_MOTION = "video_has_motion"
#: A silent AAC stream is technically present but is not an intentional marketing audio layer.
RULE_VIDEO_AUDIO = "video_audio_is_market_ready"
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
    "direct_commerce": DIRECT_COMMERCE,
    "purchase_prompt": PURCHASE_PROMPT,
    "ai_tells": AI_TELLS,
}
