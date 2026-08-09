"""Approval-queue endpoints.

Every action here is role-checked, compliance-gated, and audited. The gate lives in the service layer
so an HTTP caller cannot route around it.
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
from app.core.errors import NotFoundError, ValidationFailedError
from app.core.schemas import Page
from app.modules.approvals import service
from app.modules.approvals.schemas import (
    ApprovalRead,
    ApproveRequest,
    AuditEntryRead,
    CampaignPromptRequest,
    CampaignPromptResponse,
    ChangesRequest,
    ComplianceCheckResponse,
    DraftEditRequest,
    RegenerateRequest,
    RejectRequest,
    ScheduleIntentRequest,
)
from app.modules.approvals.service import EditPayload
from app.modules.assets.storage import MediaStorage, get_storage
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditAction
from app.modules.catalog.models import ProductCategory
from app.modules.compliance import service as compliance_service
from app.modules.generation import campaigns as campaigns_service
from app.modules.generation import service as generation_service
from app.modules.generation.campaigns import CampaignPrompt
from app.modules.generation.schemas import CampaignRead, PostDraftRead
from app.modules.integrations.configuration import effective_ai_settings
from app.modules.integrations.llm import get_llm_client
from app.modules.integrations.renderer import NullCreativeRenderer, get_creative_renderer
from app.modules.organizations.models import Organization

router = APIRouter(tags=["approvals"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
Storage = Annotated[MediaStorage, Depends(get_storage)]


async def _organization(session: AsyncSession, organization_id: UUID) -> Organization:
    organization = (
        await session.execute(select(Organization).where(Organization.id == organization_id))
    ).scalar_one_or_none()
    if organization is None:
        raise NotFoundError("Organization not found")
    return organization


# --- Compliance -------------------------------------------------------------


@router.post(
    "/post-drafts/{draft_id}/check-compliance",
    response_model=ComplianceCheckResponse,
    summary="Run the compliance checker",
)
async def check_compliance(
    draft_id: UUID, organization_id: OrgId, session: Session
) -> ComplianceCheckResponse:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    report = await compliance_service.run_check(session, draft)
    return ComplianceCheckResponse(
        compliance_status=draft.compliance_status.value, report=report.as_dict()
    )


# --- Review actions ---------------------------------------------------------


@router.post(
    "/post-drafts/{draft_id}/submit",
    response_model=PostDraftRead,
    summary="Move a generated draft into the review queue",
)
async def submit(
    draft_id: UUID, principal: CurrentPrincipal, organization_id: EditorOrgId, session: Session
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(await service.submit_for_review(session, draft, principal))


@router.post(
    "/post-drafts/{draft_id}/approve",
    response_model=PostDraftRead,
    summary="Approve a draft",
    description=(
        "Refuses any draft that does not pass the compliance check or has no cleared media. The gate "
        "is enforced here, server-side — the UI merely reflects it."
    ),
)
async def approve(
    draft_id: UUID,
    payload: ApproveRequest,
    principal: CurrentPrincipal,
    organization_id: OrgId,
    session: Session,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(
        await service.approve(session, draft, principal, scheduled_for=payload.scheduled_for)
    )


@router.post("/post-drafts/{draft_id}/reject", response_model=PostDraftRead)
async def reject(
    draft_id: UUID,
    payload: RejectRequest,
    principal: CurrentPrincipal,
    organization_id: OrgId,
    session: Session,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(
        await service.reject(session, draft, principal, feedback=payload.feedback)
    )


@router.post("/post-drafts/{draft_id}/request-changes", response_model=PostDraftRead)
async def request_changes(
    draft_id: UUID,
    payload: ChangesRequest,
    principal: CurrentPrincipal,
    organization_id: OrgId,
    session: Session,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(
        await service.request_changes(session, draft, principal, feedback=payload.feedback)
    )


@router.patch(
    "/post-drafts/{draft_id}",
    response_model=PostDraftRead,
    summary="Edit a draft inline",
    description="Compliance is re-run automatically on whatever changed.",
)
async def edit_draft(
    draft_id: UUID,
    payload: DraftEditRequest,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    updated = await service.edit(
        session,
        draft,
        principal,
        EditPayload(
            caption=payload.caption,
            hashtags=payload.hashtags,
            first_comment=payload.first_comment,
            cta=payload.cta,
            engagement_type=payload.engagement_type,
            asset_ids=payload.asset_ids,
            target_platforms=payload.target_platforms,
        ),
    )
    return PostDraftRead.model_validate(updated)


@router.post(
    "/post-drafts/{draft_id}/regenerate",
    response_model=PostDraftRead,
    summary="Rewrite the copy using reviewer feedback",
)
async def regenerate(
    draft_id: UUID,
    payload: RegenerateRequest,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    runtime_settings = await effective_ai_settings(session, organization_id, settings)
    updated = await service.regenerate(
        session,
        draft,
        principal,
        get_llm_client(runtime_settings, session=session, organization_id=organization_id),
        feedback=payload.feedback,
    )
    return PostDraftRead.model_validate(updated)


@router.post(
    "/post-drafts/{draft_id}/schedule-intent",
    response_model=PostDraftRead,
    summary="Record when an approved draft should go out",
    description="Publishes nothing. Phase 4 turns this intent into real publish jobs.",
)
async def schedule_intent(
    draft_id: UUID,
    payload: ScheduleIntentRequest,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
) -> PostDraftRead:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(
        await service.set_schedule_intent(
            session, draft, principal, scheduled_for=payload.scheduled_for
        )
    )


@router.get(
    "/post-drafts/{draft_id}/approvals",
    response_model=list[ApprovalRead],
    summary="Every decision taken on this draft",
)
async def list_draft_approvals(
    draft_id: UUID, organization_id: OrgId, session: Session
) -> list[ApprovalRead]:
    approvals = await service.list_approvals(session, organization_id, draft_id)
    return [ApprovalRead.model_validate(approval) for approval in approvals]


# --- Campaigns --------------------------------------------------------------


@router.get("/campaigns", response_model=Page[CampaignRead])
async def list_campaigns(
    organization_id: OrgId,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[CampaignRead]:
    campaigns, total = await campaigns_service.list_campaigns(
        session, organization_id, limit=limit, offset=offset
    )
    return Page(
        items=[CampaignRead.model_validate(campaign) for campaign in campaigns],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/campaigns/{campaign_id}", response_model=CampaignRead)
async def get_campaign(campaign_id: UUID, organization_id: OrgId, session: Session) -> CampaignRead:
    campaign = await campaigns_service.get_campaign(session, organization_id, campaign_id)
    return CampaignRead.model_validate(campaign)


@router.post(
    "/campaigns/prompt",
    response_model=CampaignPromptResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Prompt-a-campaign",
    description=(
        "Free text in, a linked series of drafts out. Every draft still lands unapproved and "
        "compliance-unchecked."
    ),
)
async def prompt_campaign(
    payload: CampaignPromptRequest,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
    storage: Storage,
) -> CampaignPromptResponse:
    organization = await _organization(session, organization_id)
    runtime_settings = await effective_ai_settings(session, organization.id, settings)

    focus_category = None
    if payload.focus_category:
        try:
            focus_category = ProductCategory(payload.focus_category.lower())
        except ValueError as exc:
            valid = ", ".join(category.value for category in ProductCategory)
            raise ValidationFailedError(
                f"Unknown category {payload.focus_category!r}. Valid: {valid}",
                code="invalid_category",
            ) from exc

    candidate_renderer = get_creative_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    renderer = None if isinstance(candidate_renderer, NullCreativeRenderer) else candidate_renderer
    result = await campaigns_service.create_campaign_from_prompt(
        session,
        organization,
        get_llm_client(runtime_settings, session=session, organization_id=organization.id),
        CampaignPrompt(
            name=payload.name,
            prompt_text=payload.prompt_text,
            post_count=payload.post_count,
            starts_on=payload.starts_on,
            ends_on=payload.ends_on,
            focus_category=focus_category,
            post_type=payload.post_type,
            target_platforms=payload.target_platforms,
        ),
        actor_user_id=principal.user_id,
        renderer=renderer,
        storage=storage if renderer is not None else None,
        bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
    )

    return CampaignPromptResponse(
        campaign_id=result.campaign.id,
        name=result.campaign.name,
        draft_ids=result.draft_ids,
        requested=payload.post_count,
        created=len(result.draft_ids),
        failures=result.failures,
    )


# --- Audit ------------------------------------------------------------------


@router.get(
    "/audit-log",
    response_model=Page[AuditEntryRead],
    summary="The regulated-category evidence trail",
)
async def list_audit_log(
    organization_id: OrgId,
    session: Session,
    action: AuditAction | None = None,
    entity_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[AuditEntryRead]:
    entries, total = await audit_service.list_entries(
        session, organization_id, action=action, entity_id=entity_id, limit=limit, offset=offset
    )
    return Page(
        items=[AuditEntryRead.model_validate(entry) for entry in entries],
        total=total,
        limit=limit,
        offset=offset,
    )
