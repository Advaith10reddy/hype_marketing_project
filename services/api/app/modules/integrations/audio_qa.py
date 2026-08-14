"""Final-edit audio presence, loudness, and clipping QA."""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.modules.integrations.video_assembly import ffmpeg_binary

_INTEGRATED = re.compile(r"\bI:\s*(-?[\d.]+)\s+LUFS")
_PEAK = re.compile(r"\bPeak:\s*(-?[\d.]+)\s+dBFS")


@dataclass(frozen=True, slots=True)
class AudioQAReport:
    present: bool
    intentional: bool
    measured: bool
    integrated_lufs: float | None
    true_peak_db: float | None
    clipped: bool
    passed: bool
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "present": self.present,
            "intentional": self.intentional,
            "measured": self.measured,
            "integrated_lufs": self.integrated_lufs,
            "true_peak_db": self.true_peak_db,
            "clipped": self.clipped,
            "passed": self.passed,
            "error": self.error,
        }


def measure_audio(
    video: bytes, *, target_lufs: float = -14.0, true_peak_limit: float = -1.0
) -> AudioQAReport:
    if not video:
        return AudioQAReport(False, False, False, None, None, False, False, "empty video")
    try:
        with tempfile.TemporaryDirectory(prefix="pourcast-audio-qa-") as workdir:
            path = Path(workdir) / "video.mp4"
            path.write_bytes(video)
            result = subprocess.run(  # noqa: S603
                [
                    ffmpeg_binary(),
                    "-hide_banner",
                    "-i",
                    str(path),
                    "-map",
                    "0:a:0",
                    "-af",
                    "ebur128=peak=true",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
            )
        output = result.stderr
        if "matches no streams" in output or "does not contain any stream" in output:
            return AudioQAReport(False, False, True, None, None, False, False, None)
        integrated_values = _INTEGRATED.findall(output)
        peak_values = _PEAK.findall(output)
        if result.returncode != 0 or not integrated_values:
            return AudioQAReport(
                True, False, False, None, None, False, False, "audio could not be measured"
            )
        integrated = float(integrated_values[-1])
        peak = float(peak_values[-1]) if peak_values else None
        intentional = integrated > -50.0
        clipped = peak is not None and peak >= -0.1
        loudness_ok = abs(integrated - target_lufs) <= 3.0
        peak_ok = peak is None or peak <= true_peak_limit + 0.3
        return AudioQAReport(
            True,
            intentional,
            True,
            integrated,
            peak,
            clipped,
            intentional and not clipped and loudness_ok and peak_ok,
            None,
        )
    except Exception as exc:
        return AudioQAReport(
            False, False, False, None, None, False, False, str(exc)[:240] or type(exc).__name__
        )


__all__ = ["AudioQAReport", "measure_audio"]
