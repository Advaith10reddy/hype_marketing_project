from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.errors import NotFoundError, ValidationFailedError
from app.core.schemas import Page
from app.modules.assets.storage import MediaStorage, get_storage
from app.modules.generation import service
from app.modules.generation.models import DraftOrigin, DraftStatus
from app.modules.generation.schemas import (
    GenerateDraftRequest,
    PostDraftRead,
)
from app.modules.generation.service import DraftRequest
from app.modules.integrations.configuration import effective_ai_settings
from app.modules.integrations.llm import get_llm_client
from app.modules.integrations.recipes import get_recipe_resolver
from app.modules.integrations.renderer import NullCreativeRenderer, get_creative_renderer
from app.modules.integrations.video import NullSocialVideoRenderer, get_video_renderer
from app.modules.organizations.models import Organization

router = APIRouter(prefix="/post-drafts", tags=["generation"])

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


@router.get("", response_model=Page[PostDraftRead], summary="List post drafts")
async def list_drafts(
    organization_id: OrgId,
    session: Session,
    status_filter: Annotated[DraftStatus | None, Query(alias="status")] = None,
    target_date: date | None = None,
    campaign_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[PostDraftRead]:
    drafts, total = await service.list_drafts(
        session,
        organization_id,
        status=status_filter,
        target_date=target_date,
        campaign_id=campaign_id,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[PostDraftRead.model_validate(draft) for draft in drafts],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/generate",
    response_model=PostDraftRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a draft now",
    description=(
        "Runs the decision engine unless a product is supplied, then generates copy and attaches "
        "cleared media. The draft lands unapproved and compliance-unchecked — nothing here can reach "
        "a platform."
    ),
)
async def generate_draft(
    payload: GenerateDraftRequest,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
    storage: Storage,
) -> PostDraftRead:
    organization = await _organization(session, organization_id)
    runtime_settings = await effective_ai_settings(session, organization.id, settings)
    llm = get_llm_client(runtime_settings, session=session, organization_id=organization.id)
    candidate_renderer = get_creative_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    renderer = None if isinstance(candidate_renderer, NullCreativeRenderer) else candidate_renderer
    # Video is opt-in: an org that has not named a model gets the null renderer and no clip,
    # rather than a slow, expensive call it never asked for.
    candidate_video = get_video_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    video_renderer = (
        None if isinstance(candidate_video, NullSocialVideoRenderer) else candidate_video
    )
    recipe_resolver = get_recipe_resolver(runtime_settings)

    draft = await service.create_draft(
        session,
        organization,
        llm,
        DraftRequest(
            target_date=payload.target_date,
            product_id=payload.product_id,
            theme_id=payload.theme_id,
            post_type=payload.post_type,
            engagement_type=payload.engagement_type,
            # A human asked for this one, so it is prompted rather than auto.
            origin=DraftOrigin.PROMPTED if payload.operator_brief else DraftOrigin.AUTO,
            campaign_id=payload.campaign_id,
            operator_brief=payload.operator_brief,
            target_platforms=payload.target_platforms,
            focus_category=payload.focus_category,
            campaign_goal=payload.campaign_goal,
            video_category=payload.video_category,
        ),
        renderer=renderer,
        storage=storage if renderer is not None or video_renderer is not None else None,
        bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
        video_renderer=video_renderer,
        established_year=runtime_settings.store_established_year,
        recipe_resolver=recipe_resolver,
        settings=runtime_settings,
    )
    return PostDraftRead.model_validate(draft)


@router.post(
    "/{draft_id}/generate-artwork",
    response_model=PostDraftRead,
    summary="Generate or retry artwork for an existing draft",
    description=(
        "Runs only the media step. This is used after the selected SKU's missing cutout is supplied; "
        "it does not reselect the product or spend another text-model request."
    ),
)
async def generate_artwork(
    draft_id: UUID,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
    storage: Storage,
) -> PostDraftRead:
    organization = await _organization(session, organization_id)
    runtime_settings = await effective_ai_settings(session, organization.id, settings)
    renderer = get_creative_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    if isinstance(renderer, NullCreativeRenderer):
        raise ValidationFailedError(
            "The selected AI provider does not have a configured image renderer.",
            code="artwork_provider_not_available",
        )
    draft = await service.get_draft(session, organization_id, draft_id)
    updated = await service.generate_artwork_for_draft(
        session,
        organization,
        draft,
        renderer,
        storage,
        bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
        established_year=runtime_settings.store_established_year,
    )
    return PostDraftRead.model_validate(updated)


@router.post(
    "/{draft_id}/generate-video",
    response_model=PostDraftRead,
    summary="Generate or retry the clip for a reel or video draft",
    description=(
        "Runs only the video step. Reels are written without a clip because a video call takes the "
        "better part of a minute, and because an organization may not have had a video model "
        "configured when the draft was created. This fills that gap without spending another "
        "text-model request or reselecting the product."
    ),
)
async def generate_video(
    draft_id: UUID,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
    storage: Storage,
) -> PostDraftRead:
    organization = await _organization(session, organization_id)
    runtime_settings = await effective_ai_settings(session, organization.id, settings)
    video_renderer = get_video_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    # The image renderer, not the video one, is what produces a multi-shot clip: the keyframes are
    # art-directed stills and the cuts are assembled from them.
    renderer = get_creative_renderer(
        runtime_settings, session=session, organization_id=organization.id
    )
    # A missing video model is no longer fatal. Assembly needs no video model at all, so blocking
    # here would refuse the better of the two paths because the worse one is unconfigured.
    if isinstance(video_renderer, NullSocialVideoRenderer) and isinstance(
        renderer, NullCreativeRenderer
    ):
        raise ValidationFailedError(
            "No video model and no image renderer are configured. Set one of OPENAI_VIDEO_MODEL "
            "(for example `sora-2`) or an image provider, and restart the API.",
            code="video_provider_not_available",
        )
    draft = await service.get_draft(session, organization_id, draft_id)
    updated = await service.generate_video_for_draft(
        session,
        organization,
        draft,
        video_renderer,
        storage,
        renderer=renderer,
        bottle_cutout_dir=runtime_settings.local_bottle_cutout_dir,
        established_year=runtime_settings.store_established_year,
        recipe_resolver=get_recipe_resolver(runtime_settings),
        settings=runtime_settings,
    )
    return PostDraftRead.model_validate(updated)


@router.get("/{draft_id}", response_model=PostDraftRead)
async def get_draft(draft_id: UUID, organization_id: OrgId, session: Session) -> PostDraftRead:
    draft = await service.get_draft(session, organization_id, draft_id)
    return PostDraftRead.model_validate(draft)
