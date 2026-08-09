"""Campaigns and prompt-a-campaign.

An operator types "5-post bourbon series for Super Bowl weekend" and gets a set of linked drafts in
the queue. It reuses Phase 2 generation with per-draft product and theme overrides — which is exactly
why decision and generation were kept separable.

Every draft still lands unapproved and compliance-unchecked. A free-text prompt buys convenience, not
a shortcut past the gate.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationFailedError
from app.modules.assets.storage import MediaStorage
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditAction
from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.service import score_catalog
from app.modules.generation.enums import PostType
from app.modules.generation.models import Campaign, CampaignOrigin, CampaignStatus, DraftOrigin
from app.modules.generation.service import DraftRequest, create_draft
from app.modules.integrations.llm import LLMClient, LLMError
from app.modules.integrations.renderer import CreativeRenderer
from app.modules.organizations.models import Organization

logger = logging.getLogger(__name__)

#: A campaign is a series, not a firehose. More than this and a reviewer stops reading properly.
MAX_CAMPAIGN_DRAFTS = 10


@dataclass(slots=True)
class CampaignPrompt:
    name: str
    prompt_text: str
    post_count: int = 3
    starts_on: date | None = None
    ends_on: date | None = None
    #: Bias product selection, e.g. a bourbon series.
    focus_category: ProductCategory | None = None
    #: Operator-selected format override for this prompted series.
    post_type: PostType | None = None
    target_platforms: list[str] | None = None


@dataclass(slots=True)
class CampaignResult:
    campaign: Campaign
    draft_ids: list[uuid.UUID]
    failures: list[str]


async def create_campaign_from_prompt(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    prompt: CampaignPrompt,
    *,
    actor_user_id: uuid.UUID | None = None,
    renderer: CreativeRenderer | None = None,
    storage: MediaStorage | None = None,
    bottle_cutout_dir: str | None = None,
) -> CampaignResult:
    """Turn one free-text brief into a linked series of drafts."""
    if prompt.post_count < 1 or prompt.post_count > MAX_CAMPAIGN_DRAFTS:
        raise ValidationFailedError(
            f"A campaign must contain between 1 and {MAX_CAMPAIGN_DRAFTS} posts",
            code="invalid_post_count",
        )

    starts_on = prompt.starts_on or date.today()
    ends_on = prompt.ends_on or (starts_on + timedelta(days=prompt.post_count - 1))
    if ends_on < starts_on:
        raise ValidationFailedError("The campaign ends before it starts", code="invalid_date_range")

    campaign = Campaign(
        organization_id=organization.id,
        name=prompt.name,
        origin=CampaignOrigin.PROMPTED,
        prompt_text=prompt.prompt_text,
        starts_on=starts_on,
        ends_on=ends_on,
        status=CampaignStatus.DRAFT,
    )
    session.add(campaign)
    await session.flush()

    dates = _spread_dates(starts_on, ends_on, prompt.post_count)
    products = await _pick_products(
        session, organization, dates[0], prompt.focus_category, prompt.post_count
    )

    draft_ids: list[uuid.UUID] = []
    failures: list[str] = []

    for index, target_date in enumerate(dates):
        product = products[index] if index < len(products) else None
        try:
            draft = await create_draft(
                session,
                organization,
                llm,
                DraftRequest(
                    target_date=target_date,
                    product_id=product.id if product else None,
                    origin=DraftOrigin.PROMPTED,
                    campaign_id=campaign.id,
                    post_type=prompt.post_type,
                    operator_brief=_brief_for(prompt, index),
                    target_platforms=prompt.target_platforms,
                ),
                renderer=renderer,
                storage=storage,
                bottle_cutout_dir=bottle_cutout_dir,
            )
            draft_ids.append(draft.id)
        except LLMError as exc:
            # One failed post should not lose the rest of the series.
            failures.append(f"Post {index + 1}: {exc.message}")
            logger.warning(
                "campaign_draft_failed",
                extra={"campaign_id": str(campaign.id), "index": index},
            )

    audit_service.record(
        session,
        organization_id=organization.id,
        action=AuditAction.CAMPAIGN_CREATED,
        actor_user_id=actor_user_id,
        entity_type="campaign",
        entity_id=campaign.id,
        detail={
            "name": campaign.name,
            "requested": prompt.post_count,
            "created": len(draft_ids),
            "prompt": prompt.prompt_text[:500],
            "post_type": prompt.post_type.value if prompt.post_type else None,
        },
    )
    await session.commit()
    await session.refresh(campaign)

    logger.info(
        "campaign_created",
        extra={
            "campaign_id": str(campaign.id),
            "drafts": len(draft_ids),
            "failures": len(failures),
        },
    )
    return CampaignResult(campaign=campaign, draft_ids=draft_ids, failures=failures)


def _brief_for(prompt: CampaignPrompt, index: int) -> str:
    """Each post gets the same brief plus its position, so the series varies instead of repeating."""
    return (
        f"{prompt.prompt_text}\n\n"
        f"This is post {index + 1} of {prompt.post_count} in the series. Give it a distinct angle "
        "from the others rather than restating the same idea."
    )


def _spread_dates(starts_on: date, ends_on: date, count: int) -> list[date]:
    """Distribute posts across the window, evenly, without ever going past the end."""
    if count == 1:
        return [starts_on]

    span = (ends_on - starts_on).days
    if span <= 0:
        return [starts_on] * count

    step = span / (count - 1)
    return [starts_on + timedelta(days=round(step * index)) for index in range(count)]


async def _pick_products(
    session: AsyncSession,
    organization: Organization,
    target_date: date,
    focus_category: ProductCategory | None,
    count: int,
) -> list[Product]:
    """Choose distinct products for the series using the normal scoring engine.

    Distinct matters: a five-post series about the same bottle is not a series.
    """
    result, _, _ = await score_catalog(
        session, organization, target_date, focus_category_override=focus_category
    )

    ordered = result.candidates
    if focus_category is not None:
        preferred = [c for c in ordered if c.category is focus_category]
        ordered = preferred + [c for c in ordered if c.category is not focus_category]

    ids = [candidate.product_id for candidate in ordered[:count]]
    if not ids:
        return []

    rows = (await session.execute(select(Product).where(Product.id.in_(ids)))).scalars().all()
    by_id = {product.id: product for product in rows}
    return [by_id[product_id] for product_id in ids if product_id in by_id]


async def get_campaign(
    session: AsyncSession, organization_id: uuid.UUID, campaign_id: uuid.UUID
) -> Campaign:
    campaign = (
        await session.execute(
            select(Campaign).where(
                Campaign.id == campaign_id, Campaign.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if campaign is None:
        raise NotFoundError("Campaign not found")
    return campaign


async def list_campaigns(
    session: AsyncSession, organization_id: uuid.UUID, *, limit: int = 50, offset: int = 0
) -> tuple[list[Campaign], int]:
    condition = Campaign.organization_id == organization_id
    total = int(
        (
            await session.execute(select(func.count()).select_from(Campaign).where(condition))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(Campaign)
                .where(condition)
                .order_by(Campaign.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total
