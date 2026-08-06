"""What the reviewers taught us, turned into prompt guidance.

`generation_feedback` has been filling up since Phase 3: every edit, every rejection, every
approved-without-changes. This module reads it back as a **quality signal** rather than a log.

Two outputs:

* **Guidance lines** appended to the generation system prompt, each one traceable to a count of real
  reviewer actions. Nothing goes in on a hunch, and the whole set is versioned so the next month's
  approval-without-edits rate can be compared against a specific prompt rather than a vibe.
* **The approval-without-edits rate** over time — the flywheel metric from `PHASE-6` task 10. If the
  learning works, this number goes up; if it does not, that is visible instead of assumed.

Pure: rows in, findings out.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.approvals.models import FeedbackSignal

#: How many times reviewers must do the same thing before it becomes guidance. Below this it is one
#: reviewer's taste on one bad day, and baking that into every future post makes the copy worse.
MIN_SIGNAL_COUNT = 3

#: Guidance lines are capped: a system prompt that ends with twenty accumulated corrections stops being
#: followed at all.
MAX_GUIDANCE_LINES = 5

#: Signals meaning a human changed the copy, as opposed to accepting it.
EDIT_SIGNALS = frozenset(
    {
        FeedbackSignal.EDITED_CAPTION,
        FeedbackSignal.EDITED_HASHTAGS,
        FeedbackSignal.EDITED_CTA,
        FeedbackSignal.REJECTED_TONE,
        FeedbackSignal.REJECTED_COMPLIANCE,
        FeedbackSignal.REGENERATION_REQUESTED,
    }
)


@dataclass(frozen=True, slots=True)
class FeedbackEvent:
    signal: FeedbackSignal
    occurred_on: date
    draft_id: str | None = None
    before: str | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True)
class GuidanceLine:
    line: str
    signal: FeedbackSignal
    count: int

    def as_dict(self) -> dict[str, Any]:
        return {"line": self.line, "signal": self.signal.value, "count": self.count}


@dataclass(slots=True)
class FeedbackSummary:
    total_events: int
    counts: dict[str, int]
    drafts_reviewed: int
    drafts_approved_clean: int
    #: Percentage, or None when nothing has been reviewed yet. Never fabricate a rate from no data.
    approval_without_edits_rate: Decimal | None
    caption_length_target: int | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_events": self.total_events,
            "counts": self.counts,
            "drafts_reviewed": self.drafts_reviewed,
            "drafts_approved_clean": self.drafts_approved_clean,
            "approval_without_edits_rate": (
                str(self.approval_without_edits_rate)
                if self.approval_without_edits_rate is not None
                else None
            ),
            "caption_length_target": self.caption_length_target,
            "notes": self.notes,
        }


def summarise(events: list[FeedbackEvent]) -> FeedbackSummary:
    counts: dict[str, int] = {}
    for event in events:
        counts[event.signal.value] = counts.get(event.signal.value, 0) + 1

    per_draft = _group_by_draft(events)
    clean = sum(1 for signals in per_draft.values() if _is_clean(signals))
    reviewed = len(per_draft)

    notes: list[str] = []
    swapped = counts.get(FeedbackSignal.SWAPPED_ASSET.value, 0)
    if swapped >= MIN_SIGNAL_COUNT:
        # Worth saying, but not prompt guidance: the model does not choose the image, the asset
        # selector does. Telling the copywriter about it would change nothing.
        notes.append(
            f"Reviewers swapped the chosen image {swapped} times. That is an asset-library problem, "
            "not a copy problem — look at what is cleared and tagged for these products."
        )

    return FeedbackSummary(
        total_events=len(events),
        counts=counts,
        drafts_reviewed=reviewed,
        drafts_approved_clean=clean,
        approval_without_edits_rate=(
            (Decimal(clean) / Decimal(reviewed) * 100).quantize(Decimal("0.1"))
            if reviewed
            else None
        ),
        caption_length_target=_caption_length_target(events),
        notes=notes,
    )


def _group_by_draft(events: list[FeedbackEvent]) -> dict[str, set[FeedbackSignal]]:
    grouped: dict[str, set[FeedbackSignal]] = {}
    for event in events:
        if event.draft_id is None:
            continue
        grouped.setdefault(event.draft_id, set()).add(event.signal)
    return grouped


def _is_clean(signals: set[FeedbackSignal]) -> bool:
    """Approved with nothing changed. An edit anywhere in a draft's history disqualifies it — the
    metric is "did we get it right first time", and a later fix does not undo the first miss."""
    return FeedbackSignal.APPROVED_AS_IS in signals and not (signals & EDIT_SIGNALS)


def _caption_length_target(events: list[FeedbackEvent]) -> int | None:
    """Where reviewers actually land when they shorten a caption.

    Only counts edits that made the caption shorter; an edit that lengthened it is a different problem
    and averaging the two together would produce a target nobody wants.
    """
    shortened = [
        len(event.after)
        for event in events
        if event.signal is FeedbackSignal.EDITED_CAPTION
        and event.before
        and event.after
        and len(event.after) < len(event.before)
    ]
    if len(shortened) < MIN_SIGNAL_COUNT:
        return None
    median = int(statistics.median(shortened))
    # Rounded to the nearest 50: a target of "about 450 characters" is guidance, "437" is false
    # precision from a handful of edits.
    return max(50, round(median / 50) * 50)


def derive_guidance(summary: FeedbackSummary) -> list[GuidanceLine]:
    """Build the prompt additions. Every line names what reviewers did and how often."""
    lines: list[GuidanceLine] = []

    def count(signal: FeedbackSignal) -> int:
        return summary.counts.get(signal.value, 0)

    compliance = count(FeedbackSignal.REJECTED_COMPLIANCE)
    if compliance >= MIN_SIGNAL_COUNT:
        lines.append(
            GuidanceLine(
                line=(
                    f"Reviewers have rejected {compliance} drafts for compliance wording. Re-read the "
                    "MUST NOT list before writing. If a phrase might read as a health benefit, an "
                    "effect on the drinker, or a superlative you cannot substantiate, leave it out — a "
                    "plainer sentence always passes."
                ),
                signal=FeedbackSignal.REJECTED_COMPLIANCE,
                count=compliance,
            )
        )

    tone = count(FeedbackSignal.REJECTED_TONE)
    if tone >= MIN_SIGNAL_COUNT:
        lines.append(
            GuidanceLine(
                line=(
                    f"Reviewers have rejected {tone} drafts for tone. Write like a shop assistant who "
                    "knows the shelf, not an advertiser: one concrete detail about this bottle, no "
                    "hype adjectives, no exclamation marks."
                ),
                signal=FeedbackSignal.REJECTED_TONE,
                count=tone,
            )
        )

    caption_edits = count(FeedbackSignal.EDITED_CAPTION)
    if caption_edits >= MIN_SIGNAL_COUNT:
        if summary.caption_length_target is not None:
            line = (
                f"Reviewers shortened {caption_edits} captions, usually landing around "
                f"{summary.caption_length_target} characters. Aim for that length: make the first line "
                "carry the idea and cut anything that repeats it."
            )
        else:
            line = (
                f"Reviewers edited {caption_edits} captions. Tighten the copy — one idea per caption, "
                "front-loaded, and no sentence that only restates the previous one."
            )
        lines.append(
            GuidanceLine(line=line, signal=FeedbackSignal.EDITED_CAPTION, count=caption_edits)
        )

    hashtag_edits = count(FeedbackSignal.EDITED_HASHTAGS)
    if hashtag_edits >= MIN_SIGNAL_COUNT:
        lines.append(
            GuidanceLine(
                line=(
                    f"Reviewers changed the hashtags on {hashtag_edits} drafts. Use fewer, and only "
                    "ones specific to this bottle, its category, or its region — generic tags get cut."
                ),
                signal=FeedbackSignal.EDITED_HASHTAGS,
                count=hashtag_edits,
            )
        )

    cta_edits = count(FeedbackSignal.EDITED_CTA)
    if cta_edits >= MIN_SIGNAL_COUNT:
        lines.append(
            GuidanceLine(
                line=(
                    f"Reviewers rewrote {cta_edits} calls to action. Keep it to one short invitation to "
                    "come into the shop or ask the team — no urgency language, no countdowns."
                ),
                signal=FeedbackSignal.EDITED_CTA,
                count=cta_edits,
            )
        )

    lines.sort(key=lambda item: -item.count)
    return lines[:MAX_GUIDANCE_LINES]


def weekly_trend(events: list[FeedbackEvent], *, weeks: int = 12) -> list[dict[str, Any]]:
    """Approval-without-edits rate per week, oldest first — the quality flywheel, plotted.

    A draft is counted in the week of its first feedback event, so a draft reviewed on Monday and fixed
    on Thursday stays in one week rather than being counted twice.
    """
    first_seen: dict[str, date] = {}
    signals: dict[str, set[FeedbackSignal]] = {}
    for event in events:
        if event.draft_id is None:
            continue
        current = first_seen.get(event.draft_id)
        if current is None or event.occurred_on < current:
            first_seen[event.draft_id] = event.occurred_on
        signals.setdefault(event.draft_id, set()).add(event.signal)

    buckets: dict[date, list[bool]] = {}
    for draft_id, day in first_seen.items():
        week_start = day - timedelta(days=day.weekday())
        buckets.setdefault(week_start, []).append(_is_clean(signals[draft_id]))

    series: list[dict[str, Any]] = []
    for week_start in sorted(buckets)[-weeks:]:
        outcomes = buckets[week_start]
        clean = sum(1 for value in outcomes if value)
        series.append(
            {
                "week_start": week_start.isoformat(),
                "drafts_reviewed": len(outcomes),
                "approved_without_edits": clean,
                "rate": str(
                    (Decimal(clean) / Decimal(len(outcomes)) * 100).quantize(Decimal("0.1"))
                ),
            }
        )
    return series


def next_version(previous: str | None, today: date) -> str:
    """Date-and-counter versions, e.g. `2026-08-05.1` then `2026-08-05.2`.

    Readable at a glance in a draft's `generation_meta`, which is where someone debugging a bad run
    will actually be looking.
    """
    stamp = today.isoformat()
    if previous and previous.startswith(stamp):
        _, _, suffix = previous.partition(".")
        try:
            return f"{stamp}.{int(suffix) + 1}"
        except ValueError:
            return f"{stamp}.1"
    return f"{stamp}.1"
