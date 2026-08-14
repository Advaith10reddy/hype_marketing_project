"""Rights-filtered licensed audio selection and rhythm-aware treatment pacing."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.modules.generation.video_treatment import VideoTreatment

logger = logging.getLogger(__name__)

_PACING: dict[str, dict[str, tuple[float, float]]] = {
    "generic_product": {"hook": (0.8, 1.5), "body": (2.0, 4.0), "payoff": (3.0, 5.0)},
    "mixology_tutorial": {"hook": (0.6, 1.2), "body": (1.5, 4.0), "payoff": (3.0, 6.0)},
    "asmr_sensory": {"hook": (0.8, 1.5), "body": (2.0, 5.0), "payoff": (3.0, 6.0)},
    "food_occasion_pairing": {"hook": (0.8, 1.5), "body": (2.0, 5.0), "payoff": (3.0, 6.0)},
    "tasting_educational": {"hook": (1.0, 2.0), "body": (4.0, 8.0), "payoff": (4.0, 8.0)},
    "bartender_spotlight": {"hook": (1.0, 2.0), "body": (4.0, 10.0), "payoff": (3.0, 6.0)},
}


@dataclass(frozen=True, slots=True)
class LicensedTrack:
    asset_id: str
    path: Path
    license_id: str
    categories: tuple[str, ...]
    moods: tuple[str, ...]
    platforms: tuple[str, ...]
    duration_seconds: float
    loopable: bool
    bpm: float | None
    beat_offset_seconds: float


@dataclass(frozen=True, slots=True)
class AudioPreparation:
    treatment: VideoTreatment
    audio_path: Path | None
    loop_audio: bool
    metadata: dict[str, Any]


def _inside(root: Path, value: Path) -> bool:
    try:
        value.relative_to(root)
    except ValueError:
        return False
    return True


def _read_tracks(settings: Settings, *, target_date: date) -> list[LicensedTrack]:
    if not settings.video_audio_enabled or not settings.video_audio_library_dir:
        return []
    root = Path(settings.video_audio_library_dir).resolve()
    manifest = (root / settings.video_audio_manifest).resolve()
    if not _inside(root, manifest) or not manifest.is_file():
        logger.warning("video_audio_manifest_unavailable")
        return []
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("video_audio_manifest_invalid")
        return []
    assets = payload.get("assets") if isinstance(payload, dict) else None
    if not isinstance(assets, list):
        return []

    tracks: list[LicensedTrack] = []
    for item in assets:
        if not isinstance(item, dict) or item.get("kind") != "music":
            continue
        if item.get("rights_status") != "cleared" or not str(item.get("license_id") or ""):
            continue
        try:
            valid_from = date.fromisoformat(str(item.get("valid_from") or "1900-01-01"))
            valid_until = date.fromisoformat(str(item.get("valid_until") or "2999-12-31"))
            path = (root / str(item["file"])).resolve()
            duration = float(item["duration_seconds"])
            bpm = float(item["bpm"]) if item.get("bpm") else None
        except (KeyError, TypeError, ValueError):
            continue
        if not valid_from <= target_date <= valid_until:
            continue
        if not _inside(root, path) or not path.is_file() or duration <= 0:
            continue
        tracks.append(
            LicensedTrack(
                asset_id=str(item.get("id") or path.stem),
                path=path,
                license_id=str(item["license_id"]),
                categories=tuple(str(value) for value in item.get("categories") or ()),
                moods=tuple(str(value) for value in item.get("moods") or ()),
                platforms=tuple(str(value) for value in item.get("platforms") or ()),
                duration_seconds=duration,
                loopable=bool(item.get("loopable", False)),
                bpm=bpm if bpm and 40 <= bpm <= 240 else None,
                beat_offset_seconds=max(0.0, float(item.get("beat_offset_seconds") or 0.0)),
            )
        )
    return tracks


def _select_track(
    tracks: list[LicensedTrack],
    *,
    category: str,
    mood: str | None,
    platforms: list[str],
    seconds: float,
    seed: str,
) -> LicensedTrack | None:
    candidates: list[tuple[int, str, LicensedTrack]] = []
    wanted_platforms = {value.casefold() for value in platforms}
    wanted_mood = (mood or "").casefold()
    for track in tracks:
        allowed = {value.casefold() for value in track.platforms}
        if wanted_platforms and allowed and not wanted_platforms <= allowed:
            continue
        if track.duration_seconds < seconds and not track.loopable:
            continue
        categories = {value.casefold() for value in track.categories}
        moods = {value.casefold() for value in track.moods}
        score = 4 if category.casefold() in categories else 1 if "all" in categories else 0
        score += 2 if wanted_mood and wanted_mood in moods else 0
        digest = hashlib.sha256(f"{seed}|{track.asset_id}".encode()).hexdigest()
        candidates.append((score, digest, track))
    return max(candidates, key=lambda value: (value[0], value[1]))[2] if candidates else None


def _role_group(role: str) -> str:
    if role == "hook":
        return "hook"
    if role in {"payoff", "cta"}:
        return "payoff"
    return "body"


def _rhythm_treatment(
    treatment: VideoTreatment,
    *,
    bpm: float | None,
    beat_offset: float,
    tolerance_ms: int,
) -> tuple[VideoTreatment, list[float], float, float]:
    profile = _PACING.get(treatment.content_category, _PACING["generic_product"])
    original = [beat.duration_seconds for beat in treatment.beats]
    durations = list(original)
    removed = 0.0
    for index, beat in enumerate(treatment.beats):
        _minimum, maximum = profile[_role_group(beat.narrative_role)]
        if beat.narrative_role == "hook" and durations[index] > maximum:
            removed += durations[index] - maximum
            durations[index] = maximum
    for index in reversed(range(len(durations))):
        if removed <= 0:
            break
        _minimum, maximum = profile[_role_group(treatment.beats[index].narrative_role)]
        room = max(0.0, maximum - durations[index])
        addition = min(room, removed)
        durations[index] += addition
        removed -= addition
    if removed > 0.001:
        durations = original

    grid: list[float] = []
    max_grid_error_ms = 0.0
    max_snap_adjustment_ms = 0.0
    if bpm:
        interval = 60.0 / bpm
        value = beat_offset
        while value <= treatment.total_seconds + interval:
            if value > 0:
                grid.append(round(value, 4))
            value += interval
        cumulative = 0.0
        for index in range(len(durations) - 1):
            cumulative += durations[index]
            nearest = min(grid, key=lambda point: abs(point - cumulative)) if grid else cumulative
            offset_ms = abs(nearest - cumulative) * 1000
            delta = nearest - cumulative
            if durations[index] + delta >= 0.4 and durations[index + 1] - delta >= 0.4:
                durations[index] += nearest - cumulative
                durations[index + 1] -= nearest - cumulative
                max_snap_adjustment_ms = max(max_snap_adjustment_ms, offset_ms)
            else:
                max_grid_error_ms = max(max_grid_error_ms, offset_ms)

    candidate = treatment.model_copy(deep=True)
    for beat, duration in zip(candidate.beats, durations, strict=True):
        beat.duration_seconds = round(duration, 3)
    try:
        candidate = VideoTreatment.model_validate(candidate.model_dump())
    except ValueError:
        return treatment, grid, 0.0, 0.0
    return candidate, grid, max_grid_error_ms, max_snap_adjustment_ms


def prepare_audio(
    treatment: VideoTreatment,
    settings: Settings,
    *,
    mood: str | None,
    platforms: list[str],
    target_date: date,
    seed: str,
) -> AudioPreparation:
    tracks = _read_tracks(settings, target_date=target_date)
    track = _select_track(
        tracks,
        category=treatment.content_category,
        mood=mood,
        platforms=platforms,
        seconds=treatment.total_seconds,
        seed=seed,
    )
    paced, grid, grid_error_ms, snap_adjustment_ms = _rhythm_treatment(
        treatment,
        bpm=track.bpm if track else None,
        beat_offset=track.beat_offset_seconds if track else 0.0,
        tolerance_ms=settings.video_audio_grid_tolerance_ms,
    )
    if track is None:
        return AudioPreparation(
            paced,
            None,
            False,
            {
                "status": "licensed_audio_unavailable",
                "grid_driver": "narrative",
                "tts": "disabled_pending_approved_provider",
            },
        )
    cut_points: list[float] = []
    elapsed = 0.0
    for beat in paced.beats[:-1]:
        elapsed += beat.duration_seconds
        cut_points.append(round(elapsed, 3))
    return AudioPreparation(
        paced,
        track.path,
        track.loopable,
        {
            "status": "licensed_track_selected",
            "asset_id": track.asset_id,
            "license_id": track.license_id,
            "categories": list(track.categories),
            "moods": list(track.moods),
            "bpm": track.bpm,
            "grid_driver": "music" if track.bpm else "narrative",
            "beat_grid": grid,
            "cut_points": cut_points,
            "max_grid_error_ms": round(grid_error_ms, 2),
            "max_snap_adjustment_ms": round(snap_adjustment_ms, 2),
            "grid_tolerance_ms": settings.video_audio_grid_tolerance_ms,
            "grid_alignment_passed": grid_error_ms <= settings.video_audio_grid_tolerance_ms,
            "tts": "disabled_pending_approved_provider",
        },
    )


__all__ = ["AudioPreparation", "LicensedTrack", "prepare_audio"]
