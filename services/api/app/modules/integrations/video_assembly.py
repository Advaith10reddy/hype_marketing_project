"""Deterministic video assembly from rendered stills.

The stills path is good and the video path is not, which is the asymmetry this module exploits: the
directed renderer already produces art-directed, compliance-checked frames, and `render_set` already
returns several of them per format.  Cutting those into a paced, typed, multi-shot vertical video
costs one ffmpeg invocation and no model spend at all, and it beats an eight-second generated clip in
which nothing happens.

It is also the fallback for the generated path.  When no video model is configured, or a shot fails,
this still produces something publishable rather than a draft that arrives with no media.

One consequence of working from stills is worth stating plainly, because it shapes the whole design:
**a still cannot supply an event.**  `Beat.event` describes something changing, and when the source
is a frozen frame the only things that can actually change are the camera, the type, and the cut.
That is why `hold` is not literally held here — see `_MOVES` — and why text animates in rather than
appearing fully formed.  Every one of those is a real inter-frame delta, which is what the motion gate
measures and what a viewer reads as "this is a video".
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.modules.generation.video_treatment import Beat, EndCard, VideoTreatment
from app.modules.integrations.video import RenderedVideo

logger = logging.getLogger(__name__)

#: Matches `video.PORTRAIT_SIZE`. Reels, Stories, and TikTok are all 9:16.
OUTPUT_WIDTH = 720
OUTPUT_HEIGHT = 1280
FPS = 30

#: Keyframes are upscaled before the move is applied. `zoompan` steps its window in integer pixels,
#: so panning a 720-wide source visibly stutters; giving it a 2x source puts the rounding error below
#: what the final downscale can show.
_SUPERSAMPLE = 2

#: Per-move zoom envelope, as (start_zoom, end_zoom, x_expr, y_expr).
#:
#: `hold` deliberately carries a slight push. A literally held frame over a still is a frozen video —
#: the exact defect this pipeline exists to fix — and it would fail the motion gate. The director's
#: `hold` means "let the event carry it"; when assembling from a still there is no event to carry it,
#: so the camera does the minimum amount of work instead.
#:
#: `{n}` is substituted with the beat's last frame index. zoompan exposes `on` inside x/y expressions
#: but *not* `d` — referencing it there fails the whole filter graph with "Error reinitializing
#: filters", so the frame count has to be baked in rather than read at evaluation time.
_CENTER_X = "iw/2-(iw/zoom/2)"
_CENTER_Y = "ih/2-(ih/zoom/2)"
_MOVES: dict[str, tuple[float, float, str, str]] = {
    "hold": (1.0, 1.03, _CENTER_X, _CENTER_Y),
    "push_in": (1.0, 1.14, _CENTER_X, _CENTER_Y),
    "pull_out": (1.14, 1.0, _CENTER_X, _CENTER_Y),
    "pan_left": (1.12, 1.12, "(iw-iw/zoom)*(1-on/{n})", _CENTER_Y),
    "pan_right": (1.12, 1.12, "(iw-iw/zoom)*(on/{n})", _CENTER_Y),
    "tilt_up": (1.12, 1.12, _CENTER_X, "(ih-ih/zoom)*(1-on/{n})"),
    "tilt_down": (1.12, 1.12, _CENTER_X, "(ih-ih/zoom)*(on/{n})"),
}

#: How long the on-screen line takes to arrive, as a fraction of the beat. Text animating in is a
#: genuine event when the picture underneath cannot provide one.
_TEXT_IN_FRACTION = 0.28


class FFmpegUnavailableError(RuntimeError):
    """Raised when no ffmpeg binary can be found.

    Explicit rather than silent: the container installs ffmpeg on purpose, and an image that lost it
    should fail loudly at render time instead of quietly producing nothing.
    """


@dataclass(slots=True)
class AssemblyRequest:
    """Everything the assembler needs. No database, no network, no model."""

    treatment: VideoTreatment
    #: Ordered keyframes, one per beat where possible. Fewer is fine — they cycle.
    keyframes: list[bytes]
    #: Optional generated beat clips. A missing/None entry falls back to the corresponding keyframe,
    #: which makes one provider failure local to one beat instead of losing the whole edit.
    motion_clips: list[bytes | None] | None = None
    accent: tuple[int, int, int] = (200, 168, 106)
    #: Optional music bed. Without one the output still carries a silent track, because a Reel with
    #: no audio stream at all is handled inconsistently by the platforms.
    audio_path: Path | None = None
    audio_loop: bool = False
    audio_target_lufs: float = -14.0
    audio_true_peak_db: float = -1.0
    archetype: str = "editorial_magazine"
    extra: dict[str, Any] = field(default_factory=dict)


def ffmpeg_binary() -> str:
    """Locate ffmpeg: PATH first, then the imageio-ffmpeg bundle if it happens to be installed.

    The container installs it to PATH. The fallback exists so a developer machine without a system
    ffmpeg can still run the tests.
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # pragma: no cover - depends on the developer's environment
        import imageio_ffmpeg  # type: ignore[import-not-found]

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception as exc:
        raise FFmpegUnavailableError(
            "ffmpeg was not found on PATH. It is installed in the API image; install it locally to "
            "assemble video during development."
        ) from exc


