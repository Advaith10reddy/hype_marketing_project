"""The video concept library.

Stills get their range from the 40 concepts in `creative_direction._FAMILIES`.  Video had none: every
clip was "bottle, nice light", which is how an eight-second render ends up indistinguishable from the
still it ships beside.  This module is the video equivalent, and it is deliberately built on three
*orthogonal* axes rather than one list of looks:

* **Format** — the narrative shape.  What kind of video is this: a joke, a satisfying macro, a staff
  pick, an explainer?
* **Motif** — what visually carries it.  Liquid, frost, light, the shelf itself, a realistic animal.
* **Subject** — what it is *about*.  Not every video is about a bottle; a shop has its own stories,
  and `subject` is what lets a draft be built with no product attached at all.

Crossing three axes is what makes variety structural.  One list of 30 looks would still converge,
because the scorer would keep picking the highest-fit entry for a given Tuesday.  Three axes with an
independent recency penalty on each means the same format can return next month wearing a different
motif, and the rotation never has to choose between "varied" and "appropriate".

Two lines run through the whole file.

The first is not negotiable and never becomes a flag: no people, no faces, no hands, and no
consumption of any kind.

The second is the **character** line, and it is a deliberate judgement rather than a ban.  The
advertising codes do not prohibit characters outright — the ASA has cleared sardonic, adult-styled
ones (Cobra Beer's political-cartoon register) while banning cute and slapstick ones (Camden Town
Brewery's "soft facial features and rounded cheeks"; Diageo's colourful, slapstick parrot).  So
`character_bottle` is available, and what keeps it on the cleared side of that line is register:
sculptural, sardonic, adult, real materials.  `video_treatment.CHARACTER_RULES` is where that is
enforced, and it is load-bearing rather than decorative — the same idea rendered cute is the version
that gets an account actioned.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Literal

from app.modules.generation.creative_direction import ThemeSignals

# --- The three axes ---------------------------------------------------------------------------

FormatFamily = Literal[
    "deadpan_humor",
    "character_led",
    "satisfying",
    "store_marketing",
    "educational",
    "occasion",
    "listicle",
]

Subject = Literal["product", "store", "category", "occasion"]

Motif = Literal[
    "macro_material",
    "liquid_physics",
    "ice_frost",
    "smoke_vapor",
    "light_play",
    "object_choreography",
    "shelf_environment",
    "local_place",
    "seasonal_natural",
    "graphic_typographic",
    "hands_free_still_life",
    "realistic_animal",
    "character_bottle",
]

#: One line per motif, handed to the director so it picks from a described menu rather than guessing
#: what a bare enum means — the same reason `ARCHETYPE_GUIDE` exists on the stills side.
MOTIF_GUIDE: dict[str, str] = {
    "macro_material": "extreme close texture — glass, label paper, cork grain, foil, condensation",
    "liquid_physics": "pour, swirl, settle, and surface tension caught at close range",
    "ice_frost": "ice cracking, frost creeping, cold vapour rolling off a chilled surface",
    "smoke_vapor": "slow smoke, steam, or haze moving through a beam of light",
    "light_play": "a hard light source sweeping across the pack, shadows travelling with it",
    "object_choreography": "objects entering, arranging, or falling into place with no hand visible",
    "shelf_environment": "the shop itself — racks, aisles, price rails, the till, the back room",
    "local_place": "recognisable local landscape or landmark, abstracted into backdrop",
    "seasonal_natural": "leaves, frost, blossom, or low sun standing in for the time of year",
    "graphic_typographic": "type, rules, and colour fields doing the work; the pack as a graphic element",
    "hands_free_still_life": "a composed tabletop that reveals itself through camera and light alone",
    "realistic_animal": (
        "a photoreal, unsmiling, non-anthropomorphic animal sharing the frame — never wearing "
        "anything, never gesturing, never reacting"
    ),
    "character_bottle": (
        "the bottle itself as a sculptural adult character — sardonic and deadpan, rendered in real "
        "glass and metal, never cute, never cartoon, never childlike"
    ),
}

#: The motifs that put a character on screen. Highest reach, highest scrutiny, and the two the
#: advertising codes look hardest at — so each sits behind its own flag and each carries its own
#: register rules in `video_treatment`.
CHARACTER_MOTIFS = frozenset({"character_bottle", "realistic_animal"})

#: Motifs that need a product cutout in frame to mean anything.  A `store` subject paired with
#: `macro_material` has nothing to shoot; the selector uses this to avoid the combination.
_PRODUCT_DEPENDENT_MOTIFS = frozenset(
    {"macro_material", "liquid_physics", "ice_frost", "hands_free_still_life"}
)

#: Flagged per deployment. Neither is banned by the advertising codes, but both are the register the
#: codes look hardest at, so each is switchable without a code change and each has its own flag.
_OPT_IN_MOTIFS = frozenset({"realistic_animal", "character_bottle"})

# Content categories are story contracts, not product catalog categories. Unlisted formats retain
# their historical behavior under `generic_product`; the five new categories see only formats whose
# structure can actually deliver their promise.
_CONTENT_CATEGORY_FORMATS: dict[str, frozenset[str]] = {
    "mixology_tutorial": frozenset(
        {"macro_pour", "how_we_choose", "read_the_label", "common_mistake", "this_or_that"}
    ),
    "asmr_sensory": frozenset(
        {"macro_pour", "ice_drop", "condensation", "seal_pull", "shelf_rhythm", "light_sweep", "frost_creep"}
    ),
    "food_occasion_pairing": frozenset(
        {"pairing_logic", "holiday_led", "game_day", "seasonal_shift", "gifting", "this_or_that"}
    ),
    "tasting_educational": frozenset(
        {"tier_list", "myth_buster", "region_explainer", "read_the_label", "category_101", "common_mistake"}
    ),
    "bartender_spotlight": frozenset({"staff_pick", "how_we_choose", "overheard"}),
}


@dataclass(frozen=True, slots=True)
class VideoFormat:
    """One production-ready video idea, tagged with what it suits."""

    key: str
    family: FormatFamily
    title: str
    #: What the video *does*, in the director's language. Becomes the brief, not the script.
    premise: str
    #: The shape of the edit — how many beats and what each is for.
    structure: str
    subject: Subject
    #: How the hook should read. Formats differ far more in hook than in picture.
    hook_style: str
    beats: int = 3
    #: Occasion tags this format was written for. Empty means it suits any day.
    occasions: frozenset[str] = field(default_factory=frozenset)
    #: Product categories this format was written for. Empty means it suits any bottle.
    categories: frozenset[str] = field(default_factory=frozenset)
    #: Motifs that carry this format well. The selector prefers these but is not bound by them.
    motifs: frozenset[str] = field(default_factory=frozenset)
    #: Formats that make no sense without a character on screen. "The Standoff" dressed in
    #: `macro_material` is not a weaker version of the idea, it is a different and incoherent one, so
    #: these drop out of selection entirely when the character motif is off.
    requires_character: bool = False


def _f(*values: str) -> frozenset[str]:
    return frozenset(values)


_FORMATS: tuple[VideoFormat, ...] = (
    # --- Deadpan humour ----------------------------------------------------------------------
    # The joke is always in the type and the cut, never in the picture. Nothing in frame acts,
    # emotes, or is anthropomorphised, because that is the banned register.
    VideoFormat(
        key="pov",
        family="deadpan_humor",
        title="POV",
        premise=(
            "A recognisable social situation set up in one line, then answered by the bottle. The "
            "humour is recognition, not slapstick."
        ),
        structure="Beat 1 sets the situation in type. Beat 2 hard-cuts to the answer. Beat 3 end card.",
        subject="product",
        hook_style='Second-person setup, present tense, no punchline yet — "POV: you said you\'d bring something".',
        motifs=_f("light_play", "hands_free_still_life", "graphic_typographic"),
    ),
    VideoFormat(
        key="expectation_reality",
        family="deadpan_humor",
        title="What You Asked For / What You Got",
        premise=(
            "Two framings of the same request, played straight. The gap between them is the joke and "
            "the second frame is the flattering one."
        ),
        structure="Beat 1 the expectation. Beat 2 hard cut to the reality. Beat 3 end card.",
        subject="product",
        hook_style="A flat label on frame one that the cut contradicts.",
        motifs=_f("graphic_typographic", "object_choreography", "light_play"),
    ),
    VideoFormat(
        key="tier_list",
        family="deadpan_humor",
        title="Ranked, Reluctantly",
        premise=(
            "A short ranking with an opinion in it. Opinions travel; safe rankings do not. The take "
            "must be defensible by someone who works in the shop."
        ),
        structure="Beat 1 the category and the stakes. Beat 2 the ranking. Beat 3 end card.",
        subject="category",
        hook_style="Name the category and admit the ranking will annoy someone.",
        beats=3,
        motifs=_f("graphic_typographic", "shelf_environment", "object_choreography"),
    ),
    VideoFormat(
        key="the_regular",
        family="deadpan_humor",
        title="The Regular",
        premise=(
            "An affectionate observation about a kind of customer — never a specific person, never "
            "mocking, never about how much anyone drinks."
        ),
        structure="Beat 1 the observation. Beat 2 what we hand them. Beat 3 end card.",
        subject="store",
        hook_style="Describe the type in one dry line.",
        motifs=_f("shelf_environment", "light_play", "graphic_typographic"),
    ),
    VideoFormat(
        key="overheard",
        family="deadpan_humor",
        title="Overheard At The Counter",
        premise=(
            "A short exchange from the shop floor, rendered as type. Local texture is the whole point "
            "— this is a format a chain cannot run."
        ),
        structure="Beat 1 the question. Beat 2 the answer. Beat 3 end card.",
        subject="store",
        hook_style="Open mid-conversation with no framing.",
        motifs=_f("graphic_typographic", "shelf_environment"),
    ),
    VideoFormat(
        key="understatement",
        family="deadpan_humor",
        title="No Notes",
        premise=(
            "A genuinely impressive fact delivered completely flat. The restraint is the joke, and it "
            "keeps a superlative from reading as a claim."
        ),
        structure="Beat 1 the fact. Beat 2 the flat reaction in type. Beat 3 end card.",
        subject="product",
        hook_style="State the fact plainly with no adjectives at all.",
        motifs=_f("macro_material", "light_play", "graphic_typographic"),
    ),
    VideoFormat(
        key="we_know",
        family="deadpan_humor",
        title="Yes, We Know",
        premise=(
            "The shop answering the question it gets asked forty times a week, with good humour and "
            "an actual answer at the end."
        ),
        structure="Beat 1 the question we always get. Beat 2 the real answer. Beat 3 end card.",
        subject="store",
        hook_style="Quote the question verbatim.",
        motifs=_f("shelf_environment", "graphic_typographic"),
    ),
    # --- Character-led ---------------------------------------------------------------------------
    # The bottle as a character. Highest reach available to this account and the register the
    # advertising codes scrutinise hardest, so every one of these is written for the *cleared* side
    # of that line: sardonic and adult, in the Cobra Beer direction, never cute or slapstick in the
    # Camden Town Brewery / Parrot Bay direction. `CHARACTER_RULES` enforces it at the prompt.
    VideoFormat(
        key="bottle_standoff",
        family="character_led",
        title="The Standoff",
        premise=(
            "Two bottles squared up as rivals, played completely straight — a heavyweight weigh-in, "
            "not a cartoon fight. Nobody wins; the viewer is asked to."
        ),
        structure="Beat 1 the two squared up. Beat 2 the question put to the viewer. Beat 3 end card.",
        subject="category",
        hook_style="Frame it as a matchup in four words or fewer.",
        motifs=_f("character_bottle", "light_play", "graphic_typographic"),
        requires_character=True,
    ),
    VideoFormat(
        key="bottle_attitude",
        family="character_led",
        title="Attitude Problem",
        premise=(
            "One bottle with a distinctly unimpressed presence, reacting to a very ordinary request. "
            "The comedy is the flatness of the reaction, never a pratfall."
        ),
        structure="Beat 1 the request in type. Beat 2 the unimpressed reaction. Beat 3 end card.",
        subject="product",
        hook_style="State the request plainly; let the character answer it.",
        motifs=_f("character_bottle", "smoke_vapor", "light_play"),
        requires_character=True,
    ),
    VideoFormat(
        key="bottle_verdict",
        family="character_led",
        title="The Verdict",
        premise=(
            "The bottle as a severe, sculptural judge of a pairing or an occasion. Authority played "
            "for dry comedy — closer to a courtroom than a cartoon."
        ),
        structure="Beat 1 the case. Beat 2 the verdict. Beat 3 end card.",
        subject="category",
        hook_style="Put the question as though it were being submitted for judgement.",
        motifs=_f("character_bottle", "graphic_typographic", "light_play"),
        requires_character=True,
    ),
    # --- Satisfying / ASMR-adjacent ------------------------------------------------------------
    # No joke required. These carry on texture and event alone, which is exactly the "calm punctuated
    # by something happening" shape that the reference videos have and the current renderer does not.
    VideoFormat(
        key="macro_pour",
        family="satisfying",
        title="The Pour",
        premise=(
            "Liquid meeting glass at close range. No one drinks it and no one holds it — the glass is "
            "already waiting and the pour simply happens."
        ),
        structure="Beat 1 the empty glass and the tilt. Beat 2 the pour and settle. Beat 3 end card.",
        subject="product",
        hook_style="No setup. The image is the hook; type arrives late.",
        motifs=_f("liquid_physics", "macro_material", "light_play"),
    ),
    VideoFormat(
        key="ice_drop",
        family="satisfying",
        title="Ice",
        premise="A cube meets liquid and the surface answers. One event, held long enough to land.",
        structure="Beat 1 the still surface. Beat 2 the drop and the ripple. Beat 3 end card.",
        subject="product",
        hook_style="A single word or none at all.",
        motifs=_f("ice_frost", "liquid_physics", "macro_material"),
        occasions=_f("summer", "cocktail"),
    ),
    VideoFormat(
        key="condensation",
        family="satisfying",
        title="Straight From Cold",
        premise="Condensation blooming across glass as a chilled bottle meets a warm room.",
        structure="Beat 1 the dry pack. Beat 2 the bloom. Beat 3 end card.",
        subject="product",
        hook_style="State the temperature, nothing else.",
        motifs=_f("ice_frost", "macro_material"),
        occasions=_f(
            "summer",
        ),
    ),
    VideoFormat(
        key="seal_pull",
        family="satisfying",
        title="The Seal",
        premise="Wax, foil, or capsule giving way. Closure and release in one gesture, no hands shown.",
        structure="Beat 1 the intact seal. Beat 2 the break. Beat 3 end card.",
        subject="product",
        hook_style="Name the closure and let the sound carry it.",
        motifs=_f("macro_material", "object_choreography", "light_play"),
    ),
    VideoFormat(
        key="shelf_rhythm",
        family="satisfying",
        title="Facing The Shelf",
        premise=(
            "Bottles coming true to the rail, one after another. The shop's own order, rendered as "
            "rhythm."
        ),
        structure="Beat 1 the gap. Beat 2 the shelf coming right. Beat 3 end card.",
        subject="store",
        hook_style="Understated line about restock day.",
        motifs=_f("shelf_environment", "object_choreography"),
    ),
    VideoFormat(
        key="light_sweep",
        family="satisfying",
        title="Reveal",
        premise="A hard light travelling across the pack, uncovering the label as it goes.",
        structure="Beat 1 near darkness. Beat 2 the sweep and the reveal. Beat 3 end card.",
        subject="product",
        hook_style="Withhold the name until the light finds it.",
        motifs=_f("light_play", "smoke_vapor", "macro_material"),
    ),
    VideoFormat(
        key="frost_creep",
        family="satisfying",
        title="Frost",
        premise="Frost advancing across glass in real time. Slow, total, and entirely an event.",
        structure="Beat 1 clear glass. Beat 2 the frost taking it. Beat 3 end card.",
        subject="product",
        hook_style="One cold word.",
        motifs=_f("ice_frost", "macro_material", "light_play"),
        occasions=_f(
            "winter",
        ),
    ),
    # --- Store marketing -----------------------------------------------------------------------
    # The shop is the product here. These are the formats a single-location retailer can run that a
    # brand account structurally cannot.
    VideoFormat(
        key="staff_pick",
        family="store_marketing",
        title="Staff Pick",
        premise=(
            "One person on the team, one bottle, one concrete reason. Attribution is what makes it "
            "credible — an unattributed recommendation is just copy."
        ),
        structure="Beat 1 whose pick and why. Beat 2 the bottle. Beat 3 end card.",
        subject="store",
        hook_style="Lead with the person and the reason, not the bottle.",
        motifs=_f("shelf_environment", "light_play", "hands_free_still_life"),
    ),
    VideoFormat(
        key="new_this_week",
        family="store_marketing",
        title="New This Week",
        premise="What actually landed on the shelf this week, cut fast enough to reward a second watch.",
        structure="Beat 1 the count. Beat 2 the arrivals in quick succession. Beat 3 end card.",
        subject="store",
        hook_style="Lead with the number and the week.",
        beats=3,
        motifs=_f("shelf_environment", "object_choreography", "graphic_typographic"),
        occasions=_f(
            "gifting",
        ),
    ),
    VideoFormat(
        key="shelf_tour",
        family="store_marketing",
        title="Down The Aisle",
        premise="A walk past one section, showing the range rather than a single bottle.",
        structure="Beat 1 where we are. Beat 2 the travel. Beat 3 end card.",
        subject="category",
        hook_style="Name the section and what it is good for.",
        motifs=_f("shelf_environment", "light_play"),
    ),
    VideoFormat(
        key="how_we_choose",
        family="store_marketing",
        title="How It Gets On The Shelf",
        premise=(
            "The buying standard, stated plainly. Positions the shop as having taste rather than "
            "inventory."
        ),
        structure="Beat 1 the standard. Beat 2 something that met it. Beat 3 end card.",
        subject="store",
        hook_style="State the rule the shop actually buys by.",
        motifs=_f("shelf_environment", "hands_free_still_life", "light_play"),
    ),
    VideoFormat(
        key="local_landmark",
        family="store_marketing",
        title="Around Here",
        premise=(
            "The shop located in its own town. Local relevance outperforms production value for a "
            "single-location business, and no chain can copy it."
        ),
        structure="Beat 1 the place. Beat 2 what we would open there. Beat 3 end card.",
        subject="store",
        hook_style="Name the town or the landmark in the first line.",
        motifs=_f("local_place", "seasonal_natural", "light_play"),
    ),
    VideoFormat(
        key="seasonal_card",
        family="store_marketing",
        title="This Week At The Shop",
        premise="Hours, season, or a change worth knowing — service information given some craft.",
        structure="Beat 1 the news. Beat 2 the detail. Beat 3 end card.",
        subject="store",
        hook_style="Lead with the practical fact.",
        motifs=_f("graphic_typographic", "seasonal_natural", "shelf_environment"),
    ),
    VideoFormat(
        key="we_got_it_in",
        family="store_marketing",
        title="You Asked, It's In",
        premise="Something customers kept requesting, now on the shelf. Rewards the people who asked.",
        structure="Beat 1 the request. Beat 2 the arrival. Beat 3 end card.",
        subject="product",
        hook_style="Reference the asking, not the bottle.",
        motifs=_f("shelf_environment", "object_choreography", "light_play"),
    ),
    # --- Educational ---------------------------------------------------------------------------
    # These earn their place on reach specifically: explainers drive saves and shares, which matter
    # more than likes for a local page.
    VideoFormat(
        key="myth_buster",
        family="educational",
        title="That's Not True",
        premise=(
            "A widely repeated belief, corrected. Pairs directly with the shop's existing myth-themed "
            "weekday."
        ),
        structure="Beat 1 the myth. Beat 2 the correction. Beat 3 end card.",
        subject="category",
        hook_style="State the myth flatly as if agreeing, then turn.",
        motifs=_f("graphic_typographic", "macro_material", "light_play"),
    ),
    VideoFormat(
        key="region_explainer",
        family="educational",
        title="Why It Tastes Like That",
        premise="Place explaining flavour — the one piece of context that changes how a bottle reads.",
        structure="Beat 1 the place. Beat 2 what it does to the liquid. Beat 3 end card.",
        subject="product",
        hook_style="Open on the place, not the bottle.",
        motifs=_f("local_place", "seasonal_natural", "macro_material"),
    ),
    VideoFormat(
        key="read_the_label",
        family="educational",
        title="What The Label Is Telling You",
        premise="Decoding the small print. Genuinely useful, and it makes the pack worth looking at.",
        structure="Beat 1 the label whole. Beat 2 the detail that matters. Beat 3 end card.",
        subject="product",
        hook_style="Point at the thing nobody reads.",
        motifs=_f("macro_material", "graphic_typographic", "light_play"),
    ),
    VideoFormat(
        key="pairing_logic",
        family="educational",
        title="Why This Goes With That",
        premise="The reasoning behind a pairing, not just the pairing. Reasoning is what gets saved.",
        structure="Beat 1 the dish. Beat 2 the reasoning and the bottle. Beat 3 end card.",
        subject="product",
        hook_style="Lead with the food.",
        motifs=_f("hands_free_still_life", "macro_material", "seasonal_natural"),
        occasions=_f("gathering", "cookout", "autumn"),
    ),
    VideoFormat(
        key="category_101",
        family="educational",
        title="The Short Version",
        premise="A whole category explained in one useful distinction, for someone starting out.",
        structure="Beat 1 the confusion. Beat 2 the distinction. Beat 3 end card.",
        subject="category",
        hook_style="Name the confusion out loud.",
        motifs=_f("graphic_typographic", "shelf_environment", "object_choreography"),
    ),
    VideoFormat(
        key="common_mistake",
        family="educational",
        title="Stop Doing This",
        premise="A habit worth correcting — serving temperature, glassware, storage. Practical and shareable.",
        structure="Beat 1 the mistake. Beat 2 the fix. Beat 3 end card.",
        subject="category",
        hook_style="Name the mistake in the first three words.",
        motifs=_f("graphic_typographic", "ice_frost", "hands_free_still_life"),
    ),
    # --- Occasion ------------------------------------------------------------------------------
    VideoFormat(
        key="holiday_led",
        family="occasion",
        title="For The Day Itself",
        premise="The occasion first and the bottle second, connected by material and colour rather than props.",
        structure="Beat 1 the occasion. Beat 2 what suits it. Beat 3 end card.",
        subject="occasion",
        hook_style="Name the occasion and the practical need it creates.",
        motifs=_f("seasonal_natural", "light_play", "object_choreography"),
        occasions=_f("gifting", "celebration", "winter", "gathering", "romance", "heritage"),
    ),
    VideoFormat(
        key="game_day",
        family="occasion",
        title="Before Kickoff",
        premise=(
            "A local fixture as the reason to stop in. Never about drinking through the game — about "
            "being stocked before it."
        ),
        structure="Beat 1 the fixture. Beat 2 what to have in. Beat 3 end card.",
        subject="occasion",
        hook_style="Name the fixture and the day.",
        motifs=_f("graphic_typographic", "shelf_environment", "local_place"),
        occasions=_f(
            "gameday",
        ),
    ),
    VideoFormat(
        key="seasonal_shift",
        family="occasion",
        title="The Turn",
        premise="The week the weather changes and the shelf changes with it.",
        structure="Beat 1 the season leaving. Beat 2 what replaces it. Beat 3 end card.",
        subject="category",
        hook_style="Name the change in the weather, not the calendar.",
        motifs=_f("seasonal_natural", "ice_frost", "light_play"),
        occasions=_f("autumn", "winter", "summer"),
    ),
    VideoFormat(
        key="gifting",
        family="occasion",
        title="For Someone Else",
        premise="Choosing for another person — a different problem from choosing for yourself.",
        structure="Beat 1 who it is for. Beat 2 what solves it. Beat 3 end card.",
        subject="occasion",
        hook_style="Describe the recipient, not the bottle.",
        motifs=_f("object_choreography", "light_play", "hands_free_still_life"),
        occasions=_f("gifting", "winter", "celebration"),
    ),
    # --- Listicle ------------------------------------------------------------------------------
    VideoFormat(
        key="three_for",
        family="listicle",
        title="Three For That",
        premise=(
            "Three answers to one situation, at three points on the shelf. Never framed by price — "
            "framed by what the evening actually is."
        ),
        structure="Beat 1 the situation. Beat 2 the three. Beat 3 end card.",
        subject="category",
        hook_style="State the situation, promise exactly three answers.",
        motifs=_f("object_choreography", "shelf_environment", "graphic_typographic"),
    ),
    VideoFormat(
        key="countdown",
        family="listicle",
        title="Counting Down",
        premise="A ranked short list that withholds the top entry until the last beat.",
        structure="Beat 1 the frame and the count. Beat 2 the descent. Beat 3 the top and end card.",
        subject="category",
        hook_style="Name the list and the number, withhold the winner.",
        motifs=_f("graphic_typographic", "object_choreography", "shelf_environment"),
    ),
    VideoFormat(
        key="this_or_that",
        family="listicle",
        title="This Or That",
        premise="Two defensible options and a real reason to prefer each. Comments do the rest.",
        structure="Beat 1 the first. Beat 2 the second. Beat 3 the question and end card.",
        subject="category",
        hook_style="Pose the choice in the first line.",
        motifs=_f("graphic_typographic", "object_choreography", "light_play"),
    ),
)

#: The families a healthy rotation must actually cover. Occasion and listicle are welcome but
#: optional; a month with no humour, no texture, no shop, and no teaching in it has gone wrong.
#: Used by the mix-policy test rather than by scoring.
CORE_FAMILIES: frozenset[str] = frozenset(
    {"deadpan_humor", "satisfying", "store_marketing", "educational"}
)


# --- Selection --------------------------------------------------------------------------------

#: Mirrors the weighting on the stills side so the two paths stay legible together.
_OCCASION_WEIGHT = 5
_CATEGORY_WEIGHT = 4
_GENERAL_CATEGORY_WEIGHT = 1
_CATEGORY_MISMATCH_PENALTY = 3
#: Large enough to push a repeat to the back of the queue without making it unreachable.
_FORMAT_RECENCY_PENALTY = 9
#: Softer than format: a motif is a costume, and reusing one sooner is far less noticeable than
#: reusing a narrative shape.
_MOTIF_RECENCY_PENALTY = 4
#: Applied to a family already represented in the recent window, so the rotation spreads across
#: humour, satisfying, store, and educational instead of camping in whichever scores best.
_FAMILY_SATURATION_PENALTY = 6
#: Family rotation alone is not enough to guarantee the shop gets talked about: `shelf_tour` is a
#: store-marketing *format* whose subject is a category, so a rotation can cover every family and
#: still never once be about the shop. Penalising the subject directly is what fixes that, and the
#: shop being a recurring subject is the whole commercial point of the account.
_SUBJECT_SATURATION_PENALTY = 5
#: A format whose motif preference can be honoured beats one that would have to borrow.
_MOTIF_FIT_WEIGHT = 2

#: How far back the mix policy looks. Eight is roughly two months at the current one-video-a-week
#: cadence, and long enough that a viewer scrolling a profile sees range.
MIX_WINDOW = 8
#: A motif may return sooner than a format — see `_MOTIF_RECENCY_PENALTY`.
MOTIF_WINDOW = 4
#: There are only four subjects, so this has to be short or the penalty applies to everything at once
#: and stops discriminating.
SUBJECT_WINDOW = 3


@dataclass(frozen=True, slots=True)
class ConceptSelection:
    """The chosen concept, plus why — the rationale is what a reviewer reads."""

    video_format: VideoFormat
    motif: Motif
    subject: Subject
    rationale: str
    content_category: str = "generic_product"

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": self.video_format.key,
            "format_family": self.video_format.family,
            "format_title": self.video_format.title,
            "motif": self.motif,
            "subject": self.subject,
            "beats": self.video_format.beats,
            "content_category": self.content_category,
            "rationale": self.rationale,
        }


def _recent_values(recent: list[dict[str, Any]], key: str, limit: int) -> set[str]:
    """Pull one field out of the recent-draft window, ignoring malformed entries."""
    values: set[str] = set()
    for item in recent[:limit]:
        if not isinstance(item, dict):
            continue
        value = item.get(key)
        if isinstance(value, str) and value:
            values.add(value)
    return values


def _score_format(
    video_format: VideoFormat,
    *,
    category: str,
    signals: ThemeSignals,
    recent_formats: set[str],
    recent_families: set[str],
    recent_subjects: set[str],
    allowed_motifs: frozenset[str],
) -> int:
    score = len(video_format.occasions & signals.occasions) * _OCCASION_WEIGHT

    if category in video_format.categories:
        score += _CATEGORY_WEIGHT
    elif not video_format.categories:
        score += _GENERAL_CATEGORY_WEIGHT
    else:
        score -= _CATEGORY_MISMATCH_PENALTY

    # A format whose preferred motifs are all unavailable still works, but it works less well, so it
    # loses to one that can be dressed the way it was written.
    if video_format.motifs & allowed_motifs:
        score += _MOTIF_FIT_WEIGHT

    if video_format.key in recent_formats:
        score -= _FORMAT_RECENCY_PENALTY
    # Every family is penalised, not just the core four. An exemption here let occasion formats take
    # a third of the rotation on ordinary weeks purely by winning hash tie-breaks. A *genuine*
    # occasion still wins on merit, because `_OCCASION_WEIGHT` pays more per matching tag than this
    # costs — which is the correct order of precedence.
    if video_format.family in recent_families:
        score -= _FAMILY_SATURATION_PENALTY
    if video_format.subject in recent_subjects:
        score -= _SUBJECT_SATURATION_PENALTY
    return score


def _score_motif(
    motif: str,
    *,
    video_format: VideoFormat,
    recent_motifs: set[str],
    has_product: bool,
) -> int:
    score = _MOTIF_FIT_WEIGHT * 2 if motif in video_format.motifs else 0
    if motif in recent_motifs:
        score -= _MOTIF_RECENCY_PENALTY
    if not has_product and motif in _PRODUCT_DEPENDENT_MOTIFS:
        # Nothing to shoot. Not a hard exclusion so the ranking can never starve, but heavy enough
        # that it only wins when literally everything else has been used.
        score -= _FORMAT_RECENCY_PENALTY
    return score


def available_motifs(*, allow_animals: bool, allow_characters: bool = False) -> frozenset[str]:
    """The motif pool for a deployment. Both character motifs are flagged — see `_OPT_IN_MOTIFS`."""
    pool = set(MOTIF_GUIDE) - _OPT_IN_MOTIFS
    if allow_animals:
        pool.add("realistic_animal")
    if allow_characters:
        pool.add("character_bottle")
    return frozenset(pool)


def _tie_break(candidates: list[Any], seed_parts: list[str]) -> Any:
    """Deterministic choice among equals, so the same day reproduces the same video."""
    seed = "|".join(seed_parts)
    index = int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) % len(candidates)
    return candidates[index]


def select_concept(
    *,
    category: str,
    product_name: str | None,
    signals: ThemeSignals,
    target_date: str,
    recent_videos: list[dict[str, Any]],
    content_category: str = "generic_product",
    allow_animals: bool = False,
    allow_characters: bool = False,
    has_product: bool = True,
) -> ConceptSelection:
    """Choose format, motif, and subject for one video.

    Each axis is scored and penalised independently, which is what keeps the rotation from
    collapsing: a format that returns after its penalty expires arrives wearing a motif it has not
    worn before, so the repeat is not legible as one. Ties break on a hash of the day, so a given
    date always reproduces — the same property `select_family` relies on for stills.
    """
    recent_formats = _recent_values(recent_videos, "format", MIX_WINDOW)
    recent_families = _recent_values(recent_videos, "format_family", MIX_WINDOW)
    recent_subjects = _recent_values(recent_videos, "subject", SUBJECT_WINDOW)
    recent_motifs = _recent_values(recent_videos, "motif", MOTIF_WINDOW)
    allowed_motifs = available_motifs(
        allow_animals=allow_animals, allow_characters=allow_characters
    )

    scored_formats = [
        (
            _score_format(
                candidate,
                category=category,
                signals=signals,
                recent_formats=recent_formats,
                recent_families=recent_families,
                recent_subjects=recent_subjects,
                allowed_motifs=allowed_motifs,
            ),
            candidate,
        )
        for candidate in _FORMATS
        # A store with no cleared cutout can still post; it just cannot post a macro of a bottle.
        if (has_product or candidate.subject != "product")
        # Character formats drop out entirely rather than being dressed in a motif that contradicts
        # them — see `VideoFormat.requires_character`.
        and (allow_characters or not candidate.requires_character)
        and (
            content_category == "generic_product"
            or candidate.key in _CONTENT_CATEGORY_FORMATS.get(content_category, frozenset())
        )
    ]
    best = max(score for score, _ in scored_formats)
    leaders = [candidate for score, candidate in scored_formats if score == best]
    chosen = _tie_break(
        sorted(leaders, key=lambda item: item.key),
        [product_name or "store", signals.label or "", target_date, category],
    )

    motif_candidates = sorted(allowed_motifs)
    scored_motifs = [
        (
            _score_motif(
                motif,
                video_format=chosen,
                recent_motifs=recent_motifs,
                has_product=has_product,
            ),
            motif,
        )
        for motif in motif_candidates
    ]
    best_motif = max(score for score, _ in scored_motifs)
    motif_leaders = [motif for score, motif in scored_motifs if score == best_motif]
    motif = _tie_break(motif_leaders, [chosen.key, target_date, product_name or "store"])

    return ConceptSelection(
        video_format=chosen,
        motif=motif,
        subject=chosen.subject,
        rationale=_rationale(chosen, motif, signals, recent_formats),
        content_category=content_category,
    )


def _rationale(
    video_format: VideoFormat,
    motif: str,
    signals: ThemeSignals,
    recent_formats: set[str],
) -> str:
    if video_format.occasions & signals.occasions:
        basis = f"the occasion ({signals.label or 'calendar'}) matches this format"
    elif recent_formats:
        basis = "the recent rotation had not used this shape"
    else:
        basis = "it fits the category with nothing else competing"
    return f"Chose {video_format.title} carried by {motif.replace('_', ' ')} because {basis}."


def format_by_key(key: str) -> VideoFormat | None:
    """Look up a format, for rehydrating a stored treatment."""
    return next((item for item in _FORMATS if item.key == key), None)


def all_formats() -> tuple[VideoFormat, ...]:
    """The whole library, for the director prompt and for tests."""
    return _FORMATS
