"""Running the compliance checker against a persisted draft.

The checker itself is pure; this module is the I/O around it — loading configuration, resolving the
attached assets' rights status, and writing the verdict back onto the draft.

Called automatically whenever a draft enters review and after every edit or regeneration, so the
stored `compliance_status` is never stale relative to the copy it describes.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assets.models import Asset, RightsStatus
from app.modules.compliance.checker import (
    ComplianceConfig,
    ComplianceReport,
    DraftContent,
    check_draft,
)
from app.modules.generation.enums import PostType
from app.modules.generation.models import ComplianceStatus, PostDraft
from app.modules.integrations.audio_qa import AudioQAReport
from app.modules.integrations.motion_qa import MotionReport
from app.modules.organizations.models import OrgSettings

logger = logging.getLogger(__name__)


def _video_motion(draft: PostDraft) -> tuple[MotionReport | None, int | None]:
    """Rehydrate generation-time video QA without trusting malformed JSON.

    The generator stores this measurement in `generation_meta.video`; the pure checker accepts a
    `MotionReport`. Keeping the conversion here makes the persisted approval path enforce the same
    rule as the unit-tested checker path.
    """
    video = (draft.generation_meta or {}).get("video")
    if not isinstance(video, dict):
        return None, None

    raw_expected = video.get("expected_shots")
    try:
        expected_shots = int(raw_expected) if raw_expected is not None else None
    except (TypeError, ValueError):
        expected_shots = None
    if expected_shots is not None and expected_shots < 1:
        expected_shots = None

    raw_motion = video.get("motion")
    if not isinstance(raw_motion, dict):
        return None, expected_shots
    try:
        report = MotionReport(
            peak_luma_delta=float(raw_motion.get("peak_luma_delta", 0.0)),
            mean_luma_delta=float(raw_motion.get("mean_luma_delta", 0.0)),
            scene_cuts=int(raw_motion.get("scene_cuts", 0)),
            frames=int(raw_motion.get("frames", 0)),
            measured=bool(raw_motion.get("measured", False)),
            error=str(raw_motion["error"])[:200] if raw_motion.get("error") else None,
        )
    except (TypeError, ValueError):
        logger.warning("draft_has_invalid_video_motion", extra={"draft_id": str(draft.id)})
        return None, expected_shots
    return report, expected_shots


def _video_audio(draft: PostDraft) -> AudioQAReport | None:
    if draft.post_type not in {PostType.REEL, PostType.VIDEO}:
        return None
    video = (draft.generation_meta or {}).get("video")
    raw = video.get("audio_qa") if isinstance(video, dict) else None
    if not isinstance(raw, dict):
        return AudioQAReport(False, False, True, None, None, False, False, None)
    try:
        return AudioQAReport(
            present=bool(raw.get("present", False)),
            intentional=bool(raw.get("intentional", False)),
            measured=bool(raw.get("measured", False)),
            integrated_lufs=float(raw["integrated_lufs"])
            if raw.get("integrated_lufs") is not None
            else None,
            true_peak_db=float(raw["true_peak_db"])
            if raw.get("true_peak_db") is not None
            else None,
            clipped=bool(raw.get("clipped", False)),
            passed=bool(raw.get("passed", False)),
            error=str(raw["error"])[:200] if raw.get("error") else None,
        )
    except (TypeError, ValueError):
        logger.warning("draft_has_invalid_video_audio", extra={"draft_id": str(draft.id)})
        return AudioQAReport(False, False, False, None, None, False, False, "invalid audio QA")


async def load_config(session: AsyncSession, organization_id: uuid.UUID) -> ComplianceConfig:
    settings_row = (
        await session.execute(
            select(OrgSettings).where(OrgSettings.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    return ComplianceConfig.from_settings(settings_row.compliance_strings if settings_row else None)


async def build_content(session: AsyncSession, draft: PostDraft) -> DraftContent:
    """Resolve the draft into the shape the checker understands, including asset rights."""
    asset_ids: list[uuid.UUID] = []
    for raw in draft.asset_ids or []:
        try:
            asset_ids.append(uuid.UUID(str(raw)))
        except (ValueError, AttributeError, TypeError):
            # A malformed id cannot be verified as cleared, so it is simply not counted — the
            # asset check then fails, which is the correct fail-closed behaviour.
            logger.warning("draft_has_unparsable_asset_id", extra={"draft_id": str(draft.id)})

    cleared = 0
    if asset_ids:
        cleared = len(
            (
                await session.execute(
                    select(Asset.id).where(
                        Asset.organization_id == draft.organization_id,
                        Asset.id.in_(asset_ids),
                        Asset.rights_status == RightsStatus.CLEARED,
                    )
                )
            )
            .scalars()
            .all()
        )

    motion, expected_shots = _video_motion(draft)
    audio = _video_audio(draft)
    return DraftContent(
        caption=draft.caption or "",
        hashtags=[str(tag) for tag in (draft.hashtags or [])],
        first_comment=draft.first_comment,
        cta=draft.cta,
        engagement_type=draft.engagement_type,
        target_platforms=[str(platform) for platform in (draft.target_platforms or [])],
        attached_asset_count=len(draft.asset_ids or []),
        cleared_asset_count=cleared,
        needs_manual_asset=draft.needs_manual_asset,
        motion=motion,
        audio=audio,
        expected_shots=expected_shots,
    )


async def run_check(
    session: AsyncSession, draft: PostDraft, *, commit: bool = True
) -> ComplianceReport:
    """Check a draft and persist the verdict onto it."""
    config = await load_config(session, draft.organization_id)
    content = await build_content(session, draft)
    report = check_draft(content, config)

    draft.compliance_status = ComplianceStatus.PASSED if report.passed else ComplianceStatus.FAILED
    draft.compliance_report = report.as_dict()

    if commit:
        await session.commit()
        await session.refresh(draft)

    logger.info(
        "compliance_checked",
        extra={
            "draft_id": str(draft.id),
            "compliance_status": draft.compliance_status.value,
            "failures": [check.rule for check in report.blocking_failures],
        },
    )
    return report
