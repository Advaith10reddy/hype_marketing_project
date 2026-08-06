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
from app.modules.generation import service as generation_service
from app.modules.integrations.models import PlatformAccount
from app.modules.publishing import service
from app.modules.publishing.models import PublishJobStatus
from app.modules.publishing.schemas import (
    PlatformAccountRead,
    PlatformAccountUpdate,
    PublishJobRead,
    PublishNowRequest,
    PublishNowResponse,
)

router = APIRouter(tags=["publishing"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.post(
    "/post-drafts/{draft_id}/publish-now",
    response_model=PublishNowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create publish jobs for an approved draft",
    description=(
        "Refuses anything not approved and compliant. Jobs are created one per target platform and "
        "dispatched by the scheduler; accounts still in their controlled go-live phase run as dry runs."
    ),
)
async def publish_now(
    draft_id: UUID,
    payload: PublishNowRequest,
    principal: CurrentPrincipal,
    organization_id: EditorOrgId,
    session: Session,
    settings: SettingsDep,
) -> PublishNowResponse:
    draft = await generation_service.get_draft(session, organization_id, draft_id)
    jobs = await service.create_jobs_for_draft(
        session,
        draft,
        settings,
        scheduled_for=payload.scheduled_for,
        actor_user_id=principal.user_id,
    )
    return PublishNowResponse(
        draft_id=draft.id,
        job_ids=[job.id for job in jobs],
        platforms=[job.platform.value for job in jobs],
    )


@router.get("/publish-jobs", response_model=Page[PublishJobRead], summary="The publishing queue")
async def list_jobs(
    organization_id: OrgId,
    session: Session,
    status_filter: Annotated[PublishJobStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[PublishJobRead]:
    jobs, total = await service.list_jobs(
        session, organization_id, status=status_filter, limit=limit, offset=offset
    )
    return Page(
        items=[PublishJobRead.model_validate(job) for job in jobs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/publish-jobs/{job_id}", response_model=PublishJobRead)
async def get_job(job_id: UUID, organization_id: OrgId, session: Session) -> PublishJobRead:
    return PublishJobRead.model_validate(await service.get_job(session, organization_id, job_id))


@router.post(
    "/publish-jobs/{job_id}/retry",
    response_model=PublishJobRead,
    summary="Re-queue a failed or throttled job",
    description="Refuses a job that already published — retrying it would create a duplicate post.",
)
async def retry_job(job_id: UUID, organization_id: EditorOrgId, session: Session) -> PublishJobRead:
    job = await service.get_job(session, organization_id, job_id)
    return PublishJobRead.model_validate(await service.retry_job(session, job))


@router.post("/publish-jobs/{job_id}/cancel", response_model=PublishJobRead)
async def cancel_job(
    job_id: UUID, organization_id: EditorOrgId, session: Session
) -> PublishJobRead:
    job = await service.get_job(session, organization_id, job_id)
    return PublishJobRead.model_validate(await service.cancel_job(session, job))


@router.get(
    "/platform-accounts",
    response_model=list[PlatformAccountRead],
    summary="Connected accounts and their token health",
)
async def list_accounts(organization_id: OrgId, session: Session) -> list[PlatformAccountRead]:
    accounts = (
        (
            await session.execute(
                select(PlatformAccount)
                .where(PlatformAccount.organization_id == organization_id)
                .order_by(PlatformAccount.platform)
            )
        )
        .scalars()
        .all()
    )
    return [PlatformAccountRead.model_validate(account) for account in accounts]


@router.patch(
    "/platform-accounts/{account_id}",
    response_model=PlatformAccountRead,
    summary="Update an account's go-live and capability flags",
    description=(
        "`can_direct_post` should only be enabled once TikTok's Content Posting API audit has passed "
        "for this account. `dry_run=false` is the deliberate go-live switch."
    ),
)
async def update_account(
    account_id: UUID,
    payload: PlatformAccountUpdate,
    organization_id: EditorOrgId,
    session: Session,
) -> PlatformAccountRead:
    account = (
        await session.execute(
            select(PlatformAccount).where(
                PlatformAccount.id == account_id,
                PlatformAccount.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if account is None:
        raise NotFoundError("Platform account not found")

    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(account, key, value)
    await session.commit()
    await session.refresh(account)
    return PlatformAccountRead.model_validate(account)
