"""Product/label fidelity measurement for generated video clips.

Global image similarity is useless here: the background, lighting, and camera are supposed to move.
This check instead matches local features from the supplied product cutout into sampled video frames,
estimates a geometric transform, and compares the aligned label-region edges. A clip that cannot
reliably locate the product is rejected just like one whose located label has drifted.
"""

from __future__ import annotations

import statistics
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class LabelFidelityReport:
    score: float
    detected_fraction: float
    sample_scores: tuple[float, ...]
    measured: bool
    threshold: float
    passed: bool
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "score": round(self.score, 4),
            "detected_fraction": round(self.detected_fraction, 4),
            "sample_scores": [round(value, 4) for value in self.sample_scores],
            "measured": self.measured,
            "threshold": self.threshold,
            "passed": self.passed,
            "error": self.error,
        }


def _reference_image(data: bytes) -> tuple[Any, Any]:
    import cv2
    import numpy as np

    decoded = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if decoded is None:
        raise ValueError("source cutout could not be decoded")
    if decoded.ndim == 3 and decoded.shape[2] == 4:
        alpha = decoded[:, :, 3]
        ys, xs = np.where(alpha > 24)
        if len(xs) == 0:
            raise ValueError("source cutout alpha is empty")
        decoded = decoded[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1, :3]
        alpha = alpha[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    else:
        alpha = np.full(decoded.shape[:2], 255, dtype=np.uint8)
    gray = cv2.cvtColor(decoded, cv2.COLOR_BGR2GRAY)
    if gray.shape[1] > 480:
        scale = 480 / gray.shape[1]
        size = (480, max(1, round(gray.shape[0] * scale)))
        gray = cv2.resize(gray, size, interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, size, interpolation=cv2.INTER_NEAREST)
    return gray, alpha


def _sample_frames(video_path: Path, count: int) -> list[Any]:
    import cv2

    capture = cv2.VideoCapture(str(video_path))
    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:
            return []
        indices = sorted({round(index * (total - 1) / max(1, count - 1)) for index in range(count)})
        frames: list[Any] = []
        for index in indices:
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            if ok and frame is not None:
                frames.append(frame)
        return frames
    finally:
        capture.release()


def _frame_score(reference: Any, alpha: Any, frame: Any) -> float | None:
    import cv2
    import numpy as np

    orb = cv2.ORB_create(nfeatures=1200, fastThreshold=8)
    ref_keypoints, ref_descriptors = orb.detectAndCompute(reference, alpha)
    frame_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    frame_keypoints, frame_descriptors = orb.detectAndCompute(frame_gray, None)
    if (
        ref_descriptors is None
        or frame_descriptors is None
        or len(ref_keypoints) < 8
        or len(frame_keypoints) < 8
    ):
        return None

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(ref_descriptors, frame_descriptors, k=2)
    good = []
    for pair in pairs:
        if len(pair) != 2:
            continue
        first, second = pair
        if first.distance < 0.72 * second.distance:
            good.append(first)
    if len(good) < 8:
        return None

    source_points = np.float32([ref_keypoints[item.queryIdx].pt for item in good]).reshape(-1, 1, 2)
    target_points = np.float32([frame_keypoints[item.trainIdx].pt for item in good]).reshape(-1, 1, 2)
    transform, inlier_mask = cv2.findHomography(source_points, target_points, cv2.RANSAC, 4.0)
    if transform is None or inlier_mask is None:
        return None
    inliers = int(inlier_mask.sum())
    if inliers < 6:
        return None

    match_coverage = min(1.0, inliers / 24.0)
    inlier_quality = min(1.0, inliers / max(1, len(good)))

    inverse = np.linalg.inv(transform)
    aligned = cv2.warpPerspective(
        frame_gray, inverse, (reference.shape[1], reference.shape[0]), flags=cv2.INTER_LINEAR
    )
    # Most bottle labels occupy the central-lower body. Restricting the aligned comparison prevents
    # cap highlights and transparent glass from dominating the identity signal.
    height, width = reference.shape
    label_mask = np.zeros_like(alpha)
    label_mask[int(height * 0.28) : int(height * 0.82), int(width * 0.12) : int(width * 0.88)] = 255
    label_mask = cv2.bitwise_and(label_mask, alpha)
    ref_edges = cv2.Canny(reference, 60, 160)
    aligned_edges = cv2.Canny(aligned, 60, 160)
    pixels = label_mask > 0
    if int(pixels.sum()) < 100:
        return None
    first = ref_edges[pixels].astype(np.float32)
    second = aligned_edges[pixels].astype(np.float32)
    edge_similarity = 1.0 - float(np.mean(np.abs(first - second)) / 255.0)
    return max(0.0, min(1.0, 0.4 * match_coverage + 0.25 * inlier_quality + 0.35 * edge_similarity))


def measure_label_fidelity(
    video: bytes,
    source_cutout: bytes,
    *,
    threshold: float = 0.78,
    samples: int = 5,
) -> LabelFidelityReport:
    """Measure and decide clip fidelity. Failure to measure is a rejection, not a free pass."""
    if not video or not source_cutout:
        return LabelFidelityReport(
            0.0, 0.0, (), False, threshold, False, "empty video or source cutout"
        )
    try:
        reference, alpha = _reference_image(source_cutout)
        with tempfile.TemporaryDirectory(prefix="pourcast-fidelity-") as workdir:
            path = Path(workdir) / "clip.mp4"
            path.write_bytes(video)
            frames = _sample_frames(path, samples)
        if not frames:
            raise ValueError("no video frames decoded")
        measured = tuple(
            score
            for frame in frames
            if (score := _frame_score(reference, alpha, frame)) is not None
        )
        detected_fraction = len(measured) / len(frames)
        if not measured:
            return LabelFidelityReport(
                0.0, detected_fraction, (), True, threshold, False, "product was not detected"
            )
        score = float(statistics.median(measured))
        severe_floor = threshold * 0.70
        passed = detected_fraction >= 0.80 and score >= threshold and min(measured) >= severe_floor
        return LabelFidelityReport(
            score, detected_fraction, measured, True, threshold, passed, None
        )
    except Exception as exc:
        return LabelFidelityReport(
            0.0, 0.0, (), False, threshold, False, str(exc)[:240] or type(exc).__name__
        )


__all__ = ["LabelFidelityReport", "measure_label_fidelity"]
