"""Draft generation: decision → post shape → copy → media → persisted `post_draft`.

Deliberately separable from the decision engine. A human who has already chosen the bottle (Phase 3's
prompt-a-campaign) calls `create_draft` with an explicit product and never touches scoring.

Nothing here approves or publishes anything: drafts land as `status=draft`,
`compliance_status=unchecked`, and the Phase 3 gate decides what happens next.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.modules.calendars.models import Theme
from app.modules.catalog.models import Product
from app.modules.decisioning.service import build_context, run_decision
from app.modules.generation.asset_selection import select_assets
from app.modules.generation.enums import EngagementType, PostType
from app.modules.generation.models import ComplianceStatus, DraftOrigin, DraftStatus, PostDraft
from app.modules.generation.prompts import (
    GenerationContext,
    ProductContext,
    build_system_prompt,
    build_user_content,
    ensure_compliance_strings,
)
from app.modules.integrations.llm import LLMClient, LLMResult
from app.modules.optimization.service import (
    guidance_lines,
    preferred_shape,
    suggested_posting_hour,
)
from app.modules.organizations.models import Organization, OrgSettings

logger = logging.getLogger(__name__)

DEFAULT_AGE_DISCLAIMER = "21+ only."
DEFAULT_RESPONSIBILITY_LINE = "Please drink responsibly."
DEFAULT_PLATFORMS = ["instagram", "facebook"]

#: Weekday fallbacks when a theme has no explicit default. Saturday is the engagement day, and
#: interactive posts are caption-based because native Story stickers cannot be posted via the APIs.
WEEKDAY_ENGAGEMENT_FALLBACK: dict[int, EngagementType] = {
    5: EngagementType.GUESS_PRICE,  # Saturday
}
WEEKDAY_POST_TYPE_FALLBACK: dict[int, PostType] = {
    3: PostType.CAROUSEL,  # Thursday — throwback carousels
    6: PostType.REEL,  # Sunday — cocktail/pairing video
}


@dataclass(slots=True)
class DraftRequest:
    target_date: date
    product_id: uuid.UUID | None = None
    theme_id: uuid.UUID | None = None
    post_type: PostType | None = None
    engagement_type: EngagementType | None = None
    origin: DraftOrigin = DraftOrigin.AUTO
    campaign_id: uuid.UUID | None = None
    automation_key: str | None = None
    operator_brief: str | None = None
    target_platforms: list[str] | None = None


def local_weekday(target_date: date, timezone: str) -> int:
    try:
        zone = ZoneInfo(timezone)
    except Exception:
        zone = ZoneInfo("UTC")
    return datetime.combine(target_date, time(12, 0), tzinfo=zone).weekday()


def decide_post_shape(
    theme: Theme | None,
    weekday: int,
    *,
    post_type_override: PostType | None = None,
    engagement_override: EngagementType | None = None,
    learned_post_type: PostType | None = None,
    learned_engagement: EngagementType | None = None,
) -> tuple[PostType, EngagementType]:
    """Resolution order: explicit request, then theme config, then what has performed, then weekday.

    The placement of the learned preference is the deliberate part. It sits **below** the theme defaults,
    because those are the client's stated strategy and measured engagement does not get to overrule what
    the shop asked for. It sits **above** the weekday fallbacks, because those are our own hardcoded
    guesses and evidence beats a guess (`PHASE-6` task 7).
    """
    post_type = (
        post_type_override
        or (theme.default_post_type if theme and theme.default_post_type else None)
        or learned_post_type
        or WEEKDAY_POST_TYPE_FALLBACK.get(weekday)
        or PostType.SINGLE_IMAGE
    )
    engagement = (
        engagement_override
        or (theme.default_engagement_type if theme and theme.default_engagement_type else None)
        or learned_engagement
        or WEEKDAY_ENGAGEMENT_FALLBACK.get(weekday)
        or EngagementType.NONE
    )
    return post_type, engagement


async def _load_settings(session: AsyncSession, organization_id: uuid.UUID) -> OrgSettings | None:
    return (
        await session.execute(
            select(OrgSettings).where(OrgSettings.organization_id == organization_id)
        )
    ).scalar_one_or_none()


def _compliance_strings(settings_row: OrgSettings | None) -> tuple[str, str, list[str]]:
    raw = settings_row.compliance_strings if settings_row else {}
    age = str(raw.get("age_disclaimer") or DEFAULT_AGE_DISCLAIMER)
    responsibility = str(raw.get("responsibility_line") or DEFAULT_RESPONSIBILITY_LINE)
    required = raw.get("required_hashtags") or []
    hashtags = [str(tag) for tag in required if str(tag).strip()]
    return age, responsibility, hashtags


async def build_generation_context(
    session: AsyncSession,
    organization: Organization,
    *,
    target_date: date,
    product: Product | None,
    theme: Theme | None,
    post_type: PostType,
    engagement_type: EngagementType,
    target_platforms: list[str],
    operator_brief: str | None = None,
) -> GenerationContext:
    settings_row = await _load_settings(session, organization.id)
    age, responsibility, required_hashtags = _compliance_strings(settings_row)
    default_hashtags = [str(tag) for tag in (settings_row.default_hashtags if settings_row else [])]

    scoring_context, _ = await build_context(session, organization, target_date)
    learned, refinement_version = await guidance_lines(session, organization.id)

    product_context = None
    if product is not None:
        product_context = ProductContext(
            name=product.name,
            category=product.category.value,
            subcategory=product.subcategory,
            brand=product.brand,
            region=product.region,
            abv=product.abv,
            size_ml=product.size_ml,
            price=product.price,
            attributes=dict(product.attributes or {}),
        )

    return GenerationContext(
        target_date=target_date,
        post_type=post_type,
        engagement_type=engagement_type,
        product=product_context,
        theme_label=theme.label if theme else None,
        holiday_names=[holiday.name for holiday in scoring_context.holidays[:3]],
        event_titles=[event.title for event in scoring_context.events[:3]],
        target_platforms=target_platforms,
        age_disclaimer=age,
        responsibility_line=responsibility,
        required_hashtags=required_hashtags,
        default_hashtags=default_hashtags,
        store_name=organization.name,
        store_city=organization.city,
        operator_brief=operator_brief,
        # Revealing the price would defeat a guess-the-price post.
        may_mention_price=engagement_type is not EngagementType.GUESS_PRICE,
        learned_guidance=learned,
        prompt_refinement_version=refinement_version,
    )


async def create_draft(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    request: DraftRequest,
) -> PostDraft:
    """Produce one draft. Either it is fully created or nothing is written."""
    weekday = local_weekday(request.target_date, organization.timezone)

    product: Product | None = None
    theme: Theme | None = None
    rationale: str | None = None
    decision_run_id: uuid.UUID | None = None

    if request.product_id is not None:
        product = (
            await session.execute(
                select(Product).where(
                    Product.id == request.product_id,
                    Product.organization_id == organization.id,
                )
            )
        ).scalar_one_or_none()
        if product is None:
            raise NotFoundError("Product not found")
    elif request.origin is DraftOrigin.AUTO:
        run, candidate = await run_decision(session, organization, request.target_date)
        decision_run_id = run.id
        rationale = run.rationale
        if candidate is not None:
            product = (
                await session.execute(select(Product).where(Product.id == candidate.product_id))
            ).scalar_one_or_none()

    if request.theme_id is not None:
        theme = (
            await session.execute(
                select(Theme).where(
                    Theme.id == request.theme_id, Theme.organization_id == organization.id
                )
            )
        ).scalar_one_or_none()
    else:
        theme = (
            await session.execute(
                select(Theme).where(
                    Theme.organization_id == organization.id, Theme.day_of_week == weekday
                )
            )
        ).scalar_one_or_none()

    learned_post_type, learned_engagement = await preferred_shape(session, organization.id)
    post_type, engagement_type = decide_post_shape(
        theme,
        weekday,
        post_type_override=request.post_type,
        engagement_override=request.engagement_type,
        learned_post_type=learned_post_type,
        learned_engagement=learned_engagement,
    )
    platforms = request.target_platforms or list(DEFAULT_PLATFORMS)

    context = await build_generation_context(
        session,
        organization,
        target_date=request.target_date,
        product=product,
        theme=theme,
        post_type=post_type,
        engagement_type=engagement_type,
        target_platforms=platforms,
        operator_brief=request.operator_brief,
    )

    system_prompt = build_system_prompt(context)
    user_content = build_user_content(context)

    # Any failure here raises before anything is added to the session — no half-saved drafts.
    result: LLMResult = await llm.generate_post(system_prompt, user_content)

    caption, first_comment, hashtags = ensure_compliance_strings(
        result.post.caption, result.post.first_comment, result.post.hashtags, context
    )

    selection = await select_assets(
        session,
        organization.id,
        product_id=product.id if product else None,
        post_type=post_type,
    )

    generation_meta: dict[str, Any] = {
        **result.usage.as_dict(),
        "hook": result.post.hook,
        "llm_rationale": result.post.rationale,
        "asset_note": selection.note,
        "engagement_requested": engagement_type.value,
        "engagement_returned": result.post.engagement_type.value,
    }
    if rationale:
        generation_meta["decision_rationale"] = rationale
    if decision_run_id:
        generation_meta["decision_run_id"] = str(decision_run_id)
    if context.prompt_refinement_version:
        # Which learned guidance produced this draft. Without it, "has the copy got better" is a matter
        # of opinion rather than something the approval-without-edits rate can answer per version.
        generation_meta["prompt_refinement_version"] = context.prompt_refinement_version
    if learned_post_type is not None or learned_engagement is not None:
        generation_meta["learned_shape"] = {
            "post_type": learned_post_type.value if learned_post_type else None,
            "engagement_type": learned_engagement.value if learned_engagement else None,
            "applied_post_type": post_type is learned_post_type,
            "applied_engagement": engagement_type is learned_engagement,
        }

    best_hour = await suggested_posting_hour(session, organization.id)
    if best_hour is not None:
        # A suggestion for whoever schedules this, not a decision: nothing here sets a time.
        generation_meta["suggested_posting_hour"] = best_hour

    draft = PostDraft(
        organization_id=organization.id,
        campaign_id=request.campaign_id,
        automation_key=request.automation_key,
        origin=request.origin,
        theme_id=theme.id if theme else None,
        target_date=request.target_date,
        product_id=product.id if product else None,
        post_type=post_type,
        # Trust the requested mechanic over whatever the model echoed back.
        engagement_type=engagement_type,
        caption=caption,
        hashtags=hashtags,
        first_comment=first_comment,
        cta=result.post.cta,
        target_platforms=platforms,
        asset_ids=selection.as_str_ids,
        needs_manual_asset=selection.needs_manual_asset,
        generation_meta=generation_meta,
        status=DraftStatus.DRAFT,
        compliance_status=ComplianceStatus.UNCHECKED,
    )
    session.add(draft)
    await session.commit()
    await session.refresh(draft)

    logger.info(
        "draft_created",
        extra={
            "draft_id": str(draft.id),
            "origin": draft.origin.value,
            "product_sku": product.sku if product else None,
            "post_type": post_type.value,
            "engagement_type": engagement_type.value,
            "needs_manual_asset": draft.needs_manual_asset,
        },
    )
    return draft


async def create_auto_draft(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    target_date: date,
    *,
    post_type: PostType | None = None,
    automation_key: str | None = None,
) -> PostDraft:
    """What the daily job runs: decide, generate, persist."""
    return await create_draft(
        session,
        organization,
        llm,
        DraftRequest(
            target_date=target_date,
            origin=DraftOrigin.AUTO,
            post_type=post_type,
            automation_key=automation_key,
        ),
    )


async def list_drafts(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    status: DraftStatus | None = None,
    target_date: date | None = None,
    campaign_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PostDraft], int]:
    from sqlalchemy import func

    conditions = [PostDraft.organization_id == organization_id]
    if status is not None:
        conditions.append(PostDraft.status == status)
    if target_date is not None:
        conditions.append(PostDraft.target_date == target_date)
    if campaign_id is not None:
        conditions.append(PostDraft.campaign_id == campaign_id)

    total = int(
        (
            await session.execute(select(func.count()).select_from(PostDraft).where(*conditions))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(PostDraft)
                .where(*conditions)
                .order_by(PostDraft.target_date.desc(), PostDraft.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def get_draft(
    session: AsyncSession, organization_id: uuid.UUID, draft_id: uuid.UUID
) -> PostDraft:
    draft = (
        await session.execute(
            select(PostDraft).where(
                PostDraft.id == draft_id, PostDraft.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if draft is None:
        raise NotFoundError("Post draft not found")
    return draft
