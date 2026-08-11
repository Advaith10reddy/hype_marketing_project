"""Making generated copy publishable before a human ever sees it.

The checker in `checker.py` is the gate: it decides what may be approved. This module is the thing
that stops the gate from being hit in the first place, by rewriting the two failures the model makes
most often and that a reviewer would otherwise fix by hand on every single draft:

* **A shelf price in the caption.** Meta reads a price plus a purchase prompt as an offer to sell
  alcohol, which is the peer-to-peer commerce it prohibits. Availability replaces it.
* **A transactional CTA** — "DM us to order", "we ship", a payment handle. Those arrange an
  unverified transaction inside the channel.

Two properties matter here:

* **This is not a substitute for the checker.** Nothing in this file is trusted. Sanitised copy goes
  through `check_draft` exactly as unsanitised copy would, so a phrasing this module fails to catch
  still blocks at the gate rather than reaching Instagram.
* **It removes, it does not paraphrase.** Rewriting a sentence with another model call would be
  another chance to invent a claim about a regulated product. Dropping the offending sentence and
  substituting a fixed, known-safe line cannot introduce anything new.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.modules.compliance import rules as rule_lists
from app.modules.compliance.checker import PRICE_PATTERNS, find_terms

#: Sentence-ish split. The separator is captured so a rejoin preserves the caption's line breaks —
#: the blank line before the age/responsibility footer is load-bearing, and collapsing it would turn
#: every sanitised caption into a wall of text. Newlines count as boundaries because captions are
#: written in short broken lines rather than prose.
_SENTENCE_SPLIT = re.compile(r"((?<=[.!?])[ \t]+|\n+)")

_DOUBLE_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([.,;:!?])")
#: A fragment left behind by a removal that carries no words — stray punctuation and dashes only.
#: Em and en dashes are written as escapes rather than literals: they are visually ambiguous with a
#: hyphen inside a character class, and models emit all three.
_EMPTY_FRAGMENT = re.compile("^[\\s.,;:!?\\u2014\\u2013-]*$")


@dataclass(slots=True)
class SanitizedCopy:
    """The cleaned copy plus what had to be removed, for the reviewer and the audit trail."""

    caption: str
    first_comment: str | None
    cta: str | None
    #: Human-readable notes: what was removed and why. Stored on the draft's generation metadata.
    removals: list[str]

    @property
    def changed(self) -> bool:
        return bool(self.removals)


def strip_prices(text: str) -> tuple[str, list[str]]:
    """Remove every price-shaped fragment, returning the cleaned text and what was cut.

    `PRICE_PATTERNS` already swallows the phrase that introduces the number, so "Yours for $24.99."
    becomes "Yours." rather than the compliant nonsense "Yours for.". Only whitespace and punctuation
    debris is left to tidy up here.
    """
    if not text:
        return text, []

    removed: list[str] = []
    cleaned = text
    for pattern in PRICE_PATTERNS:

        def _capture(match: re.Match[str]) -> str:
            fragment = match.group(0).strip()
            if fragment:
                removed.append(fragment)
            return " "

        cleaned = pattern.sub(_capture, cleaned)

    if not removed:
        return text, []

    return _tidy(cleaned), removed


def strip_direct_commerce(text: str, terms: tuple[str, ...]) -> tuple[str, list[str]]:
    """Drop whole sentences that arrange a transaction in-channel.

    Sentence granularity is the point. Deleting only the phrase leaves "To order, just and we'll hold
    one" — still an offer, now an incoherent one. The sentence is the smallest unit that carries the
    intent, so the sentence is what goes.
    """
    if not text:
        return text, []

    removed: list[str] = []
    kept: list[str] = []
    # `split` with a capturing group yields sentence, separator, sentence, separator, ... so odd
    # indices are the separators and are copied through untouched.
    for index, fragment in enumerate(_SENTENCE_SPLIT.split(text)):
        if index % 2 == 1:
            kept.append(fragment)
            continue
        if find_terms(fragment, terms):
            removed.append(fragment.strip())
            continue
        kept.append(fragment)

    if not removed:
        return text, []

    return _tidy("".join(kept)), removed


def safe_cta(store_name: str | None) -> str:
    """A known-safe replacement CTA: availability and foot traffic, never a transaction."""
    store = (store_name or "").strip()
    if store:
        return rule_lists.SAFE_CTA_PATTERNS[0].format(store=store)
    return rule_lists.SAFE_CTA_PATTERNS[3]


def sanitize_copy(
    *,
    caption: str,
    first_comment: str | None,
    cta: str | None,
    store_name: str | None = None,
    direct_commerce_terms: tuple[str, ...] = rule_lists.DIRECT_COMMERCE,
) -> SanitizedCopy:
    """Clean a generated post so it reads as brand awareness rather than an offer to sell."""
    removals: list[str] = []

    caption, price_hits = strip_prices(caption)
    removals += [f"price removed from caption: {hit}" for hit in price_hits]
    caption, commerce_hits = strip_direct_commerce(caption, direct_commerce_terms)
    removals += [f"direct-sales line removed from caption: {hit}" for hit in commerce_hits]

    if first_comment:
        first_comment, price_hits = strip_prices(first_comment)
        removals += [f"price removed from first comment: {hit}" for hit in price_hits]
        first_comment, commerce_hits = strip_direct_commerce(first_comment, direct_commerce_terms)
        removals += [
            f"direct-sales line removed from first comment: {hit}" for hit in commerce_hits
        ]

    if cta:
        original_cta = cta
        cta, price_hits = strip_prices(cta)
        cta, commerce_hits = strip_direct_commerce(cta, direct_commerce_terms)
        if price_hits or commerce_hits:
            # A CTA is one line; once the offending part is gone there is rarely a usable sentence
            # left, and a post with no call to action is a worse outcome than a generic safe one.
            cta = safe_cta(store_name)
            removals.append(f"call to action replaced (was: {original_cta.strip()})")

    return SanitizedCopy(
        caption=caption,
        first_comment=first_comment,
        cta=cta,
        removals=removals,
    )


def _tidy(text: str) -> str:
    """Collapse the whitespace and punctuation debris a removal leaves behind.

    Paragraph breaks survive — a run of blank lines collapses to one blank line rather than to
    nothing, because the age/responsibility footer is expected to sit on its own line and the
    checker looks for it there.
    """
    lines: list[str] = []
    for line in text.split("\n"):
        line = _DOUBLE_SPACE.sub(" ", line)
        line = _SPACE_BEFORE_PUNCT.sub(r"\1", line)
        line = line.strip()
        # A line that is nothing but leftover punctuation ("." or "—") is debris; a genuinely empty
        # line is a paragraph break and is kept.
        if line and _EMPTY_FRAGMENT.match(line):
            continue
        lines.append(line)

    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
