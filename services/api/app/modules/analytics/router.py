"""Analytics endpoints.

These are what the **client** dashboard reads, so they are org-scoped like everything else and the
attribution responses carry their own caveats. The redirector is the one public route in the whole
service: it has to work for someone tapping a link in a bio with no session.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.core.errors import ConflictError, ValidationFailedError
from app.core.schemas import Page
from app.modules.analytics import service
from app.modules.analytics.models import CommentIntent, LinkClick, PromoCode, Sentiment
from app.modules.analytics.schemas import (
    CommentRead,
    CommentSummaryResponse,
    CorrelationEntry,
    EngagementPoint,
    LinkClickSummary,
    OverviewResponse,
    PostInsightRead,
    PromoCodeCreate,
    PromoCodeRead,
    PromoSummaryEntry,
    RedemptionImportResult,
    ShortLinkCreate,
    ShortLinkRead,
    ThemePerformance,
)
from app.modules.catalog.router import read_upload
from app.modules.ingestion import csv_utils

router = APIRouter(tags=["analytics"])

Session = Annotated[AsyncSession, Depends(get_session)]

REDEMPTION_COLUMNS = {
    "code": ("code", "promo_code", "promo", "coupon", "discount_code"),
    "order_ref": ("order_ref", "order", "order_id", "transaction_id", "receipt", "ticket"),
}


@router.get("/analytics/overview", response_model=OverviewResponse)
async def get_overview(
    organization_id: OrgId,
    session: Session,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> OverviewResponse:
    return OverviewResponse(**await service.overview(session, organization_id, days=days))


@router.get("/analytics/engagement", response_model=list[EngagementPoint])
async def get_engagement(
    organization_id: OrgId,
    session: Session,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[EngagementPoint]:
    rows = await service.engagement_series(session, organization_id, days=days)
    return [EngagementPoint(**row) for row in rows]


@router.get(
    "/analytics/themes",
    response_model=list[ThemePerformance],
    summary="Average engagement by theme, post type, and engagement type",
    description="`reliable` is false where the sample is too small to read as a trend.",
)
async def get_theme_performance(
    organization_id: OrgId,
    session: Session,
    days: Annotated[int, Query(ge=1, le=365)] = 90,
) -> list[ThemePerformance]:
    rows = await service.theme_performance(session, organization_id, days=days)
    return [ThemePerformance(**row) for row in rows]


@router.get(
    "/posts/{draft_id}/insights",
    response_model=list[PostInsightRead],
    summary="The full measurement history for one post",
    description="A time series, because a post's numbers keep changing as it matures.",
)
async def get_post_insights(
    draft_id: UUID, organization_id: OrgId, session: Session
) -> list[PostInsightRead]:
    rows = await service.post_insight_history(session, organization_id, draft_id)
    return [PostInsightRead.model_validate(row) for row in rows]


# --- Comments ---------------------------------------------------------------


@router.get("/comments", response_model=Page[CommentRead])
async def list_comments(
    organization_id: OrgId,
    session: Session,
    sentiment: Sentiment | None = None,
    intent: CommentIntent | None = None,
    needs_reply: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[CommentRead]:
    comments, total = await service.list_comments(
        session,
        organization_id,
        sentiment=sentiment,
        intent=intent,
        needs_reply=needs_reply,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[CommentRead.model_validate(comment) for comment in comments],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/comments/summary", response_model=CommentSummaryResponse)
async def get_comment_summary(
    organization_id: OrgId,
    session: Session,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> CommentSummaryResponse:
    return CommentSummaryResponse(
        **await service.comment_summary(session, organization_id, days=days)
    )


# --- Attribution ------------------------------------------------------------


@router.get("/attribution/promo", response_model=list[PromoSummaryEntry])
async def get_promo_summary(organization_id: OrgId, session: Session) -> list[PromoSummaryEntry]:
    return [
        PromoSummaryEntry(**entry)
        for entry in await service.promo_summary(session, organization_id)
    ]


@router.post(
    "/attribution/promo",
    response_model=PromoCodeRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a promo code tied to a post or campaign",
)
async def create_promo_code(
    payload: PromoCodeCreate, organization_id: EditorOrgId, session: Session
) -> PromoCodeRead:
    existing = (
        await session.execute(
            select(PromoCode).where(
                PromoCode.organization_id == organization_id,
                func.lower(PromoCode.code) == payload.code.lower(),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(f"The code {payload.code!r} already exists")

    promo = PromoCode(organization_id=organization_id, **payload.model_dump())
    session.add(promo)
    await session.commit()
    await session.refresh(promo)
    return PromoCodeRead.model_validate(promo)


@router.post(
    "/attribution/promo/import-redemptions",
    response_model=RedemptionImportResult,
    summary="Import promo redemptions from a POS export",
    description=(
        "Redemptions arrive per order, which the aggregated sales import cannot carry — so they come "
        "in as their own CSV. Columns: code, order_ref, and optionally redeemed_at and revenue. "
        "Re-importing the same export is safe."
    ),
)
async def import_redemptions(
    organization_id: EditorOrgId,
    session: Session,
    file: Annotated[UploadFile, File()],
) -> RedemptionImportResult:
    raw = await read_upload(file)
    try:
        parsed = csv_utils.parse(raw)
        columns = csv_utils.require_columns(parsed, any_of=REDEMPTION_COLUMNS)
    except ValueError as exc:
        raise ValidationFailedError(str(exc), code="invalid_csv") from exc

    optional = {
        name: next((alias for alias in aliases if alias in parsed.headers), None)
        for name, aliases in {
            "redeemed_at": ("redeemed_at", "date", "timestamp", "sold_at"),
            "revenue": ("revenue", "total", "amount"),
        }.items()
    }

    matched = unknown = duplicates = failed = 0
    errors: list[str] = []

    for record in parsed.rows:
        row = record["__row__"]
        code = csv_utils.get(record, columns["code"])
        order_ref = csv_utils.get(record, columns["order_ref"])
        if not code or not order_ref:
            failed += 1
            errors.append(f"row {row}: code and order_ref are both required")
            continue

        try:
            raw_when = csv_utils.get(record, optional["redeemed_at"])
            redeemed_at = (
                csv_utils.parse_datetime(raw_when, field_name="redeemed_at")
                if raw_when
                else datetime.now(tz=UTC)
            )
            revenue = csv_utils.parse_optional_decimal(
                csv_utils.get(record, optional["revenue"]), field_name="revenue"
            )
        except ValueError as exc:
            failed += 1
            errors.append(f"row {row}: {exc}")
            continue

        result = await service.record_redemption(
            session,
            organization_id,
            code=code,
            order_ref=order_ref,
            redeemed_at=redeemed_at,
            revenue=revenue,
        )
        if result is None:
            # Either the code is not ours, or this order was already counted. Both are expected when
            # the same export is imported twice.
            existing = await session.execute(
                select(PromoCode).where(
                    PromoCode.organization_id == organization_id,
                    func.lower(PromoCode.code) == code.lower(),
                )
            )
            if existing.scalar_one_or_none() is None:
                unknown += 1
            else:
                duplicates += 1
        else:
            matched += 1

    await session.commit()
    return RedemptionImportResult(
        matched=matched,
        unknown_codes=unknown,
        duplicates=duplicates,
        failed=failed,
        errors=errors[:50],
    )


@router.get(
    "/attribution/correlation",
    response_model=list[CorrelationEntry],
    summary="Featured-product sales versus the product's own baseline",
    description=(
        "Correlation, not causation. Every entry carries its caveats, its sample size, and a "
        "confidence that is never higher than 'moderate' — other factors are not controlled for."
    ),
)
async def get_correlation(
    organization_id: OrgId,
    session: Session,
    window_days: Annotated[int, Query(ge=1, le=30)] = 7,
    baseline_days: Annotated[int, Query(ge=7, le=120)] = 28,
) -> list[CorrelationEntry]:
    results = await service.correlation_report(
        session, organization_id, window_days=window_days, baseline_days=baseline_days
    )
    return [CorrelationEntry(**entry) for entry in service.correlation_payload(results)]


# --- Short links ------------------------------------------------------------


@router.post(
    "/attribution/links",
    response_model=ShortLinkRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_link(
    payload: ShortLinkCreate, organization_id: EditorOrgId, session: Session
) -> ShortLinkRead:
    link = await service.create_short_link(
        session,
        organization_id,
        target_url=payload.target_url,
        post_draft_id=payload.post_draft_id,
        campaign_id=payload.campaign_id,
        utm=payload.utm,
    )
    return ShortLinkRead.model_validate(link)


@router.get("/attribution/links", response_model=list[LinkClickSummary])
async def link_click_summary(organization_id: OrgId, session: Session) -> list[LinkClickSummary]:
    rows = (
        await session.execute(
            select(
                LinkClick.short_code,
                func.count(),
                LinkClick.post_draft_id,
                LinkClick.campaign_id,
            )
            .where(LinkClick.organization_id == organization_id)
            .group_by(LinkClick.short_code, LinkClick.post_draft_id, LinkClick.campaign_id)
            .order_by(func.count().desc())
        )
    ).all()
    return [
        LinkClickSummary(
            short_code=row[0], clicks=int(row[1]), post_draft_id=row[2], campaign_id=row[3]
        )
        for row in rows
    ]


# The only unauthenticated route in the service: it is a link in a social bio, tapped by the public.
public_router = APIRouter(tags=["links"])


@public_router.get(
    "/r/{short_code}",
    summary="Short-link redirector",
    description="Logs the click with no visitor identity, then forwards.",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
)
async def follow_link(short_code: str, session: Session) -> Response:
    target = await service.resolve_and_log_click(session, short_code)
    return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)
