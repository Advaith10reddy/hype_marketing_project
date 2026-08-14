from __future__ import annotations

import json
import math
import struct
import wave
from datetime import date
from io import BytesIO

import pytest
from PIL import Image

from app.core.config import Settings
from app.modules.compliance.checker import ComplianceConfig, DraftContent, check_draft
from app.modules.compliance.rules import RULE_VIDEO_AUDIO
from app.modules.generation.video_treatment import Beat, EndCard, VideoTreatment
from app.modules.integrations.audio_qa import AudioQAReport, measure_audio
from app.modules.integrations.video_assembly import AssemblyRequest, assemble, ffmpeg_binary
from app.modules.integrations.video_audio import prepare_audio


def _treatment() -> VideoTreatment:
    return VideoTreatment(
        hook_text="The fast useful hook",
        format_key="product_reveal",
        motif="light_play",
        subject="product",
        premise="A concise product reveal with a fast hook and slower payoff.",
        beats=[
            Beat(
                shot="The exact bottle emerges from a directional pool of light.",
                narrative_role="hook",
                event="a narrow light travels across the unchanged product label",
                duration_seconds=3,
            ),
            Beat(
                shot="The exact bottle resolves in a complete hero composition.",
                narrative_role="payoff",
                event="condensation forms once as the background settles out of focus",
                duration_seconds=3,
            ),
        ],
        end_card=EndCard(
            store_name="Westford Wines & Spirits",
            store_location="Westford, Massachusetts",
            compliance_line="21+ only. Please drink responsibly.",
        ),
    )


def _write_tone(path, *, seconds: float = 8.0) -> None:  # type: ignore[no-untyped-def]
    sample_rate = 48_000
    frames = int(sample_rate * seconds)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        for index in range(frames):
            value = int(7000 * math.sin(2 * math.pi * 220 * index / sample_rate))
            output.writeframesraw(struct.pack("<hh", value, value))


def _write_manifest(root, *, license_id: str = "license-1", rights: str = "cleared") -> None:  # type: ignore[no-untyped-def]
    payload = {
        "assets": [
            {
                "id": "warm-120",
                "kind": "music",
                "file": "warm.wav",
                "duration_seconds": 8,
                "bpm": 120,
                "beat_offset_seconds": 0,
                "loopable": False,
                "license_id": license_id,
                "rights_status": rights,
                "categories": ["generic_product"],
                "moods": ["warm"],
                "platforms": ["instagram"],
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            }
        ]
    }
    (root / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")


def _settings(root) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(video_audio_enabled=True, video_audio_library_dir=str(root))


def test_audio_selector_requires_cleared_rights_and_license(tmp_path) -> None:  # type: ignore[no-untyped-def]
    _write_tone(tmp_path / "warm.wav")
    _write_manifest(tmp_path, license_id="", rights="cleared")

    result = prepare_audio(
        _treatment(),
        _settings(tmp_path),
        mood="warm",
        platforms=["instagram"],
        target_date=date(2026, 8, 14),
        seed="draft-1",
    )

    assert result.audio_path is None
    assert result.metadata["status"] == "licensed_audio_unavailable"


def test_audio_selector_applies_fast_hook_and_music_grid(tmp_path) -> None:  # type: ignore[no-untyped-def]
    _write_tone(tmp_path / "warm.wav")
    _write_manifest(tmp_path)

    result = prepare_audio(
        _treatment(),
        _settings(tmp_path),
        mood="warm",
        platforms=["instagram"],
        target_date=date(2026, 8, 14),
        seed="draft-1",
    )

    assert result.audio_path == (tmp_path / "warm.wav").resolve()
    assert result.treatment.beats[0].duration_seconds == 1.5
    assert result.treatment.total_seconds == _treatment().total_seconds
    assert result.metadata["grid_driver"] == "music"
    assert result.metadata["license_id"] == "license-1"
    assert result.metadata["grid_alignment_passed"] is True


def _keyframe() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (720, 1280), (65, 25, 18)).save(buffer, format="PNG")
    return buffer.getvalue()


try:
    _HAS_FFMPEG = bool(ffmpeg_binary())
except Exception:  # pragma: no cover - machine dependent
    _HAS_FFMPEG = False


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg unavailable")
def test_licensed_audio_is_normalized_and_passes_final_qa(tmp_path) -> None:  # type: ignore[no-untyped-def]
    _write_tone(tmp_path / "warm.wav")
    _write_manifest(tmp_path)
    settings = _settings(tmp_path)
    prepared = prepare_audio(
        _treatment(),
        settings,
        mood="warm",
        platforms=["instagram"],
        target_date=date(2026, 8, 14),
        seed="draft-1",
    )

    rendered = assemble(
        AssemblyRequest(
            treatment=prepared.treatment,
            keyframes=[_keyframe(), _keyframe()],
            audio_path=prepared.audio_path,
            audio_loop=prepared.loop_audio,
            audio_target_lufs=settings.video_audio_target_lufs,
            audio_true_peak_db=settings.video_audio_true_peak_db,
        )
    )
    report = measure_audio(rendered.data)

    assert report.present is True
    assert report.intentional is True
    assert report.clipped is False
    assert report.passed is True


def test_compliance_rejects_a_silent_audio_stream() -> None:
    content = DraftContent(
        caption="21+ only. Please drink responsibly. Available in store.",
        attached_asset_count=1,
        cleared_asset_count=1,
        audio=AudioQAReport(True, False, True, -91.0, -91.0, False, False),
    )
    report = check_draft(content, ComplianceConfig())
    audio_check = next(check for check in report.checks if check.rule == RULE_VIDEO_AUDIO)

    assert audio_check.passed is False
    assert "silent AAC" in (audio_check.detail or "")
