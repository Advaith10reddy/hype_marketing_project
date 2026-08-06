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
from app.modules.generation.models import ComplianceStatus, PostDraft
from app.modules.organizations.models import OrgSettings

logger = logging.getLogger(__name__)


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
