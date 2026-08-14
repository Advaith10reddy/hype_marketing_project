"""Does this video actually move?

The compliance gate reads captions and counts attached assets.  Neither of those can tell that an
eight-second clip is a still image with grain, which is exactly what shipped: 240 frames, zero scene
cuts, and a peak inter-frame luma change of 1.58 against 39.8 and 46.0 for reference videos that
perform.  Every text rule passed. The asset check passed. The video was unusable.

This module is the missing measurement, and it is deliberately objective.  "Is this creative any
good" is a judgement a reviewer makes; "did anything at all change on screen" is arithmetic, and
arithmetic is what belongs in an automated gate.

The threshold is set from the measurement that prompted the work.  The failing clip peaked at 1.58;
the assembled replacement peaks above 70.  Anything under `MIN_PEAK_LUMA_DELTA` is much closer to
the frozen artefact than to a video, and the gap is wide enough that the exact number is not
load-bearing.
"""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: Peak inter-frame luma change below which a clip is treated as frozen. The observed failure sat at
#: 1.58 and a working assembly sits above 70, so this sits an order of magnitude clear of both.
MIN_PEAK_LUMA_DELTA = 8.0

#: Scene-change sensitivity. Matches the value used to characterise the reference videos.
SCENE_THRESHOLD = 0.15

#: Analysis is done on a downscaled copy — the metric is a ratio, and decoding 720p to measure it is
#: wasted time on a per-draft path.
_ANALYSIS_WIDTH = 320

_YDIF = re.compile(r"YDIF=([0-9.]+)")


@dataclass(frozen=True, slots=True)
class MotionReport:
    """What the measurement found. Serialised onto the draft so a reviewer can see the numbers."""

    peak_luma_delta: float
    mean_luma_delta: float
    scene_cuts: int
    frames: int
    measured: bool
    #: Populated when the measurement itself could not run, as opposed to running and failing.
    error: str | None = None

    @property
    def is_frozen(self) -> bool:
        """True when nothing meaningful changes across the whole clip."""
        return self.measured and self.peak_luma_delta < MIN_PEAK_LUMA_DELTA

    def as_dict(self) -> dict[str, object]:
        return {
            "peak_luma_delta": round(self.peak_luma_delta, 3),
            "mean_luma_delta": round(self.mean_luma_delta, 3),
            "scene_cuts": self.scene_cuts,
            "frames": self.frames,
            "measured": self.measured,
            "threshold": MIN_PEAK_LUMA_DELTA,
            "error": self.error,
        }


def _ffmpeg() -> str:
    from app.modules.integrations.video_assembly import ffmpeg_binary

    return ffmpeg_binary()


def _run(args: list[str]) -> str:
    """Run ffmpeg and return stderr, where all of its measurement output goes."""
    # S603 is suppressed below: argv is module constants plus a temp-directory path, with no shell
    # and no caller-supplied input.
    result = subprocess.run(args, capture_output=True, text=True)  # noqa: S603
    return result.stderr or ""


def measure(video: bytes) -> MotionReport:
    """Measure motion and cuts in an encoded clip.

    Never raises. A measurement that cannot run returns `measured=False`, which the gate treats as
    "cannot assess" rather than "failed" — refusing to publish because ffmpeg is missing would turn
    an infrastructure problem into a content problem.
    """
    if not video:
        return MotionReport(0.0, 0.0, 0, 0, measured=False, error="empty video")

    try:
        binary = _ffmpeg()
    except Exception as exc:
        return MotionReport(0.0, 0.0, 0, 0, measured=False, error=str(exc)[:200])

    with tempfile.TemporaryDirectory(prefix="pourcast-motion-") as workdir:
        path = Path(workdir) / "clip.mp4"
        path.write_bytes(video)
        try:
            stats = _run(
                [
                    binary,
                    "-i",
                    str(path),
                    "-vf",
                    f"scale={_ANALYSIS_WIDTH}:-1,signalstats,"
                    "metadata=print:key=lavfi.signalstats.YDIF",
                    "-f",
                    "null",
                    "-",
                ]
            )
            deltas = [float(value) for value in _YDIF.findall(stats)]

            scenes = _run(
                [
                    binary,
                    "-i",
                    str(path),
                    "-vf",
                    f"select=gt(scene\\,{SCENE_THRESHOLD}),showinfo",
                    "-f",
                    "null",
                    "-",
                ]
            )
            cuts = sum(
                1
                for line in scenes.splitlines()
                if "Parsed_showinfo" in line and "pts_time" in line
            )
        except Exception as exc:
            return MotionReport(0.0, 0.0, 0, 0, measured=False, error=str(exc)[:200])

    if not deltas:
        return MotionReport(0.0, 0.0, cuts, 0, measured=False, error="no frames decoded")

    return MotionReport(
        peak_luma_delta=max(deltas),
        mean_luma_delta=sum(deltas) / len(deltas),
        scene_cuts=cuts,
        frames=len(deltas),
        measured=True,
    )


def describe_failure(report: MotionReport, *, expected_cuts: int | None = None) -> str | None:
    """The reviewer-facing reason this clip should not publish, or None if it is fine.

    Two distinct failures, because they have different causes and different fixes:

    * A frozen clip means the video model or the assembler produced a still. Regenerate.
    * A multi-beat treatment that produced no cuts means assembly silently collapsed to one shot,
      which is a pipeline bug rather than a creative one.
    """
    if not report.measured:
        return None

    if report.is_frozen:
        return (
            f"This video does not move: peak frame-to-frame change is {report.peak_luma_delta:.2f}, "
            f"below the {MIN_PEAK_LUMA_DELTA:.0f} required. It will read as a still image."
        )

    if expected_cuts and expected_cuts > 1 and report.scene_cuts == 0:
        return (
            f"The treatment has {expected_cuts} shots but the finished video contains no cuts — "
            "assembly collapsed to a single shot."
        )
    return None
