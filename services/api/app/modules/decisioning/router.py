from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import OrgId
from app.core.errors import NotFoundError
from app.core.schemas import Page
from app.modules.catalog.models import ProductCategory
from app.modules.decisioning.enums import CampaignGoal
from app.modules.decisioning.models import DecisionRun
from app.modules.decisioning.schemas import (
    CandidateRead,
    DecisionRunRead,
    ScorePreviewResponse,
)
from app.modules.decisioning.scoring import rank_category_opportunities
from app.modules.decisioning.service import load_weights, score_catalog
from app.modules.organizations.models import Organization

router = APIRouter(tags=["decisioning"])

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get(
    "/decision-runs",
    response_model=Page[DecisionRunRead],
    summary="History of 'plan the day' runs",
)
async def list_decision_runs(
    organization_id: OrgId,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[DecisionRunRead]:
    from sqlalchemy import func

    condition = DecisionRun.organization_id == organization_id
    total = int(
        (
            await session.execute(select(func.count()).select_from(DecisionRun).where(condition))
        ).scalar_one()
    )
    runs = (
        (
            await session.execute(
                select(DecisionRun)
                .where(condition)
                .order_by(DecisionRun.run_date.desc(), DecisionRun.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return Page(
        items=[DecisionRunRead.model_validate(run) for run in runs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/decision-runs/{run_id}", response_model=DecisionRunRead)
async def get_decision_run(
    run_id: UUID, organization_id: OrgId, session: Session
) -> DecisionRunRead:
    run = (
        await session.execute(
            select(DecisionRun).where(
                DecisionRun.id == run_id, DecisionRun.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Decision run not found")
    return DecisionRunRead.model_validate(run)


@router.get(
    "/decision-runs/preview/score",
    response_model=ScorePreviewResponse,
    summary="Score the catalogue without saving anything",
    description="For tuning weights: shows the ranking and what each signal contributed.",
)
async def preview_score(
    organization_id: OrgId,
    session: Session,
    target_date: date | None = None,
    category: ProductCategory | None = None,
    campaign_goal: CampaignGoal = CampaignGoal.AUTO,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ScorePreviewResponse:
    organization = (
        await session.execute(select(Organization).where(Organization.id == organization_id))
    ).scalar_one_or_none()
    if organization is None:
        raise NotFoundError("Organization not found")

    from datetime import UTC, datetime

    day = target_date or datetime.now(tz=UTC).date()
    weights = await load_weights(session, organization_id)
    result, context, _ = await score_catalog(
        session,
        organization,
        day,
        weights=weights,
        focus_category_override=category,
        campaign_goal=campaign_goal,
    )
    effective_weights = weights.for_goal(campaign_goal)

    return ScorePreviewResponse(
        target_date=day,
        theme=context.theme_label,
        focus_category=context.focus_category.value if context.focus_category else None,
        weights=effective_weights.as_dict(),
        campaign_goal=campaign_goal.value,
        category_opportunities=[
            opportunity.as_dict() for opportunity in rank_category_opportunities(result)
        ],
        candidates=[
            CandidateRead(
                product_id=candidate.product_id,
                sku=candidate.sku,
                name=candidate.name,
                category=candidate.category.value,
                score=round(candidate.score, 4),
                components={key: round(value, 4) for key, value in candidate.components.items()},
                reasons=list(candidate.reasons),
                confidence=candidate.confidence,
                confidence_score=candidate.confidence_score,
                metrics=candidate.metrics,
            )
            for candidate in result.candidates[:limit]
        ],
        excluded=[exclusion.as_dict() for exclusion in result.excluded[:limit]],
    )