def _run(args: list[str]) -> None:
    # S603 is suppressed below: argv is built entirely from module constants, a validated
    # `CameraMove` enum, and temp-directory paths. No shell, and no caption or product text reaches
    # ffmpeg — every readable string is drawn by Pillow before encoding, which is the reason
    # `drawtext` is not used anywhere in this module.
    result = subprocess.run(args, capture_output=True, text=True)  # noqa: S603
    if result.returncode != 0:
        # ffmpeg puts everything on stderr; the tail is the part that says what actually broke.
        tail = " ".join(result.stderr.strip().splitlines()[-4:])
        raise RuntimeError(f"ffmpeg failed ({result.returncode}): {tail}")


# --- Frame composition ------------------------------------------------------------------------


def _fit_cover(image: Any, width: int, height: int) -> Any:
    """Scale and centre-crop to fill the frame, preserving aspect.

    Keyframes are rendered square by the poster path; letterboxing them into 9:16 would waste two
    thirds of the frame, which is the whole advantage of the format.
    """
    from PIL import Image

    source_ratio = image.width / image.height
    target_ratio = width / height
    if source_ratio > target_ratio:
        new_height = height
        new_width = max(width, round(height * source_ratio))
    else:
        new_width = width
        new_height = max(height, round(width / source_ratio))
    resized = image.resize((new_width, new_height), Image.Resampling.LANCZOS)
    left = (new_width - width) // 2
    top = (new_height - height) // 2
    return resized.crop((left, top, left + width, top + height))


def _text_scrim(canvas: Any, box: tuple[int, int, int, int]) -> None:
    """Darken behind a text block so type stays legible over any keyframe.

    Without this the same white headline is unreadable over a bright still and fine over a dark one,
    which is not a property a template can be allowed to have.
    """
    from PIL import Image

    left, top, right, bottom = box
    height = max(1, bottom - top)
    width = max(1, right - left)

    # Built as a one-pixel-wide alpha ramp and then stretched, rather than filled pixel by pixel. The
    # band is ~1400px across at supersample, so the naive loop is a million-odd Python iterations per
    # beat for a gradient that only varies vertically.
    ramp = []
    for row in range(height):
        # Strongest in the middle of the band, feathering to nothing at both edges so there is no
        # visible rectangle.
        distance = abs((row / height) - 0.5) * 2
        ramp.append(max(0, int(165 * (1 - distance**1.6))))

    alpha = Image.new("L", (1, height))
    alpha.putdata(ramp)
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    scrim.putalpha(alpha.resize((width, height), Image.Resampling.BILINEAR))
    canvas.alpha_composite(scrim, (left, top))


