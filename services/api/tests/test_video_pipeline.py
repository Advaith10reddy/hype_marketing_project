"""The multi-shot video pipeline: concept selection, treatment, assembly, and the motion gate.

The defect this pipeline replaces is worth stating, because two tests below encode it directly: a
shipped Reel ran eight seconds across 240 frames with zero scene cuts and a peak inter-frame luma
change of 1.58. Every text rule passed and the asset check passed, because nothing in the system
could tell that a video was a still image with grain.

So the tests here care about three things that are cheap to get wrong and expensive to notice late:

* a beat that cannot name what changes must not validate;
* the rotation must actually rotate, across all three axes;
* a frozen clip must fail the gate.
"""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.modules.compliance.checker import ComplianceConfig, DraftContent, check_draft
from app.modules.compliance.rules import RULE_VIDEO_MOTION
from app.modules.generation.creative_direction import theme_signals
from app.modules.generation.video_concepts import (
    CORE_FAMILIES,
    MOTIF_GUIDE,
    MOTIF_WINDOW,
    all_formats,
    available_motifs,
    select_concept,
)
from app.modules.generation.video_treatment import (
    MAX_TOTAL_SECONDS,
    Beat,
    EndCard,
    VideoTreatment,
    fallback_treatment,
    video_director_prompt,
)
from app.modules.integrations.motion_qa import (
    MIN_PEAK_LUMA_DELTA,
    MotionReport,
    describe_failure,
    measure,
)


def _ffmpeg_available() -> bool:
    """Resolve ffmpeg exactly the way the assembler does — PATH, then the imageio-ffmpeg bundle.

    Checking `shutil.which` alone would skip these on any machine that only has the bundled binary,
    which is the common developer setup and precisely where the rendering path most needs covering.
    """
    from app.modules.integrations.video_assembly import ffmpeg_binary

    try:
        return bool(ffmpeg_binary())
    except Exception:
        return False


# ffmpeg is installed in the API image; a developer machine may not have it. The pure-logic tests
# must still run there, so only the rendering tests are skipped.
requires_ffmpeg = pytest.mark.skipif(not _ffmpeg_available(), reason="ffmpeg is not available")


def end_card() -> EndCard:
    return EndCard(
        store_name="Westford Wines & Spirits",
        store_location="Westford, Massachusetts",
        compliance_line="21+ only. Please drink responsibly.",
        cta="Find It In Store",
        duration_seconds=2.0,
    )


def beat(**overrides: object) -> Beat:
    defaults: dict[str, object] = {
        "shot": "The bottle against a dark stone ledge",
        "event": "light travels across the label, bringing the name out of shadow",
        "camera": "push_in",
        "duration_seconds": 3.0,
    }
    return Beat(**{**defaults, **overrides})  # type: ignore[arg-type]


# --- The event field ---------------------------------------------------------


@pytest.mark.parametrize(
    "dead_event",
    [
        "the bottle remains static in the frame",
        "nothing happens, the product simply sits there",
        "the composition stays still throughout",
        "a static shot of the pack",
    ],
)
def test_beat_rejects_an_event_that_describes_no_change(dead_event: str) -> None:
    """This is the whole defect, written as a validator.

    A model with no idea will describe stillness as though it were an event. Catching it at the
    schema is far cheaper than catching it after four shots have been rendered.
    """
    with pytest.raises(ValidationError):
        beat(event=dead_event)


def test_beat_accepts_a_real_event() -> None:
    assert beat(event="frost creeps across the glass until the label is half hidden").event


# --- Treatment shape ---------------------------------------------------------


def test_treatment_requires_at_least_two_beats() -> None:
    """One beat is a still with a caption, not a video — there is nothing to cut between."""
    with pytest.raises(ValidationError):
        VideoTreatment(
            hook_text="On the shelf this week",
            format_key="pov",
            motif="light_play",
            subject="product",
            premise="A recognisable situation answered by the bottle.",
            beats=[beat()],
            end_card=end_card(),
        )


