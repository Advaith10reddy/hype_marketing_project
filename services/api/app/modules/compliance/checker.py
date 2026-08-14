"""The deterministic compliance checker — the gate that decides what a human is allowed to approve.

`03-COMPLIANCE-AND-GUARDRAILS.md` describes a two-layer defence. Layer one is guidance in the
generation prompt; this is layer two, and it is the one that actually blocks. Generation-time guidance
is explicitly not trusted on its own.

Design rules:

* **Pure.** Takes a draft's content and its configuration, returns a report. No database, no clock, so
  every rule is exactly testable.
* **Fails closed.** Anything uncertain is a failure. A false block costs a reviewer thirty seconds; a
  false pass costs a licensed retailer their Meta account.
* **Explains itself.** Every failure names the rule and the exact text that triggered it, because a
  reviewer who cannot see why will learn to override without reading.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.compliance import rules as rule_lists
from app.modules.generation.enums import EngagementType
from app.modules.integrations.audio_qa import AudioQAReport
from app.modules.integrations.motion_qa import MotionReport, describe_failure

#: Instagram's published limits. Exceeding them means the platform rejects the post at publish time,
#: so this is a correctness check as much as a compliance one.
MAX_CAPTION_CHARS = 2200
MAX_HASHTAGS = 30

DEFAULT_AGE_DISCLAIMER = "21+ only."
DEFAULT_RESPONSIBILITY_LINE = "Please drink responsibly."

#: The words that introduce a price. They are folded into the patterns rather than stripped in a
#: second pass, so a removal takes the whole phrase atomically: deleting only the number out of
#: "Yours for $24.99." leaves "Yours for." — compliant, and not English. Matching them separately was
#: worse still, because "only" also appears in "21+ only." and stripping it there breaks the
#: age disclaimer the checker is about to look for.
_PRICE_LEAD = (
    r"(?:(?<!\w)(?:for|at|just|only|now|from|starting\s+at|priced\s+at|price[sd]?\s+at|"
    r"retails?\s+(?:at|for)|yours\s+for)\s+)?"
)

#: Any way a shelf price can appear in copy. A false positive costs a reviewer one edit; a price
#: sitting next to a purchase prompt is exactly the pattern Meta reads as an unverified alcohol
#: transaction, and that costs a licensed retailer their business account.
#:
#: Bottle specs are numbers but not money, so "43% ABV", "750ml", "aged 12 years" and "only 2 left"
#: must never match. That is why the branch with no currency marker at all insists on a two-decimal
#: fraction — the shape a price takes when it is written without a symbol.
PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # $24, $24.99, $1,299 — with or without a space after the sign.
    re.compile(_PRICE_LEAD + r"\$\s?\d[\d,]*(?:\.\d{1,2})?", re.IGNORECASE),
    # 24 dollars / 24 bucks / 24 USD
    re.compile(
        _PRICE_LEAD + r"(?<!\w)\d[\d,]*(?:\.\d{1,2})?\s?(?:dollars?|bucks?|usd)(?!\w)",
        re.IGNORECASE,
    ),
    # priced at 24.99 / just 19.99 / retails for 30.00 — no symbol, so a cents fraction is required.
    re.compile(
        r"(?<!\w)(?:priced\s+at|price[sd]?\s+at|retails?\s+(?:at|for)|just|only|yours\s+for|now)"
        r"\s+\d[\d,]*\.\d{2}(?!\w)",
        re.IGNORECASE,
    ),
)


@dataclass(slots=True)
class CheckResult:
    rule: str
    passed: bool
    matched: list[str] = field(default_factory=list)
    detail: str | None = None
    #: Advisory findings never block; they are shown to the reviewer as things worth a second look.
    advisory: bool = False

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"rule": self.rule, "passed": self.passed}
        if self.matched:
            payload["matched"] = self.matched
        if self.detail:
            payload["detail"] = self.detail
        if self.advisory:
            payload["advisory"] = True
        return payload


@dataclass(slots=True)
class ComplianceReport:
    checks: list[CheckResult]

    @property
    def blocking_failures(self) -> list[CheckResult]:
        return [check for check in self.checks if not check.passed and not check.advisory]

    @property
    def passed(self) -> bool:
        return not self.blocking_failures

    def as_dict(self) -> dict[str, Any]:
        return {
            "checks": [check.as_dict() for check in self.checks],
            "overall": "passed" if self.passed else "failed",
            "blocking_failures": [check.rule for check in self.blocking_failures],
        }


@dataclass(slots=True)
class ComplianceConfig:
    """Everything the checker needs from `org_settings`, resolved before checking."""

    age_disclaimer: str = DEFAULT_AGE_DISCLAIMER
    responsibility_line: str = DEFAULT_RESPONSIBILITY_LINE
    required_hashtags: tuple[str, ...] = ()
    health_claims: tuple[str, ...] = rule_lists.HEALTH_CLAIMS
    overconsumption: tuple[str, ...] = rule_lists.OVERCONSUMPTION
    minor_appeal: tuple[str, ...] = rule_lists.MINOR_APPEAL
    impaired_activity: tuple[str, ...] = rule_lists.IMPAIRED_ACTIVITY
    unsupported_claims: tuple[str, ...] = rule_lists.UNSUPPORTED_CLAIMS
    pregnancy: tuple[str, ...] = rule_lists.PREGNANCY
    tiktok_sensitive: tuple[str, ...] = rule_lists.TIKTOK_SENSITIVE
    direct_commerce: tuple[str, ...] = rule_lists.DIRECT_COMMERCE
    purchase_prompt: tuple[str, ...] = rule_lists.PURCHASE_PROMPT
    ai_tells: tuple[str, ...] = rule_lists.AI_TELLS

    @classmethod
    def from_settings(cls, raw: dict[str, Any] | None) -> ComplianceConfig:
        """Build from client-editable config, keeping the defaults for anything absent or malformed.

        Note the asymmetry: a client may *extend* the blocked vocabulary freely, and may replace a
        list, but a broken value falls back to the safe default rather than to "no rule".
        """
        if not raw:
            return cls()

        def resolve(key: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
            value = raw.get(key)
            if isinstance(value, list) and value:
                terms = tuple(str(item).strip().lower() for item in value if str(item).strip())
                if terms:
                    return terms
            extra = raw.get(f"extra_{key}")
            if isinstance(extra, list) and extra:
                additions = tuple(str(item).strip().lower() for item in extra if str(item).strip())
                return fallback + additions
            return fallback

        required = raw.get("required_hashtags") or []
        return cls(
            age_disclaimer=str(raw.get("age_disclaimer") or DEFAULT_AGE_DISCLAIMER),
            responsibility_line=str(raw.get("responsibility_line") or DEFAULT_RESPONSIBILITY_LINE),
            required_hashtags=tuple(str(tag) for tag in required if str(tag).strip()),
            health_claims=resolve("health_claims", rule_lists.HEALTH_CLAIMS),
            overconsumption=resolve("overconsumption", rule_lists.OVERCONSUMPTION),
            minor_appeal=resolve("minor_appeal", rule_lists.MINOR_APPEAL),
            impaired_activity=resolve("impaired_activity", rule_lists.IMPAIRED_ACTIVITY),
            unsupported_claims=resolve("unsupported_claims", rule_lists.UNSUPPORTED_CLAIMS),
            pregnancy=resolve("pregnancy", rule_lists.PREGNANCY),
            tiktok_sensitive=resolve("tiktok_sensitive", rule_lists.TIKTOK_SENSITIVE),
            direct_commerce=resolve("direct_commerce", rule_lists.DIRECT_COMMERCE),
            purchase_prompt=resolve("purchase_prompt", rule_lists.PURCHASE_PROMPT),
            ai_tells=resolve("ai_tells", rule_lists.AI_TELLS),
        )


@dataclass(slots=True)
class DraftContent:
    """The parts of a draft the checker looks at."""

    caption: str
    hashtags: list[str] = field(default_factory=list)
    first_comment: str | None = None
    cta: str | None = None
    engagement_type: EngagementType = EngagementType.NONE
    target_platforms: list[str] = field(default_factory=list)
    #: How many attached assets are cleared, and how many were attached at all.
    attached_asset_count: int = 0
    cleared_asset_count: int = 0
    needs_manual_asset: bool = False
    #: Motion measurement for a video draft, from `integrations.motion_qa.measure`. `None` for stills
    #: and for drafts whose media could not be measured — the check is skipped rather than failed, so
    #: a missing ffmpeg never becomes a content verdict.
    motion: MotionReport | None = None
    #: Final mux QA. `None` for stills; generated video always persists a report, including a
    #: fail-closed missing-audio report when no licensed bed was available.
    audio: AudioQAReport | None = None
    #: Shots the treatment planned, used to notice assembly collapsing to a single take.
    expected_shots: int | None = None

    @property
    def all_text(self) -> str:
        parts = [self.caption, self.first_comment or "", self.cta or "", " ".join(self.hashtags)]
        return "\n".join(part for part in parts if part)


def find_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    """Whole-word/phrase matching, case-insensitive.

    Word boundaries matter: without them "class" matches "classic" and "wine" matches "winemaking",
    and a checker that cries wolf gets ignored.
    """
    if not text:
        return []

    lowered = text.lower()
    found: list[str] = []
    for term in terms:
        cleaned = term.strip().lower()
        if not cleaned:
            continue
        pattern = r"(?<!\w)" + re.escape(cleaned).replace(r"\ ", r"\s+") + r"(?!\w)"
        if re.search(pattern, lowered):
            found.append(cleaned)
    return found


def _keyword_check(rule: str, text: str, terms: tuple[str, ...], detail: str) -> CheckResult:
    matched = find_terms(text, terms)
    return CheckResult(
        rule=rule,
        passed=not matched,
        matched=matched,
        detail=detail if matched else None,
    )


def check_draft(content: DraftContent, config: ComplianceConfig) -> ComplianceReport:
    """Run every rule and return the full report."""
    text = content.all_text
    checks: list[CheckResult] = []

    # --- Must include -------------------------------------------------------
    disclaimer_present = _contains_ignoring_whitespace(text, config.age_disclaimer)
    responsibility_present = _contains_ignoring_whitespace(text, config.responsibility_line)
    missing = [
        label
        for label, present in (
            (config.age_disclaimer, disclaimer_present),
            (config.responsibility_line, responsibility_present),
        )
        if not present
    ]
    checks.append(
        CheckResult(
            rule=rule_lists.RULE_AGE_RESPONSIBILITY,
            passed=not missing,
            matched=missing,
            detail=(
                "The caption or first comment must carry the age and responsibility wording."
                if missing
                else None
            ),
        )
    )

    present_tags = {tag.lower().lstrip("#") for tag in content.hashtags}
    missing_tags = [
        tag for tag in config.required_hashtags if tag.lower().lstrip("#") not in present_tags
    ]
    checks.append(
        CheckResult(
            rule=rule_lists.RULE_REQUIRED_HASHTAGS,
            passed=not missing_tags,
            matched=missing_tags,
            detail="Required hashtags are missing." if missing_tags else None,
        )
    )

    # --- Must not include ---------------------------------------------------
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_HEALTH_CLAIMS,
            text,
            config.health_claims,
            "Health or medical claims are prohibited for alcohol advertising.",
        )
    )
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_OVERCONSUMPTION,
            text,
            config.overconsumption,
            "Copy must not frame drinking as excessive, competitive, or a way to cope.",
        )
    )
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_MINOR_APPEAL,
            text,
            config.minor_appeal,
            "Copy must not appeal to anyone under legal drinking age.",
        )
    )
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_IMPAIRED_ACTIVITY,
            text,
            config.impaired_activity,
            "Copy must never associate drinking with driving or operating machinery.",
        )
    )
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_UNSUPPORTED_CLAIMS,
            text,
            config.unsupported_claims,
            "Unsupported superlatives read as claims we cannot substantiate.",
        )
    )
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_PREGNANCY,
            text,
            config.pregnancy,
            "Copy must not encourage drinking during pregnancy.",
        )
    )

    # --- Brand awareness, not direct sales ----------------------------------
    # Meta prohibits peer-to-peer alcohol commerce and unverified transactions arranged inside a post
    # or a DM. The account is positioned around discovery, education, and foot traffic; any real
    # transaction happens on an external storefront behind a 21+ age gate.
    checks.append(
        _keyword_check(
            rule_lists.RULE_NO_DIRECT_COMMERCE,
            text,
            config.direct_commerce,
            "Meta prohibits arranging an alcohol transaction in a post or a DM. Point readers to the "
            "store or to the age-gated site in the bio instead.",
        )
    )
    checks.append(_price_check(text))
    checks.append(_purchase_prompt_check(text, config))

    # --- Does it read as written by a machine? ------------------------------
    checks.append(_ai_tell_check(text, config))

    # --- Assets -------------------------------------------------------------
    checks.append(_asset_check(content))
    motion_check = _motion_check(content)
    if motion_check is not None:
        checks.append(motion_check)
    audio_check = _audio_check(content)
    if audio_check is not None:
        checks.append(audio_check)

    # --- Platform mechanics -------------------------------------------------
    checks.append(_platform_limits_check(content))

    if "tiktok" in {platform.lower() for platform in content.target_platforms}:
        checks.append(_tiktok_check(content, config))

    # --- Engagement mechanics ----------------------------------------------
    if content.engagement_type is EngagementType.GUESS_PRICE:
        checks.append(_guess_price_check(content.all_text))

    return ComplianceReport(checks=checks)


#: A reply longer than this is a form letter, and platforms truncate it anyway.
MAX_REPLY_CHARS = 500


@dataclass(slots=True)
class ReplyContent:
    """A suggested public reply to a comment (Phase 6)."""

    text: str
    target_platforms: list[str] = field(default_factory=list)
    #: The mechanic of the post being replied to, so a guess-the-price reply can be checked for a leak.
    engagement_type: EngagementType = EngagementType.NONE


def check_reply(content: ReplyContent, config: ComplianceConfig) -> ComplianceReport:
    """Run the prohibited-content rules over a reply.

    A reply is public content published by a licensed retailer, so the whole blocked vocabulary applies
    exactly as it does to a post. Two rules deliberately do **not**:

    * **The age and responsibility line is not required.** A reply is a conversational answer, not an
      advertisement, and demanding "21+ only. Please drink responsibly." at the end of "we have two left
      on the shelf" would be absurd. Reviewers who see absurd findings learn to override the checker,
      which is how a real failure gets waved through later.
    * **Assets and hashtags do not apply** — a reply has neither.

    Everything else is the same code path as the draft checker, deliberately: one vocabulary, one
    matching implementation, one place to fix a false positive.
    """
    text = content.text
    checks: list[CheckResult] = [
        _keyword_check(
            rule_lists.RULE_NO_HEALTH_CLAIMS,
            text,
            config.health_claims,
            "Health or medical claims are prohibited for alcohol advertising.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_OVERCONSUMPTION,
            text,
            config.overconsumption,
            "A reply must not frame drinking as excessive, competitive, or a way to cope.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_MINOR_APPEAL,
            text,
            config.minor_appeal,
            "A reply must not appeal to anyone under legal drinking age.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_IMPAIRED_ACTIVITY,
            text,
            config.impaired_activity,
            "A reply must never associate drinking with driving or operating machinery.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_UNSUPPORTED_CLAIMS,
            text,
            config.unsupported_claims,
            "Unsupported superlatives read as claims we cannot substantiate.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_PREGNANCY,
            text,
            config.pregnancy,
            "A reply must not encourage drinking during pregnancy.",
        ),
        _keyword_check(
            rule_lists.RULE_NO_DIRECT_COMMERCE,
            text,
            config.direct_commerce,
            "A reply must never arrange a sale. Answering 'DM us and we'll sort it out' is the exact "
            "peer-to-peer transaction Meta prohibits — send them in-store or to the bio link.",
        ),
        _price_check(text),
        _reply_length_check(text),
    ]

    if content.engagement_type is EngagementType.GUESS_PRICE:
        # Answering "how much is it?" under a guess-the-price post ruins the post. Advisory, because it
        # is a mistake rather than a breach — the same treatment the draft checker gives it.
        checks.append(_guess_price_check(text))

    return ComplianceReport(checks=checks)


def _reply_length_check(text: str) -> CheckResult:
    problems: list[str] = []
    if not text.strip():
        problems.append("the reply is empty")
    if len(text) > MAX_REPLY_CHARS:
        problems.append(f"{len(text)} characters (limit {MAX_REPLY_CHARS})")

    return CheckResult(
        rule=rule_lists.RULE_REPLY_LENGTH,
        passed=not problems,
        matched=problems,
        detail="A reply should answer the question in a sentence or two." if problems else None,
    )


def find_price_mentions(text: str) -> list[str]:
    """Every price-shaped fragment in the text, de-duplicated in first-seen order."""
    if not text:
        return []

    found: list[str] = []
    for pattern in PRICE_PATTERNS:
        for match in pattern.findall(text):
            fragment = match.strip()
            if fragment and fragment not in found:
                found.append(fragment)
    return found


def _price_check(text: str) -> CheckResult:
    """No shelf price in published copy.

    A price next to a purchase prompt is what turns a brand-awareness post into an offer to sell, and
    that is the reading of an Instagram alcohol post that gets an account actioned. Availability is
    the safe substitute: *where* it is, never *what it costs*.
    """
    matched = find_price_mentions(text)
    return CheckResult(
        rule=rule_lists.RULE_NO_PRICE_IN_COPY,
        passed=not matched,
        matched=matched,
        detail=(
            "Prices do not belong in social copy for alcohol. Say where it is available instead, and "
            "let the age-gated site in the bio carry the price."
            if matched
            else None
        ),
    )


def _purchase_prompt_check(text: str, config: ComplianceConfig) -> CheckResult:
    """Advisory: a purchase prompt is fine only if it lands on an age-gated checkout.

    "Shop now" over a bio link to a 21+ storefront is ordinary retail, so this must not block — but
    the reviewer is the only one who knows where that link actually goes.
    """
    matched = find_terms(text, config.purchase_prompt)
    return CheckResult(
        rule=rule_lists.RULE_PURCHASE_PROMPT,
        passed=not matched,
        matched=matched,
        advisory=True,
        detail=(
            "This reads as a purchase prompt. It is only safe if it sends the reader to an external "
            "site with a 21+ age gate before checkout — never to a DM, a comment, or a native shop tag."
            if matched
            else None
        ),
    )


def _ai_tell_check(text: str, config: ComplianceConfig) -> CheckResult:
    """Advisory: the copy contains stock AI-marketing phrasing.

    Quality, not legality, so it must never block — a reviewer who disagrees should be able to ship
    the post. It exists because the failure it catches is invisible until the post is live: nothing
    about "Elevate your evening with the perfect bottle" looks wrong in a review screen, and it is
    still the sentence that makes a shop's feed read like every other automated alcohol account.
    """
    matched = find_terms(text, config.ai_tells)
    return CheckResult(
        rule=rule_lists.RULE_COPY_READS_AS_AI,
        passed=not matched,
        matched=matched,
        advisory=True,
        detail=(
            "This is stock AI-marketing phrasing. Swap it for something concrete about this bottle "
            "or this shop — a region, a cask, a pairing, a shelf. Rewriting or regenerating both work."
            if matched
            else None
        ),
    )


def _asset_check(content: DraftContent) -> CheckResult:
    """Only cleared media may be published. Fails closed: no media is a failure, not a pass."""
    if content.needs_manual_asset or content.attached_asset_count == 0:
        return CheckResult(
            rule=rule_lists.RULE_ASSET_RIGHTS,
            passed=False,
            detail="No media is attached. Attach a cleared asset from the library.",
        )
    if content.cleared_asset_count < content.attached_asset_count:
        uncleared = content.attached_asset_count - content.cleared_asset_count
        return CheckResult(
            rule=rule_lists.RULE_ASSET_RIGHTS,
            passed=False,
            detail=(
                f"{uncleared} attached asset(s) are not cleared for publication. Scraped and "
                "unverified media is internal reference only."
            ),
        )
    return CheckResult(rule=rule_lists.RULE_ASSET_RIGHTS, passed=True)


def _motion_check(content: DraftContent) -> CheckResult | None:
    """Reject a video that is a still image with grain.

    Text rules and the asset check both passed on a clip that ran eight seconds with nothing at all
    happening in it, which is how it reached a reviewer in the first place. This is the arithmetic
    that catches that case.

    Returns `None` — no check at all — for stills and for media that could not be measured. An
    unmeasurable video is an infrastructure problem, and failing the draft for it would put a
    content verdict on a missing binary.
    """
    if content.motion is None or not content.motion.measured:
        return None

    failure = describe_failure(content.motion, expected_cuts=content.expected_shots)
    if failure is not None:
        return CheckResult(rule=rule_lists.RULE_VIDEO_MOTION, passed=False, detail=failure)
    return CheckResult(rule=rule_lists.RULE_VIDEO_MOTION, passed=True)


def _audio_check(content: DraftContent) -> CheckResult | None:
    if content.audio is None:
        return None
    report = content.audio
    if report.passed:
        return CheckResult(rule=rule_lists.RULE_VIDEO_AUDIO, passed=True)
    if not report.present or not report.intentional:
        detail = "The video has no intentional audio; a silent AAC stream does not count."
    elif report.clipped:
        detail = "The video audio clips at or above digital full scale."
    elif not report.measured:
        detail = "The video audio could not be decoded and measured."
    else:
        detail = "The video audio is outside the configured loudness or true-peak target."
    return CheckResult(rule=rule_lists.RULE_VIDEO_AUDIO, passed=False, detail=detail)


def _platform_limits_check(content: DraftContent) -> CheckResult:
    problems: list[str] = []
    if len(content.caption) > MAX_CAPTION_CHARS:
        problems.append(f"caption is {len(content.caption)} characters (limit {MAX_CAPTION_CHARS})")
    if len(content.hashtags) > MAX_HASHTAGS:
        problems.append(f"{len(content.hashtags)} hashtags (limit {MAX_HASHTAGS})")
    if not content.caption.strip():
        problems.append("caption is empty")

    return CheckResult(
        rule=rule_lists.RULE_PLATFORM_LIMITS,
        passed=not problems,
        matched=problems,
        detail="The platform would reject this post as-is." if problems else None,
    )


def _tiktok_check(content: DraftContent, config: ComplianceConfig) -> CheckResult:
    """TikTok prohibits paid alcohol advertising and scrutinises organic alcohol content.

    Overtly promotional wording is flagged as *advisory*: it is a risk worth a human's eyes, not a
    legal breach, and blocking it outright would stop legitimate posts.
    """
    matched = find_terms(content.all_text, config.tiktok_sensitive)
    return CheckResult(
        rule=rule_lists.RULE_TIKTOK,
        passed=not matched,
        matched=matched,
        advisory=True,
        detail=(
            "TikTok scrutinises alcohol content heavily and prohibits paid alcohol advertising. "
            "Overtly promotional wording raises the risk of a takedown — consider an educational or "
            "entertaining angle instead."
            if matched
            else None
        ),
    )


def _guess_price_check(text: str) -> CheckResult:
    """A guess-the-price post that states the price is broken, not illegal — advisory."""
    matched = re.findall(r"\$\s?\d[\d,]*(?:\.\d{2})?", text)
    return CheckResult(
        rule="guess_price_hides_price",
        passed=not matched,
        matched=matched,
        advisory=True,
        detail="This is a guess-the-price post but the caption states a price."
        if matched
        else None,
    )


def _contains_ignoring_whitespace(text: str, needle: str) -> bool:
    if not needle.strip():
        return True
    normalized_text = re.sub(r"\s+", " ", text).lower()
    normalized_needle = re.sub(r"\s+", " ", needle).lower().strip()
    return normalized_needle in normalized_text