def _compose_beat_frame(
    keyframe: bytes,
    *,
    text: str | None,
    accent: tuple[int, int, int],
    archetype: str,
) -> bytes:
    """One rendered beat frame: keyframe, scrim, type.

    Typography goes through the poster compositor's own fitting helpers rather than ffmpeg's
    `drawtext`, so video type and poster type break lines the same way and inherit the same tested
    behaviour.
    """
    from io import BytesIO

    from PIL import Image, ImageDraw

    # Deliberately importing the poster compositor's private helpers. They are the tested
    # implementation of font resolution and line fitting, and a second copy here would drift.
    from app.modules.integrations.renderer import (
        _fit_display_font,
        _font_line_height,
        _poster_lines,
    )

    width = OUTPUT_WIDTH * _SUPERSAMPLE
    height = OUTPUT_HEIGHT * _SUPERSAMPLE

    source = Image.open(BytesIO(keyframe)).convert("RGBA")
    canvas = _fit_cover(source, width, height)
    if canvas.mode != "RGBA":
        canvas = canvas.convert("RGBA")

    if not text:
        return _to_png(canvas)

    draw = ImageDraw.Draw(canvas)
    copy_width = int(width * 0.84)
    font = _fit_display_font(
        draw,
        text,
        copy_width,
        archetype=archetype,
        starting_size=int(width * 0.115),
        max_lines=3,
        max_height=int(height * 0.22),
    )
    lines = _poster_lines(draw, text, font, copy_width, max_lines=3)
    line_height = _font_line_height(draw, font)
    block_height = line_height * len(lines)

    # Bottom third rather than the middle. Type set across the vertical centre lands squarely on the
    # label — the one part of the frame that must stay readable, and the reason the product is in
    # shot at all. This still clears Instagram's caption furniture at the very bottom.
    top = int(height * 0.68) - block_height // 2
    _text_scrim(canvas, (0, top - line_height, width, top + block_height + line_height))

    y = top
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font)
        x = (width - (int(box[2]) - int(box[0]))) // 2
        draw.text((x + 3, y + 3), line, font=font, fill=(0, 0, 0, 170))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_height

    underline_width = int(width * 0.14)
    underline_y = y + int(line_height * 0.35)
    draw.rectangle(
        [
            ((width - underline_width) // 2, underline_y),
            ((width + underline_width) // 2, underline_y + max(3, width // 260)),
        ],
        fill=(*accent, 255),
    )
    return _to_png(canvas)


def _compose_end_card(end_card: EndCard, *, accent: tuple[int, int, int], archetype: str) -> bytes:
    """The closing frame. This is the one that has to sell the shop."""
    from PIL import Image, ImageDraw

    from app.modules.integrations.renderer import (
        _fit_bold_font,
        _fit_display_font,
        _font_line_height,
        _load_font,
        _wrap_all_text,
    )

    width = OUTPUT_WIDTH * _SUPERSAMPLE
    height = OUTPUT_HEIGHT * _SUPERSAMPLE
    canvas = Image.new("RGBA", (width, height), (14, 13, 16, 255))
    draw = ImageDraw.Draw(canvas)

    copy_width = int(width * 0.82)
    name_font = _fit_display_font(
        draw,
        end_card.store_name,
        copy_width,
        archetype=archetype,
        starting_size=int(width * 0.105),
        max_lines=2,
        max_height=int(height * 0.2),
    )
    location_font = _fit_bold_font(
        draw, end_card.store_location, copy_width, starting_size=int(width * 0.045), minimum_size=18
    )
    cta_font = _fit_bold_font(
        draw, end_card.cta, copy_width, starting_size=int(width * 0.05), minimum_size=18
    )
    small_font = _load_font(max(20, int(width * 0.028)), bold=False)

    # `_fit_display_font` bottoms out at a fixed minimum size, so a long shop name can still be wider
    # than the frame at that floor. Wrapping rather than trusting the fit is what keeps
    # "Westford Wines & Spirits" from being delivered as "Westford Wines & Spi".
    name_lines = _wrap_all_text(draw, end_card.store_name, name_font, copy_width)
    name_height = _font_line_height(draw, name_font)
    location_lines = _wrap_all_text(draw, end_card.store_location, location_font, copy_width)
    location_height = _font_line_height(draw, location_font)
    cta_height = _font_line_height(draw, cta_font)
    disclaimer_lines = _wrap_all_text(draw, end_card.compliance_line, small_font, copy_width)
    disclaimer_height = _font_line_height(draw, small_font) * len(disclaimer_lines)

    rule_gap = int(height * 0.028)
    total = (
        name_height * len(name_lines)
        + rule_gap * 2
        + location_height * len(location_lines)
        + cta_height
        + disclaimer_height
    )
    y = (height - total) // 2

    for lines, font, height_step, fill in (
        (name_lines, name_font, name_height, (245, 243, 238, 255)),
        (location_lines, location_font, location_height, (186, 182, 174, 255)),
    ):
        for line in lines:
            box = draw.textbbox((0, 0), line, font=font)
            draw.text(((width - (int(box[2]) - int(box[0]))) // 2, y), line, font=font, fill=fill)
            y += height_step

    y += rule_gap
    rule_width = int(width * 0.12)
    draw.rectangle(
        [((width - rule_width) // 2, y), ((width + rule_width) // 2, y + max(3, width // 300))],
        fill=(*accent, 255),
    )
    y += rule_gap

    box = draw.textbbox((0, 0), end_card.cta, font=cta_font)
    draw.text(
        ((width - (int(box[2]) - int(box[0]))) // 2, y),
        end_card.cta,
        font=cta_font,
        fill=(*accent, 255),
    )
    y += cta_height + rule_gap

    for line in disclaimer_lines:
        box = draw.textbbox((0, 0), line, font=small_font)
        draw.text(
            ((width - (int(box[2]) - int(box[0]))) // 2, y),
            line,
            font=small_font,
            fill=(150, 147, 141, 255),
        )
        y += _font_line_height(draw, small_font)

    return _to_png(canvas)


def _to_png(canvas: Any) -> bytes:
    from io import BytesIO

    buffer = BytesIO()
    canvas.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def _compose_beat_overlay(
    *, text: str | None, accent: tuple[int, int, int], archetype: str
) -> bytes | None:
    """Render deterministic typography on transparency for post-I2V compositing."""
    if not text:
        return None

    from io import BytesIO

    from PIL import Image, ImageDraw

    from app.modules.integrations.renderer import (
        _fit_display_font,
        _font_line_height,
        _poster_lines,
    )

    width = OUTPUT_WIDTH * _SUPERSAMPLE
    height = OUTPUT_HEIGHT * _SUPERSAMPLE
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    copy_width = int(width * 0.84)
    font = _fit_display_font(
        draw,
        text,
        copy_width,
        archetype=archetype,
        starting_size=int(width * 0.115),
        max_lines=3,
        max_height=int(height * 0.22),
    )
    lines = _poster_lines(draw, text, font, copy_width, max_lines=3)
    line_height = _font_line_height(draw, font)
    block_height = line_height * len(lines)
    top = int(height * 0.68) - block_height // 2
    _text_scrim(canvas, (0, top - line_height, width, top + block_height + line_height))

    y = top
    for line in lines:
        box = draw.textbbox((0, 0), line, font=font)
        x = (width - (int(box[2]) - int(box[0]))) // 2
        draw.text((x + 3, y + 3), line, font=font, fill=(0, 0, 0, 170))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_height

    underline_width = int(width * 0.14)
    underline_y = y + int(line_height * 0.35)
    draw.rectangle(
        [
            ((width - underline_width) // 2, underline_y),
            ((width + underline_width) // 2, underline_y + max(3, width // 260)),
        ],
        fill=(*accent, 255),
    )
    canvas = canvas.resize((OUTPUT_WIDTH, OUTPUT_HEIGHT), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


# --- Clip rendering ---------------------------------------------------------------------------


def _beat_filter(move: str, *, frames: int, animate_text: bool) -> str:
    """The filter chain for one beat: supersample, apply the move, land on output size."""
    start, end, x_template, y_template = _MOVES.get(move, _MOVES["hold"])
    last_frame = max(1, frames - 1)
    # `on` is the output frame index, so this is a plain linear ramp across the beat.
    zoom_expr = f"{start}+({end}-{start})*on/{last_frame}"
    x_expr = x_template.format(n=last_frame)
    y_expr = y_template.format(n=last_frame)
    chain = (
        f"scale={OUTPUT_WIDTH * _SUPERSAMPLE}:{OUTPUT_HEIGHT * _SUPERSAMPLE}:flags=lanczos,"
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}'"
        f":d={frames}:s={OUTPUT_WIDTH}x{OUTPUT_HEIGHT}:fps={FPS}"
    )
    if animate_text:
        # A short rise on the whole frame reads as the type arriving, and it guarantees a non-zero
        # inter-frame delta at the head of every beat even when the move is minimal.
        rise = max(1, int(frames * _TEXT_IN_FRACTION))
        chain += f",fade=t=in:st=0:d={rise / FPS:.3f}:alpha=0"
    chain += ",format=yuv420p"
    return chain


def _render_clip(
    image_path: Path, output: Path, *, move: str, seconds: float, has_text: bool
) -> None:
    frames = max(2, round(seconds * FPS))
    _run(
        [
            ffmpeg_binary(),
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-t",
            f"{seconds:.3f}",
            "-vf",
            _beat_filter(move, frames=frames, animate_text=has_text),
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            str(output),
        ]
    )


def _render_motion_clip(
    source: Path, output: Path, *, overlay: Path | None, seconds: float
) -> None:
    """Normalize a provider clip and apply deterministic text after generation."""
    video_filter = (
        f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={OUTPUT_WIDTH}:{OUTPUT_HEIGHT},fps={FPS},"
        f"tpad=stop_mode=clone:stop_duration={seconds:.3f},"
        f"trim=duration={seconds:.3f},setpts=PTS-STARTPTS"
    )
    args = [ffmpeg_binary(), "-y", "-i", str(source)]
    if overlay is not None:
        args += ["-i", str(overlay)]
        args += [
            "-filter_complex",
            f"[0:v]{video_filter}[base];[base][1:v]overlay=0:0:format=auto,format=yuv420p[outv]",
            "-map",
            "[outv]",
        ]
    else:
        args += ["-vf", f"{video_filter},format=yuv420p", "-map", "0:v:0"]
    args += [
        "-an",
        "-r",
        str(FPS),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        str(output),
    ]
    _run(args)


def _normalise_audio(
    source: Path,
    output: Path,
    *,
    loop: bool,
    total_seconds: float,
    target_lufs: float,
    true_peak_db: float,
) -> None:
    """Two-pass EBU R128 normalization for a licensed bed."""
    input_args = ["-stream_loop", "-1"] if loop else []
    analysis = subprocess.run(  # noqa: S603
        [
            ffmpeg_binary(),
            "-hide_banner",
            "-y",
            *input_args,
            "-i",
            str(source),
            "-t",
            f"{total_seconds:.3f}",
            "-af",
            f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    matches = re.findall(r"\{\s*\"input_i\".*?\}", analysis.stderr, flags=re.DOTALL)
    if analysis.returncode != 0 or not matches:
        raise RuntimeError("ffmpeg could not measure the licensed audio track")
    measured = json.loads(matches[-1])
    required = ("input_i", "input_lra", "input_tp", "input_thresh", "target_offset")
    if any(key not in measured for key in required):
        raise RuntimeError("ffmpeg loudness analysis returned incomplete measurements")
    second_pass = (
        f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA=11:"
        f"measured_I={measured['input_i']}:measured_LRA={measured['input_lra']}:"
        f"measured_TP={measured['input_tp']}:measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']}:linear=true:print_format=summary"
    )
    _run(
        [
            ffmpeg_binary(),
            "-y",
            *input_args,
            "-i",
            str(source),
            "-t",
            f"{total_seconds:.3f}",
            "-af",
            second_pass,
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(output),
        ]
    )


def _concat(
    clips: list[Path], output: Path, *, audio_path: Path | None, total_seconds: float
) -> None:
    """Join the beats with hard cuts, then lay audio under the whole thing.

    Hard cuts are safe here in a way they are not inside a single generated clip: each beat is
    rendered independently, so there is no continuity for a cut to break.
    """
    manifest = output.parent / "concat.txt"
    manifest.write_text(
        "\n".join(f"file '{clip.as_posix()}'" for clip in clips) + "\n", encoding="utf-8"
    )

    args = [ffmpeg_binary(), "-y", "-f", "concat", "-safe", "0", "-i", str(manifest)]
    if audio_path is not None:
        args += ["-i", str(audio_path)]
    else:
        # A silent stereo track. Platforms handle a video with no audio stream inconsistently, and a
        # missing track is not worth debugging later.
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

    args += [
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        "-t",
        f"{total_seconds:.3f}",
        "-movflags",
        "+faststart",
        str(output),
    ]
    _run(args)


# --- Entry point ------------------------------------------------------------------------------


def assemble(request: AssemblyRequest) -> RenderedVideo:
    """Render a treatment into a finished vertical video.

    Returns the same `RenderedVideo` the generated path returns, so callers and the asset pipeline
    cannot tell the two apart — which is what lets this serve as both the primary path and the
    fallback.
    """
    treatment = request.treatment
    if not request.keyframes:
        raise ValueError("At least one keyframe is required to assemble a video")

    with tempfile.TemporaryDirectory(prefix="pourcast-video-") as workdir:
        root = Path(workdir)
        clips: list[Path] = []
        generated_count = 0

        for index, beat in enumerate(treatment.beats):
            motion_clip = (
                request.motion_clips[index]
                if request.motion_clips is not None and index < len(request.motion_clips)
                else None
            )
            clip_path = root / f"beat-{index:02d}.mp4"
            if motion_clip:
                source_path = root / f"beat-{index:02d}-source.mp4"
                source_path.write_bytes(motion_clip)
                overlay_bytes = _compose_beat_overlay(
                    text=beat.on_screen_text,
                    accent=request.accent,
                    archetype=request.archetype,
                )
                overlay_path: Path | None = None
                if overlay_bytes is not None:
                    overlay_path = root / f"beat-{index:02d}-overlay.png"
                    overlay_path.write_bytes(overlay_bytes)
                _render_motion_clip(
                    source_path,
                    clip_path,
                    overlay=overlay_path,
                    seconds=beat.duration_seconds,
                )
                clips.append(clip_path)
                generated_count += 1
                continue

            # Keyframes cycle when the renderer produced fewer frames than the treatment has beats.
            # Reusing a frame under a different move and a different line still reads as a new shot.
            keyframe = request.keyframes[index % len(request.keyframes)]
            frame = _compose_beat_frame(
                keyframe,
                text=beat.on_screen_text,
                accent=request.accent,
                archetype=request.archetype,
            )
            frame_path = root / f"beat-{index:02d}.png"
            frame_path.write_bytes(frame)
            _render_clip(
                frame_path,
                clip_path,
                move=beat.camera,
                seconds=beat.duration_seconds,
                has_text=bool(beat.on_screen_text),
            )
            clips.append(clip_path)

        card_path = root / "end-card.png"
        card_path.write_bytes(
            _compose_end_card(
                treatment.end_card, accent=request.accent, archetype=request.archetype
            )
        )
        card_clip = root / "end-card.mp4"
        _render_clip(
            card_path,
            card_clip,
            move="hold",
            seconds=treatment.end_card.duration_seconds,
            has_text=True,
        )
        clips.append(card_clip)

        output = root / "social.mp4"
        normalized_audio: Path | None = None
        if request.audio_path is not None:
            normalized_audio = root / "normalized-audio.m4a"
            _normalise_audio(
                request.audio_path,
                normalized_audio,
                loop=request.audio_loop,
                total_seconds=treatment.total_seconds,
                target_lufs=request.audio_target_lufs,
                true_peak_db=request.audio_true_peak_db,
            )
        _concat(
            clips,
            output,
            audio_path=normalized_audio,
            total_seconds=treatment.total_seconds,
        )
        data = output.read_bytes()

    logger.info(
        "video_assembled",
        extra={
            "beats": len(treatment.beats),
            "seconds": treatment.total_seconds,
            "format": treatment.format_key,
            "generated_beats": generated_count,
        },
    )
    return RenderedVideo(
        data=data,
        content_type="video/mp4",
        model="assembly-i2v" if generated_count else "assembly",
        prompt=_prompt_record(treatment),
        seconds=round(treatment.total_seconds),
        size=f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}",
        external_id=f"assembly-{uuid.uuid4()}",
    )


def _prompt_record(treatment: VideoTreatment) -> str:
    """A human-readable record of what was cut, stored on the asset for the reviewer."""
    lines = [
        f"format={treatment.format_key} motif={treatment.motif} subject={treatment.subject}",
        f"hook={treatment.hook_text}",
    ]
    lines += [
        f"beat {index + 1}: [{beat.camera}] {beat.event}"
        for index, beat in enumerate(treatment.beats)
    ]
    lines.append(f"end card: {treatment.end_card.store_name}, {treatment.end_card.store_location}")
    return "\n".join(lines)


def beat_count(treatment: VideoTreatment) -> int:
    """Beats plus the end card — what the motion gate expects to see as cuts."""
    return len(treatment.beats) + 1


__all__ = [
    "AssemblyRequest",
    "Beat",
    "FFmpegUnavailableError",
    "assemble",
    "beat_count",
    "ffmpeg_binary",
]