def test_treatment_rejects_runtime_beyond_the_feed_limit() -> None:
    with pytest.raises(ValidationError):
        VideoTreatment(
            hook_text="On the shelf this week",
            format_key="pov",
            motif="light_play",
            subject="product",
            premise="A recognisable situation answered by the bottle.",
            beats=[beat(duration_seconds=6.0) for _ in range(4)],
            end_card=EndCard(
                store_name="Westford Wines & Spirits",
                store_location="Westford, Massachusetts",
                compliance_line="21+ only. Please drink responsibly.",
                duration_seconds=4.0,
            ),
        )


def test_hook_is_pushed_onto_the_opening_beat() -> None:
    """A hook recorded on the treatment but never rendered is a video with no opening line."""
    treatment = VideoTreatment(
        hook_text="POV: you said you would bring something",
        format_key="pov",
        motif="light_play",
        subject="product",
        premise="A recognisable situation answered by the bottle.",
        beats=[beat(), beat(camera="hold")],
        end_card=end_card(),
    )
    assert treatment.beats[0].on_screen_text == "POV: you said you would bring something"
    assert treatment.total_seconds <= MAX_TOTAL_SECONDS


# --- Concept rotation --------------------------------------------------------


def concept_run(count: int, *, holidays: list[str] | None = None) -> list[dict[str, object]]:
    """Simulate `count` consecutive video drafts, feeding each result back as rotation memory."""
    signals = theme_signals(
        holidays=holidays or [], theme="Whiskey Wednesday", palette=["#3b2412", "#c8892f"]
    )
    recent: list[dict[str, object]] = []
    for index in range(count):
        selection = select_concept(
            category="whiskey",
            product_name="Privateer Navy Yard Rum",
            signals=signals,
            target_date=f"2026-09-{index + 1:02d}",
            recent_videos=recent,  # type: ignore[arg-type]
            has_product=True,
        )
        recent.insert(0, selection.as_dict())
    return recent


def test_eight_consecutive_videos_never_repeat_a_format() -> None:
    """The regression guard for "every post looks the same"."""
    run = concept_run(8)
    formats = [item["format"] for item in run]
    assert len(set(formats)) == len(formats)


def test_rotation_covers_every_core_family() -> None:
    """A month with no humour, no texture, no shop, and no teaching in it has gone wrong."""
    families = {item["format_family"] for item in concept_run(12)}
    assert families >= CORE_FAMILIES


def test_rotation_reaches_the_store_as_a_subject() -> None:
    """The account exists to bring people through a door, so the shop cannot never be the subject."""
    subjects = {item["subject"] for item in concept_run(12)}
    assert "store" in subjects
    assert len(subjects) >= 3


def test_a_motif_is_not_reused_inside_its_window() -> None:
    run = list(reversed(concept_run(12)))  # oldest first
    for index, item in enumerate(run):
        window = run[max(0, index - MOTIF_WINDOW) : index]
        assert item["motif"] not in {previous["motif"] for previous in window}


def test_a_holiday_overrides_rotation_pressure() -> None:
    """Saturation must never outrank a genuine occasion — the calendar leads when it has something."""
    families = [item["format_family"] for item in concept_run(8, holidays=["Christmas"])]
    assert families.count("occasion") >= 3


def test_animals_are_opt_in() -> None:
    assert "realistic_animal" in MOTIF_GUIDE
    assert "realistic_animal" not in available_motifs(allow_animals=False)
    assert "realistic_animal" in available_motifs(allow_animals=True)


def test_store_subject_formats_survive_without_a_product() -> None:
    """A shop with no cleared cutout can still post about itself."""
    signals = theme_signals(holidays=[], theme="Whiskey Wednesday", palette=[])
    selection = select_concept(
        category="whiskey",
        product_name=None,
        signals=signals,
        target_date="2026-09-01",
        recent_videos=[],
        has_product=False,
    )
    assert selection.subject != "product"


def test_every_format_declares_a_described_motif() -> None:
    """A format preferring a motif that does not exist would silently never get its preference."""
    for video_format in all_formats():
        assert video_format.motifs <= set(MOTIF_GUIDE), video_format.key


# --- The director prompt -----------------------------------------------------


