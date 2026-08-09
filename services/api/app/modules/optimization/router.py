"""Performance, learning, and reply endpoints.

Read endpoints are open to both dashboards; anything that writes, approves, or sends is behind the
editor roles. The reply-send route is the one that matters: like the publish route, its gate lives in the
service layer so an HTTP caller cannot route around it.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentPrincipal
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.errors import NotFoundError
from app.core.schemas import Page
from app.modules.integrations.configuration import effective_ai_settings
from app.modules.integrations.llm import get_llm_client
from app.modules.optimization import service
from app.modules.optimization.models import ReplyStatus, RollupDimension
from app.modules.optimization.rollups import MIN_SAMPLE, label_for
from app.modules.optimization.schemas import (
    AdjustmentEntry,
    AdjustmentUpdate,
    LearningResponse,
    ReplyApprove,
    ReplyRead,
    ReplyReject,
    RollupEntry,
    WhatsWorkingResponse,
)
from app.modules.organizations.models import Organization

router = APIRouter(tags=["performance"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def _organization(session: AsyncSession, organization_id: UUID) -> Organization:
    organization = (
        await session.execute(select(Organization).where(Organization.id == organization_id))
    ).scalar_one_or_none()
    if organization is None:
        raise NotFoundError("Organization not found")
    return organization


# --- Performance ------------------------------------------------------------


@router.get(
    "/performance/rollups",
    response_model=list[RollupEntry],
    summary="Aggregated performance by dimension",
    description=(
        "The most recently computed 90-day window. `reliable` is false below the sample floor — the row "
        "is still shown, because hiding a small sample is its own kind of dishonesty, but it must not be "
        "read as a trend."
    ),
)
async def get_rollups(
    organization_id: OrgId,
    session: Session,
    dimension: RollupDimension | None = None,
) -> list[RollupEntry]:
    rows = await service.load_rollups(session, organization_id, dimension=dimension)
    return [
        RollupEntry(
            dimension=row.dimension,
            value=row.dimension_value,
            label=label_for(row.dimension, row.dimension_value),
            sample_size=row.sample_size,
            avg_engagement_rate=(
                str(row.avg_engagement_rate) if row.avg_engagement_rate is not None else None
            ),
            avg_reach=row.avg_reach,
            reliable=row.sample_size >= MIN_SAMPLE,
        )
        for row in rows
    ]


@router.get(
    "/performance/whats-working",
    response_model=WhatsWorkingResponse,
    summary="Plain-language summary of what is performing",
    description="Returns no headlines at all rather than manufacturing one from too little data.",
)
async def get_whats_working(organization_id: OrgId, session: Session) -> WhatsWorkingResponse:
    return WhatsWorkingResponse(**await service.whats_working(session, organization_id))


# --- Optimization -----------------------------------------------------------


@router.get(
    "/optimization/scoring-adjustments",
    response_model=list[AdjustmentEntry],
    summary="Every active nudge and the evidence behind it",
    description=(
        "Each row carries the sentence that justifies it, its sample size, and whether a human has "
        "overridden it. Adjustments are capped at ±15% and never touch compliance, the product "
        "cooldown, or human approval."
    ),
)
async def get_adjustments(organization_id: OrgId, session: Session) -> list[AdjustmentEntry]:
    overview = await service.learning_overview(session, organization_id)
    return [AdjustmentEntry(**entry) for entry in overview["adjustments"]]


@router.patch(
    "/optimization/scoring-adjustments/{adjustment_id}",
    response_model=AdjustmentEntry,
    summary="Switch one adjustment on or off",
    description=(
        "The override. A disabled row is kept, not deleted, so the decision is visible and survives the "
        "next recompute."
    ),
)
async def update_adjustment(
    adjustment_id: UUID,
    payload: AdjustmentUpdate,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
) -> AdjustmentEntry:
    row = await service.set_adjustment_enabled(
        session,
        organization_id,
        adjustment_id,
        enabled=payload.enabled,
        actor_user_id=principal.user_id,
    )
    return AdjustmentEntry(
        id=row.id,
        dimension=row.dimension,
        value=row.dimension_value,
        label=label_for(row.dimension, row.dimension_value),
        factor=str(row.factor),
        percent=f"{(row.factor - 1) * 100:+.1f}%",
        reason=row.reason,
        sample_size=row.sample_size,
        enabled=row.enabled,
        overridden=row.overridden_at is not None,
    )


@router.get(
    "/optimization/learning",
    response_model=LearningResponse,
    summary="What the system has learned, and whether it is working",
    description=(
        "The internal view: reviewer feedback counts, the approval-without-edits rate week by week, the "
        "active prompt version, and every scoring adjustment."
    ),
)
async def get_learning(organization_id: OrgId, session: Session) -> LearningResponse:
    return LearningResponse(**await service.learning_overview(session, organization_id))


# --- Comment replies --------------------------------------------------------


@router.post(
    "/comments/{comment_id}/suggest-reply",
    response_model=ReplyRead,
    status_code=status.HTTP_201_CREATED,
    summary="Draft a reply for a human to review",
    description=(
        "A POST rather than a GET despite the phase brief: it calls a paid model and writes a row, so it "
        "is not a safe, cacheable read. Asking twice returns the same suggestion unless `regenerate` is "
        "set. The comment text is fenced as untrusted data."
    ),
)
async def suggest_reply(
    comment_id: UUID,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
    regenerate: Annotated[bool, Query(description="Draft a fresh suggestion")] = False,
) -> ReplyRead:
    organization = await _organization(session, organization_id)
    runtime_settings = await effective_ai_settings(session, organization.id, settings)
    reply = await service.suggest_reply(
        session,
        organization,
        comment_id,
        get_llm_client(runtime_settings, session=session, organization_id=organization.id),
        actor_user_id=principal.user_id,
        regenerate=regenerate,
    )
    return ReplyRead.model_validate(reply)


@router.get(
    "/comments/{comment_id}/replies",
    response_model=list[ReplyRead],
    summary="Suggestions and sent replies for one comment",
)
async def list_comment_replies(
    comment_id: UUID, organization_id: OrgId, session: Session
) -> list[ReplyRead]:
    rows, _ = await service.list_replies(session, organization_id, comment_id=comment_id)
    return [ReplyRead.model_validate(row) for row in rows]


@router.get("/replies", response_model=Page[ReplyRead], summary="The reply queue")
async def list_replies(
    organization_id: OrgId,
    session: Session,
    reply_status: ReplyStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ReplyRead]:
    rows, total = await service.list_replies(
        session, organization_id, status=reply_status, limit=limit, offset=offset
    )
    return Page(
        items=[ReplyRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/replies/{reply_id}/send",
    response_model=ReplyRead,
    summary="Approve a reply and send it",
    description=(
        "The only route that puts a reply in public. Compliance re-runs here on the exact text being "
        "sent and refuses a failure; the send is audited and marks the comment replied. Accounts start "
        "in dry run, so the flow completes and the final call is skipped until one is switched live."
    ),
)
async def send_reply(
    reply_id: UUID,
    payload: ReplyApprove,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
) -> ReplyRead:
    organization = await _organization(session, organization_id)
    reply = await service.approve_and_send_reply(
        session,
        organization,
        reply_id,
        settings,
        actor_user_id=principal.user_id,
        text=payload.text,
    )
    return ReplyRead.model_validate(reply)


@router.post(
    "/replies/{reply_id}/reject",
    response_model=ReplyRead,
    summary="Discard a suggested reply",
)
async def reject_reply(
    reply_id: UUID,
    payload: ReplyReject,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
) -> ReplyRead:
    reply = await service.reject_reply(
        session,
        organization_id,
        reply_id,
        actor_user_id=principal.user_id,
        notes=payload.notes,
    )
    return ReplyRead.model_validate(reply)