def test_director_prompt_carries_the_compliance_and_humour_rules() -> None:
    """The humour rules are the reason funny is safe here; they must reach the model."""
    signals = theme_signals(holidays=[], theme="Whiskey Wednesday", palette=[])
    concept = select_concept(
        category="whiskey",
        product_name="Privateer Navy Yard Rum",
        signals=signals,
        target_date="2026-09-01",
        recent_videos=[],
    )
    fallback = fallback_treatment(
        concept=concept,
        product_name="Privateer Navy Yard Rum",
        store_name="Westford Wines & Spirits",
        store_location="Westford, Massachusetts",
        compliance_line="21+ only. Please drink responsibly.",
        theme_label="Whiskey Wednesday",
    )
    prompt = video_director_prompt(
        request_data={"product_name": "Privateer Navy Yard Rum"},
        concept=concept,
        fallback=fallback,
        compliance_rules="COMPLIANCE-SENTINEL",
        anti_generic_rules="ANTI-GENERIC-SENTINEL",
        injection_guard="INJECTION-SENTINEL",
    )
    assert "COMPLIANCE-SENTINEL" in prompt
    assert "ANTI-GENERIC-SENTINEL" in prompt
    assert "INJECTION-SENTINEL" in prompt
    # The two failure modes the humour rules exist to prevent.
    assert "anthropomorphised" in prompt
    assert "cope" in prompt
    # And the rule that makes a video a video.
    assert "EVERY BEAT MUST CONTAIN AN EVENT" in prompt


def test_fallback_treatment_is_always_renderable() -> None:
    """The fallback runs when the director fails, so it must never itself be invalid."""
    signals = theme_signals(holidays=["Thanksgiving"], theme="Whiskey Wednesday", palette=[])
    for index in range(6):
        concept = select_concept(
            category="whiskey",
            product_name="Privateer Navy Yard Rum",
            signals=signals,
            target_date=f"2026-11-{index + 1:02d}",
            recent_videos=[],
        )
        treatment = fallback_treatment(
            concept=concept,
            product_name="Privateer Navy Yard Rum",
            store_name="Westford Wines & Spirits",
            store_location="Westford, Massachusetts",
            compliance_line="21+ only. Please drink responsibly.",
            theme_label="Thanksgiving",
        )
        assert len(treatment.beats) >= 2
        assert treatment.end_card.compliance_line == "21+ only. Please drink responsibly."


# --- The motion gate ---------------------------------------------------------


def test_frozen_report_is_flagged() -> None:
    """The numbers are the ones measured on the clip that prompted this work."""
    report = MotionReport(
        peak_luma_delta=1.58, mean_luma_delta=0.72, scene_cuts=0, frames=240, measured=True
    )
    assert report.is_frozen
    detail = describe_failure(report)
    assert detail is not None
    assert "does not move" in detail


def test_moving_report_passes() -> None:
    report = MotionReport(
        peak_luma_delta=54.9, mean_luma_delta=2.58, scene_cuts=3, frames=330, measured=True
    )
    assert not report.is_frozen
    assert describe_failure(report, expected_cuts=4) is None


def test_missing_cuts_on_a_multi_shot_treatment_is_reported() -> None:
    """Assembly silently collapsing to one shot is a pipeline bug, not a creative one."""
    report = MotionReport(
        peak_luma_delta=40.0, mean_luma_delta=3.0, scene_cuts=0, frames=300, measured=True
    )
    detail = describe_failure(report, expected_cuts=4)
    assert detail is not None
    assert "no cuts" in detail


def test_an_unmeasurable_clip_is_not_a_content_failure() -> None:
    """A missing ffmpeg is an infrastructure problem and must not read as a compliance verdict."""
    report = MotionReport(0.0, 0.0, 0, 0, measured=False, error="ffmpeg not found")
    assert not report.is_frozen
    assert describe_failure(report) is None


def test_measure_handles_bytes_that_are_not_a_video() -> None:
    assert measure(b"").measured is False
    assert measure(b"not a video").measured is False


# --- The gate, wired ---------------------------------------------------------


def draft(**overrides: object) -> DraftContent:
    defaults: dict[str, object] = {
        "caption": "A rum from just up the road.\n\n21+ only. Please drink responsibly.",
        "attached_asset_count": 1,
        "cleared_asset_count": 1,
    }
    return DraftContent(**{**defaults, **overrides})  # type: ignore[arg-type]


def motion_checks(content: DraftContent) -> list[object]:
    report = check_draft(content, ComplianceConfig.from_settings(None))
    return [check for check in report.checks if check.rule == RULE_VIDEO_MOTION]


def test_a_frozen_video_blocks_the_draft() -> None:
    """The gap that let the original defect reach a reviewer with everything green."""
    frozen = MotionReport(1.58, 0.72, 0, 240, measured=True)
    checks = motion_checks(draft(motion=frozen, expected_shots=4))
    assert len(checks) == 1
    assert checks[0].passed is False  # type: ignore[attr-defined]


def test_a_moving_video_passes_the_gate() -> None:
    moving = MotionReport(54.9, 2.58, 3, 330, measured=True)
    checks = motion_checks(draft(motion=moving, expected_shots=4))
    assert len(checks) == 1
    assert checks[0].passed is True  # type: ignore[attr-defined]


def test_a_still_post_is_not_checked_for_motion() -> None:
    """Stills have no motion to measure, so the rule must not appear on their report at all."""
    assert motion_checks(draft()) == []


async def test_persisted_generation_motion_reaches_the_real_compliance_input(
    session, organization
) -> None:  # type: ignore[no-untyped-def]
    from app.modules.compliance.service import build_content
    from app.modules.generation.enums import EngagementType, PostType
    from app.modules.generation.models import PostDraft

    persisted = PostDraft(
        organization_id=organization.id,
        target_date=date(2026, 9, 6),
        post_type=PostType.VIDEO,
        engagement_type=EngagementType.NONE,
        caption="A rum from just up the road.\n\n21+ only. Please drink responsibly.",
        asset_ids=[],
        needs_manual_asset=True,
        generation_meta={
            "video": {
                "expected_shots": 4,
                "motion": {
                    "peak_luma_delta": 1.58,
                    "mean_luma_delta": 0.72,
                    "scene_cuts": 0,
                    "frames": 240,
                    "measured": True,
                    "threshold": MIN_PEAK_LUMA_DELTA,
                    "error": None,
                },
            }
        },
    )
    session.add(persisted)
    await session.commit()

    content = await build_content(session, persisted)

    assert content.motion is not None
    assert content.motion.peak_luma_delta == 1.58
    assert content.expected_shots == 4
    checks = motion_checks(content)
    assert len(checks) == 1
    assert checks[0].passed is False  # type: ignore[attr-defined]


# --- Assembly (requires ffmpeg) ----------------------------------------------


def keyframe(width: int = 1088, height: int = 1920) -> bytes:
    """A synthetic keyframe with enough structure that a pan actually changes the frame."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), (22, 18, 26))
    draw = ImageDraw.Draw(image)
    for index in range(0, width, 60):
        shade = 40 + (index // 60) * 9 % 180
        draw.rectangle([(index, 0), (index + 30, height)], fill=(shade, shade // 2, 30))
    draw.ellipse([(width * 0.28, height * 0.3), (width * 0.72, height * 0.72)], fill=(210, 170, 90))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def sample_treatment() -> VideoTreatment:
    return VideoTreatment(
        hook_text="POV: you said you would bring something",
        format_key="pov",
        motif="light_play",
        subject="product",
        premise="A recognisable situation answered by the bottle.",
        beats=[
            beat(on_screen_text="POV: you said you would bring something"),
            beat(camera="pan_right", on_screen_text="you brought this", duration_seconds=2.5),
            beat(camera="tilt_up", on_screen_text="correct answer", duration_seconds=2.0),
        ],
        end_card=end_card(),
    )


@requires_ffmpeg
def test_assembly_produces_a_vertical_multi_shot_clip() -> None:
    from app.modules.integrations.video_assembly import (
        OUTPUT_HEIGHT,
        OUTPUT_WIDTH,
        AssemblyRequest,
        assemble,
        beat_count,
    )

    treatment = sample_treatment()
    rendered = assemble(AssemblyRequest(treatment=treatment, keyframes=[keyframe()]))

    assert rendered.content_type == "video/mp4"
    assert rendered.size == f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}"
    assert rendered.data[:12].find(b"ftyp") != -1
    # Every beat's event is recorded on the asset, so a reviewer can read what was intended.
    for item in treatment.beats:
        assert item.event in rendered.prompt
    assert beat_count(treatment) == 4


@requires_ffmpeg
def test_an_assembled_clip_clears_the_motion_gate() -> None:
    """The end-to-end claim: this pipeline produces video that the gate accepts as video."""
    from app.modules.integrations.video_assembly import AssemblyRequest, assemble, beat_count

    treatment = sample_treatment()
    rendered = assemble(AssemblyRequest(treatment=treatment, keyframes=[keyframe()]))
    report = measure(rendered.data)

    assert report.measured
    assert report.peak_luma_delta > MIN_PEAK_LUMA_DELTA
    assert report.scene_cuts >= 1
    assert describe_failure(report, expected_cuts=beat_count(treatment)) is None


@requires_ffmpeg
def test_a_held_beat_still_moves() -> None:
    """`hold` cannot be literally held when the source is a still, or the gate would reject it.

    The director's `hold` means "let the event carry this beat". Assembling from a frozen frame there
    is no event, so the camera has to do the minimum amount of work instead.
    """
    from app.modules.integrations.video_assembly import AssemblyRequest, assemble

    treatment = VideoTreatment(
        hook_text="On the shelf this week",
        format_key="staff_pick",
        motif="shelf_environment",
        subject="store",
        premise="One person, one bottle, one concrete reason.",
        beats=[beat(camera="hold"), beat(camera="hold", on_screen_text="ask us about it")],
        end_card=end_card(),
    )
    rendered = assemble(AssemblyRequest(treatment=treatment, keyframes=[keyframe()]))
    assert measure(rendered.data).peak_luma_delta > MIN_PEAK_LUMA_DELTA


# --- The operator's button ---------------------------------------------------
#
# The path that matters most, and the one that made every change above invisible for a while: the
# dashboard does not film reels at draft time. `create_draft` deliberately leaves a reel without a
# clip because the call is too slow to hold the request open, and the operator presses "Generate
# video" afterwards. Wiring assembly into `create_draft` alone therefore changed nothing an operator
# could see. These tests pin the real entry point.


@requires_ffmpeg
async def test_the_generate_video_button_produces_a_multi_shot_clip(
    session, organization, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    """`generate_video_for_draft` must assemble, not fall through to a single generated clip."""
    from io import BytesIO

    from PIL import Image

    from app.modules.assets.storage import LocalMediaStorage
    from app.modules.generation.enums import PostType
    from app.modules.generation.service import (
        DraftRequest,
        create_draft,
        generate_video_for_draft,
    )
    from app.modules.integrations.renderer import RenderedCreative
    from tests.factories import make_product
    from tests.test_generation import FakeLLMClient

    product = await make_product(session, organization.id, sku="REEL-ASSEMBLY")
    storage = LocalMediaStorage(tmp_path / "media", "http://cdn.test")

    cutout = BytesIO()
    Image.new("RGBA", (80, 220), (120, 30, 20, 255)).save(cutout, format="PNG")
    (tmp_path / "REEL-ASSEMBLY.png").write_bytes(cutout.getvalue())

    draft = await create_draft(
        session,
        organization,
        FakeLLMClient(),
        DraftRequest(target_date=date(2026, 9, 6), product_id=product.id, post_type=PostType.REEL),
        storage=storage,
    )

    class FakeDirectedRenderer:
        """Stands in for the directed still renderer — keyframes and a treatment, no network."""

        name = "fake-directed"

        async def plan_video_treatment(self, *, concept, fallback, **_: object):  # type: ignore[no-untyped-def]
            return fallback

        async def render_frames(self, request, *, count: int):  # type: ignore[no-untyped-def]
            return [
                RenderedCreative(
                    image_bytes=keyframe(),
                    content_type="image/png",
                    width=1088,
                    height=1920,
                    metadata={"direction": {"archetype": "editorial_magazine"}},
                )
                for _ in range(count)
            ]

    class ExplodingVideoRenderer:
        """If assembly is wired correctly this is never called."""

        name = "should-not-be-used"

        async def render(self, request):  # type: ignore[no-untyped-def]
            raise AssertionError(
                "fell through to single-clip generation instead of assembling a treatment"
            )

    updated = await generate_video_for_draft(
        session,
        organization,
        draft,
        ExplodingVideoRenderer(),  # type: ignore[arg-type]
        storage,
        renderer=FakeDirectedRenderer(),  # type: ignore[arg-type]
        bottle_cutout_dir=str(tmp_path),
    )

    video_meta = updated.generation_meta["video"]
    assert video_meta["provider"] == "assembly"
    assert video_meta["status"] == "generated_unverified"
    # The treatment and the concept travel with the draft so a reviewer can read the plan.
    assert video_meta["treatment"]["beats"]
    assert video_meta["concept"]["format"]
    # And the clip it produced actually moves.
    assert video_meta["motion"]["measured"] is True
    assert video_meta["motion"]["peak_luma_delta"] > MIN_PEAK_LUMA_DELTA


async def test_generate_video_still_falls_back_when_assembly_is_impossible(
    session, organization, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    """No cutout means no keyframes. The single generated clip is the floor, never a failed draft."""
    from app.modules.assets.storage import LocalMediaStorage
    from app.modules.generation.enums import PostType
    from app.modules.generation.service import (
        DraftRequest,
        create_draft,
        generate_video_for_draft,
    )
    from app.modules.integrations.video import RenderedVideo
    from tests.factories import make_product
    from tests.test_generation import FakeLLMClient

    product = await make_product(session, organization.id, sku="REEL-NO-CUTOUT")
    storage = LocalMediaStorage(tmp_path / "media", "http://cdn.test")
    draft = await create_draft(
        session,
        organization,
        FakeLLMClient(),
        DraftRequest(target_date=date(2026, 9, 6), product_id=product.id, post_type=PostType.REEL),
        storage=storage,
    )

    class FakeVideoRenderer:
        name = "fake-video"

        async def render(self, request):  # type: ignore[no-untyped-def]
            return RenderedVideo(
                data=b"fake-mp4-bytes",
                content_type="video/mp4",
                model="sora-2",
                prompt="prompt",
                seconds=8,
                size="720x1280",
            )

    updated = await generate_video_for_draft(
        session,
        organization,
        draft,
        FakeVideoRenderer(),  # type: ignore[arg-type]
        storage,
        renderer=None,
        bottle_cutout_dir=str(tmp_path),
    )
    assert updated.generation_meta["video"]["provider"] == "fake-video"
    assert len(updated.asset_ids or []) == 1


# --- The character motif -----------------------------------------------------
#
# The bottle as a character is the highest-reach idea available to this account and the register the
# advertising codes scrutinise hardest. It is enabled by default and switchable by one setting, and
# what keeps it publishable is the *register* rather than a ban — the rulings clear sardonic, adult
# characters and ban cute, slapstick ones. These tests pin both halves of that.


def test_character_motif_is_flagged_not_free() -> None:
    from app.modules.generation.video_concepts import CHARACTER_MOTIFS

    assert "character_bottle" in CHARACTER_MOTIFS
    assert "character_bottle" not in available_motifs(allow_animals=False)
    assert "character_bottle" in available_motifs(allow_animals=False, allow_characters=True)


def test_character_formats_disappear_when_the_motif_is_off() -> None:
    """A standoff dressed in macro texture is not a weaker idea, it is an incoherent one."""
    signals = theme_signals(holidays=[], theme="Sunday Pairing", palette=[])
    recent: list[dict[str, object]] = []
    for index in range(20):
        selection = select_concept(
            category="whiskey",
            product_name="Privateer Navy Yard Rum",
            signals=signals,
            target_date=f"2026-09-{index + 1:02d}",
            recent_videos=recent,  # type: ignore[arg-type]
            allow_characters=False,
        )
        assert selection.video_format.family != "character_led"
        assert selection.motif != "character_bottle"
        recent.insert(0, selection.as_dict())


def test_the_bottle_becomes_a_character_when_enabled() -> None:
    """It has to actually reach the rotation — its own family is what buys it a slot."""
    signals = theme_signals(holidays=[], theme="Sunday Pairing", palette=[])
    recent: list[dict[str, object]] = []
    seen_family = False
    seen_motif = False
    for index in range(10):
        selection = select_concept(
            category="whiskey",
            product_name="Privateer Navy Yard Rum",
            signals=signals,
            target_date=f"2026-09-{index + 1:02d}",
            recent_videos=recent,  # type: ignore[arg-type]
            allow_characters=True,
        )
        seen_family |= selection.video_format.family == "character_led"
        seen_motif |= selection.motif == "character_bottle"
        recent.insert(0, selection.as_dict())
    assert seen_family and seen_motif


def test_character_register_reaches_the_prompt() -> None:
    """The register is the whole compliance argument, so it must be in the brief the model reads."""
    from app.modules.generation.video_treatment import humor_rules

    allowed = humor_rules(allow_characters=True)
    assert "THE BOTTLE MAY BE A CHARACTER" in allowed
    # The specific things the rulings turned on.
    assert "rounded cheeks" in allowed
    assert "Slapstick" in allowed
    assert "Cartoon" in allowed
    # And the subject bans survive the register swap — this is the half that never becomes a flag.
    for banned in ("hungover", "cope", "under 21"):
        assert banned in allowed


def test_default_register_still_bans_characters() -> None:
    from app.modules.generation.video_treatment import humor_rules

    default = humor_rules(allow_characters=False)
    assert "No anthropomorphised bottle" in default
    assert "THE BOTTLE MAY BE A CHARACTER" not in default


def test_character_prompt_is_selected_by_the_flag() -> None:
    signals = theme_signals(holidays=[], theme="Sunday Pairing", palette=[])
    concept = select_concept(
        category="whiskey",
        product_name="Privateer Navy Yard Rum",
        signals=signals,
        target_date="2026-09-01",
        recent_videos=[],
        allow_characters=True,
    )
    fallback = fallback_treatment(
        concept=concept,
        product_name="Privateer Navy Yard Rum",
        store_name="Westford Wines & Spirits",
        store_location="Westford, Massachusetts",
        compliance_line="21+ only. Please drink responsibly.",
        theme_label="Sunday Pairing",
    )
    common = {
        "request_data": {"product_name": "Privateer Navy Yard Rum"},
        "concept": concept,
        "fallback": fallback,
        "compliance_rules": "C",
        "anti_generic_rules": "A",
        "injection_guard": "I",
    }
    assert "THE BOTTLE MAY BE A CHARACTER" in video_director_prompt(**common, allow_characters=True)
    assert "No anthropomorphised bottle" in video_director_prompt(**common, allow_characters=False)


async def test_real_renderer_accepts_and_forwards_the_character_register() -> None:
    """The service passes this flag to the concrete renderer, not only to test doubles."""
    from app.modules.integrations.renderer import OpenAISocialRenderer

    signals = theme_signals(holidays=[], theme="Sunday Pairing", palette=[])
    concept = select_concept(
        category="whiskey",
        product_name="Privateer Navy Yard Rum",
        signals=signals,
        target_date="2026-09-01",
        recent_videos=[],
        allow_characters=True,
    )
    fallback = fallback_treatment(
        concept=concept,
        product_name="Privateer Navy Yard Rum",
        store_name="Westford Wines & Spirits",
        store_location="Westford, Massachusetts",
        compliance_line="21+ only. Please drink responsibly.",
        theme_label="Sunday Pairing",
    )

    class CapturingClient:
        def __init__(self) -> None:
            self.prompt = ""

        async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
            self.prompt = prompt
            return fallback.model_dump(mode="json")

    client = CapturingClient()
    renderer = OpenAISocialRenderer(client)  # type: ignore[arg-type]
    treatment = await renderer.plan_video_treatment(
        concept=concept,
        request_data={"product_name": "Privateer Navy Yard Rum"},
        fallback=fallback,
        allow_characters=True,
        image_bytes=b"reference-image",
    )

    assert treatment == fallback
    assert "THE BOTTLE MAY BE A CHARACTER" in client.prompt
