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

from app.core.errors import ExternalServiceError, NotFoundError, ValidationFailedError
from app.modules.assets import service as assets_service
from app.modules.assets.models import AssetSource, RightsStatus
from app.modules.assets.storage import MediaStorage
from app.modules.calendars.models import EventSafetyStatus, LocalEvent, Theme
from app.modules.catalog.models import Product, ProductCategory
from app.modules.compliance.sanitizer import sanitize_copy
from app.modules.decisioning.enums import CampaignGoal
from app.modules.decisioning.service import build_context, run_decision
from app.modules.generation.asset_selection import AssetSelection, select_assets
from app.modules.generation.cutouts import (
    available_cutout_identifiers,
    find_bottle_cutout,
    product_has_cutout,
    product_identifiers,
)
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
from app.modules.integrations.renderer import CreativeRenderer, RenderRequest
from app.modules.integrations.video import SocialVideoRenderer, VideoRequest
from app.modules.optimization.service import (
    guidance_lines,
    preferred_shape,
    suggested_posting_hour,
)
from app.modules.organizations.models import Organization, OrgSettings

logger = logging.getLogger(__name__)

# Temporary local-evaluation policy: score only products for which this machine can produce finished
# image artwork. Set this to False when the cutout library is no longer a selection prerequisite.
REQUIRE_LOCAL_CUTOUT_FOR_AUTO_IMAGE_POSTS = True

DEFAULT_AGE_DISCLAIMER = "21+ only."
DEFAULT_RESPONSIBILITY_LINE = "Please drink responsibly."
DEFAULT_PLATFORMS = ["instagram", "facebook"]

POSTER_FACT_ATTRIBUTE_LABELS: tuple[tuple[str, str], ...] = (
    ("tasting_notes", "Tasting Notes"),
    ("tasting_note", "Tasting Note"),
    ("age_statement", "Age Statement"),
    ("age", "Age"),
    ("origin", "Origin"),
    ("provenance", "Provenance"),
    ("cask", "Cask"),
    ("barrel", "Barrel"),
    ("awards", "Awards"),
    ("award", "Award"),
    ("vintage", "Vintage"),
    ("style", "Style"),
    ("pairing", "Pairing"),
    ("pairings", "Pairings"),
)
STATE_DISPLAY_NAMES = {"MA": "Massachusetts"}

#: Weekday fallbacks when a theme has no explicit default. Saturday is the engagement day, and
#: interactive posts are caption-based because native Story stickers cannot be posted via the APIs.
WEEKDAY_ENGAGEMENT_FALLBACK: dict[int, EngagementType] = {
    5: EngagementType.GUESS_PRICE,  # Saturday
}
WEEKDAY_POST_TYPE_FALLBACK: dict[int, PostType] = {
    3: PostType.CAROUSEL,  # Thursday — throwback carousels
    6: PostType.REEL,  # Sunday — cocktail/pairing video
}


def _poster_product_facts(product: Product) -> list[str]:
    """Build short, display-safe facts exclusively from catalog fields supplied by the retailer."""
    facts: list[str] = []
    category = product.category.value.replace("_", " ").strip()
    non_marketing_categories = {"non alcoholic", "unclassified"}
    if category not in non_marketing_categories:
        # The poster uses the stable marketing family (Whiskey), while the caption model still gets
        # the exact source subcategory (Bourbon, Single Malt Scotch, and so on) as reference data.
        facts.append(category.title())

    attributes = product.attributes or {}
    used_values: set[str] = set()
    for key, label in POSTER_FACT_ATTRIBUTE_LABELS:
        raw = attributes.get(key)
        if raw is None:
            continue
        if isinstance(raw, list):
            value = ", ".join(str(item) for item in raw[:3])
        elif isinstance(raw, (str, int, float)):
            value = str(raw)
        else:
            continue
        value = " ".join(value.split()).strip(" .")[:72]
        if not value or value.casefold() in used_values:
            continue
        facts.append(f"{label}: {value}")
        used_values.add(value.casefold())

    if product.region:
        facts.append(f"Region: {' '.join(product.region.split())[:64]}")

    specifications: list[str] = []
    if product.abv is not None:
        abv = format(product.abv, "f").rstrip("0").rstrip(".")
        specifications.append(f"{abv}% ABV")
    if product.size_ml is not None:
        specifications.append(f"{product.size_ml} ML")
    if specifications:
        facts.append(" • ".join(specifications))

    return facts[:8]


def _poster_spec_line(product: Product) -> str:
    """The small specification line under the product name — "Wine • 750 ML".

    Category and volume only. Nothing here may become a claim, and nothing here may become a price.
    """
    parts: list[str] = []
    category = product.category.value.replace("_", " ").strip()
    if category not in {"non alcoholic", "unclassified"}:
        parts.append(category.title())
    if product.size_ml is not None:
        parts.append(f"{product.size_ml} ML")
    return " • ".join(parts)


def _store_plaque(store_name: str, established_year: str | None) -> str:
    """The store's branding, as it will be etched onto a physical asset inside the scene."""
    name = " ".join((store_name or "").split()).upper()
    if not name:
        return ""
    year = " ".join((established_year or "").split())
    return f"{name} EST. {year}" if year else name


def _store_location(city: str | None, state: str | None) -> str:
    city_label = " ".join((city or "Westford").split())
    raw_state = " ".join((state or "Massachusetts").split())
    state_label = STATE_DISPLAY_NAMES.get(raw_state.upper(), raw_state)
    return f"{city_label}, {state_label}"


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
    focus_category: ProductCategory | None = None
    campaign_goal: CampaignGoal = CampaignGoal.AUTO
    event_id: uuid.UUID | None = None
    excluded_product_ids: tuple[uuid.UUID, ...] = ()
    event_category_usage: dict[ProductCategory, int] | None = None
    event_category_history: tuple[ProductCategory, ...] = ()
    minimum_event_candidates: int = 1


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
    campaign_goal: CampaignGoal = CampaignGoal.AUTO,
    event_override: LocalEvent | None = None,
) -> GenerationContext:
    settings_row = await _load_settings(session, organization.id)
    age, responsibility, required_hashtags = _compliance_strings(settings_row)
    default_hashtags = [str(tag) for tag in (settings_row.default_hashtags if settings_row else [])]

    scoring_context, _ = await build_context(
        session, organization, target_date, event_override=event_override
    )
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
        commercial_goal=campaign_goal.value,
        age_disclaimer=age,
        responsibility_line=responsibility,
        required_hashtags=required_hashtags,
        default_hashtags=default_hashtags,
        store_name=organization.name,
        store_city=organization.city,
        store_state=organization.state,
        operator_brief=operator_brief,
        # Revealing the price would defeat a guess-the-price post.
        may_mention_price=engagement_type is not EngagementType.GUESS_PRICE,
        learned_guidance=learned,
        prompt_refinement_version=refinement_version,
    )


async def _render_local_social_creative(
    session: AsyncSession,
    organization: Organization,
    renderer: CreativeRenderer,
    storage: MediaStorage,
    *,
    bottle_cutout_dir: str,
    product: Product,
    context: GenerationContext,
    headline: str | None,
    cta: str | None,
    established_year: str = "",
) -> tuple[AssetSelection | None, dict[str, Any]]:
    """Render an ordered, reviewable creative set from the exact stock-code cutout.

    The result is deliberately ``unverified``. It can be previewed immediately, but the existing
    compliance gate still requires a reviewer to clear it before approval or publishing.
    """
    cutout = find_bottle_cutout(bottle_cutout_dir, product)
    if cutout is None:
        return None, {
            "provider": renderer.name,
            "status": "cutout_not_found",
            "sku": product.sku,
            "identifiers_checked": product_identifiers(product),
            "expected_filename": f"{product.sku}.png",
            "message": (
                "The commercially selected product has no cutout yet. Add an image named with its SKU; "
                "the engine did not substitute a weaker product."
            ),
        }

    import anyio

    cutout_bytes = await anyio.to_thread.run_sync(cutout.path.read_bytes)
    disclaimer = f"{context.age_disclaimer} {context.responsibility_line}".strip()
    recent_creatives = await _recent_creative_signatures(session, organization.id)
    try:
        rendered_set = await renderer.render_set(
            RenderRequest(
                template_id="premium-product-feature-v1",
                product_image_url=None,
                product_image_bytes=cutout_bytes,
                product_image_content_type=cutout.content_type,
                product_name=product.name,
                # The poster carries an availability treatment, never a price. A shelf price burned
                # into the creative is the same Meta problem as one in the caption, and it is worse:
                # a reviewer can edit a caption, but the number is baked into the pixels.
                price=(
                    "GUESS THE PRICE" if not context.may_mention_price else "AVAILABLE IN STORE"
                ),
                theme_label=context.theme_label,
                disclaimer=disclaimer,
                headline=headline,
                cta=cta,
                store_name=context.store_name,
                extra={
                    "category": product.category.value,
                    "subcategory": product.subcategory,
                    "brand": product.brand,
                    # The two text slots the integrated renderer puts into the scene as physical
                    # objects. Built from catalogue data so every bottle gets its own, rather than
                    # one product's wording being baked in for all of them.
                    "spec_line": _poster_spec_line(product),
                    "store_plaque": _store_plaque(organization.name, established_year),
                    "region": product.region,
                    "abv": str(product.abv) if product.abv is not None else None,
                    "size_ml": product.size_ml,
                    "verified_product_facts": _poster_product_facts(product),
                    "holiday_names": context.holiday_names,
                    "event_titles": context.event_titles,
                    "target_platforms": context.target_platforms,
                    "target_date": context.target_date.isoformat(),
                    "post_type": context.post_type.value,
                    "engagement_type": context.engagement_type.value,
                    "campaign_goal": context.commercial_goal,
                    "store_city": context.store_city,
                    "store_state": context.store_state,
                    "store_location": _store_location(context.store_city, context.store_state),
                    "recent_creatives": recent_creatives,
                },
            )
        )
    except Exception as exc:
        logger.exception(
            "social_creative_render_failed",
            extra={"product_id": str(product.id), "provider": renderer.name},
        )
        return None, {
            "provider": renderer.name,
            "status": "failed",
            "error": str(exc)[:300] or type(exc).__name__,
            "cutout_identifier": cutout.identifier,
        }

    if not rendered_set:
        return None, {
            "provider": renderer.name,
            "status": "failed",
            "error": "The renderer returned no creative frames",
            "cutout_identifier": cutout.identifier,
        }

    assets = []
    slide_meta: list[dict[str, Any]] = []
    for index, rendered in enumerate(rendered_set, start=1):
        archetype = str((rendered.metadata.get("direction") or {}).get("archetype") or "directed")
        asset = await assets_service.upload_asset(
            session,
            storage,
            organization_id=organization.id,
            data=rendered.image_bytes,
            filename=(f"social-{product.sku}-{context.target_date.isoformat()}-{index:02d}.png"),
            content_type=rendered.content_type,
            source=AssetSource.AI_GENERATED,
            rights_status=RightsStatus.UNVERIFIED,
            product_id=product.id,
            tags=[
                "generated-social-post",
                f"provider:{renderer.name}",
                f"cutout:{cutout.identifier}",
                f"slide:{index}",
                f"archetype:{archetype}",
            ],
            notes=(
                f"Generated with {renderer.name} from local cutout {cutout.path.name}. "
                "Review the artwork and clear its rights before publishing."
            ),
            commit=False,
        )
        assets.append(asset)
        slide_meta.append(
            {
                "asset_id": str(asset.id),
                "index": index,
                "beat": rendered.metadata.get("beat"),
                "generation_mode": rendered.metadata.get("generation_mode"),
                "width": rendered.width,
                "height": rendered.height,
            }
        )
    first_rendered = rendered_set[0]
    first_asset = assets[0]
    return (
        AssetSelection(
            asset_ids=[asset.id for asset in assets],
            needs_manual_asset=True,
            note="Generated artwork is ready for review; clear every frame before approval.",
        ),
        {
            "provider": renderer.name,
            "status": "generated_unverified",
            "asset_id": str(first_asset.id),
            "asset_ids": [str(asset.id) for asset in assets],
            "cutout_identifier": cutout.identifier,
            "cutout_filename": cutout.path.name,
            "width": first_rendered.width,
            "height": first_rendered.height,
            "render_mode": first_rendered.metadata.get("generation_mode"),
            "direction": first_rendered.metadata.get("direction"),
            "director_fallback": first_rendered.metadata.get("director_fallback"),
            "slides": slide_meta,
        },
    )


async def _render_social_video(
    session: AsyncSession,
    organization: Organization,
    video_renderer: SocialVideoRenderer,
    storage: MediaStorage,
    *,
    product: Product,
    context: GenerationContext,
    direction: dict[str, Any] | None,
) -> tuple[AssetSelection | None, dict[str, Any]]:
    """Produce the clip for a reel or video draft.

    Reels were previously planned and never produced: the shape selector picks `reel` for Sundays,
    the still path explicitly skips that post type, and the draft then arrived with no media and
    stalled at the compliance gate's asset check with nothing for the operator to do about it.

    The clip inherits the still's art direction where one exists, so a reel and its companion poster
    read as one campaign rather than two unrelated ideas about the same bottle. Like every generated
    asset it lands `unverified`: producing a video does not approve one.
    """
    palette = direction.get("palette") if direction else None
    request = VideoRequest(
        product_name=product.name,
        category=product.category.value,
        concept_title=str((direction or {}).get("concept_title") or "") or None,
        visual_story=str((direction or {}).get("visual_story") or "") or None,
        mood=str((direction or {}).get("mood") or "") or None,
        lighting=str((direction or {}).get("lighting") or "") or None,
        environment=str((direction or {}).get("environment") or "") or None,
        palette=[str(colour) for colour in palette] if isinstance(palette, list) else [],
        theme_label=context.theme_label,
        holiday_names=context.holiday_names,
        store_name=context.store_name,
    )

    try:
        rendered = await video_renderer.render(request)
    except Exception as exc:
        # A failed clip must not lose the draft. The copy is still worth reviewing, and the operator
        # can attach media by hand — so this reports and returns rather than raising.
        logger.exception(
            "social_video_render_failed",
            extra={"product_id": str(product.id), "provider": video_renderer.name},
        )
        return None, {
            "provider": video_renderer.name,
            "status": "failed",
            "error": str(exc)[:300] or type(exc).__name__,
        }

    asset = await assets_service.upload_asset(
        session,
        storage,
        organization_id=organization.id,
        data=rendered.data,
        filename=f"social-{product.sku}-{context.target_date.isoformat()}.mp4",
        content_type=rendered.content_type,
        source=AssetSource.AI_GENERATED,
        rights_status=RightsStatus.UNVERIFIED,
        product_id=product.id,
        tags=[
            "generated-social-video",
            f"provider:{video_renderer.name}",
            f"model:{rendered.model}",
        ],
        notes=(
            f"Generated with {rendered.model}. Watch it end to end and clear its rights before "
            "publishing — a video cannot be edited after the fact the way a caption can."
        ),
        commit=False,
    )

    return (
        AssetSelection(
            asset_ids=[asset.id],
            needs_manual_asset=True,
            note="Generated video is ready for review; watch it before clearing it.",
        ),
        {
            "provider": video_renderer.name,
            "status": "generated_unverified",
            "asset_id": str(asset.id),
            "model": rendered.model,
            "seconds": rendered.seconds,
            "size": rendered.size,
            "external_id": rendered.external_id,
            "prompt": rendered.prompt,
        },
    )


async def _recent_creative_signatures(
    session: AsyncSession, organization_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Small diversity memory supplied to the creative director and deterministic fallback."""
    drafts = list(
        (
            await session.scalars(
                select(PostDraft)
                .where(PostDraft.organization_id == organization_id)
                .order_by(PostDraft.created_at.desc())
                .limit(12)
            )
        ).all()
    )
    signatures: list[dict[str, Any]] = []
    for draft in drafts:
        creative = (draft.generation_meta or {}).get("creative")
        direction = creative.get("direction") if isinstance(creative, dict) else None
        if not isinstance(direction, dict):
            continue
        signatures.append(
            {
                key: direction.get(key)
                for key in ("concept_title", "archetype", "composition", "palette")
            }
        )
    return signatures


async def _products_with_local_cutouts(
    session: AsyncSession,
    organization_id: uuid.UUID,
    bottle_cutout_dir: str,
) -> set[uuid.UUID]:
    """Find active products whose SKU or stock-code alias has a supported local image."""
    available = available_cutout_identifiers(bottle_cutout_dir)
    if not available:
        return set()
    products = list(
        (
            await session.execute(
                select(Product).where(
                    Product.organization_id == organization_id,
                    Product.active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    return {product.id for product in products if product_has_cutout(product, available)}


async def create_draft(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    request: DraftRequest,
    *,
    renderer: CreativeRenderer | None = None,
    storage: MediaStorage | None = None,
    bottle_cutout_dir: str | None = None,
    video_renderer: SocialVideoRenderer | None = None,
    established_year: str = "",
) -> PostDraft:
    """Produce one draft. Either it is fully created or nothing is written."""
    weekday = local_weekday(request.target_date, organization.timezone)

    product: Product | None = None
    theme: Theme | None = None
    rationale: str | None = None
    decision_run_id: uuid.UUID | None = None
    decision_summary: dict[str, Any] | None = None
    event_override: LocalEvent | None = None

    if request.event_id is not None:
        event_override = (
            await session.execute(
                select(LocalEvent).where(
                    LocalEvent.id == request.event_id,
                    LocalEvent.organization_id == organization.id,
                    LocalEvent.active.is_(True),
                    LocalEvent.marketing_eligible.is_(True),
                    LocalEvent.safety_status == EventSafetyStatus.APPROVED,
                )
            )
        ).scalar_one_or_none()
        if event_override is None:
            raise ValidationFailedError(
                "The event is not active, safety-approved, and marketing-eligible.",
                code="event_not_marketing_eligible",
            )

    if event_override is not None:
        # Event copy must not inherit a conflicting weekday promise (for example, tequila wording on
        # a beer watch-party post). The event itself is the creative theme for this slot.
        theme = None
    elif request.theme_id is not None:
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
        eligible_product_ids: set[uuid.UUID] | None = None
        cutout_filter_applied = (
            REQUIRE_LOCAL_CUTOUT_FOR_AUTO_IMAGE_POSTS
            and renderer is not None
            and bool(bottle_cutout_dir)
            and post_type not in {PostType.REEL, PostType.VIDEO}
        )
        if cutout_filter_applied:
            eligible_product_ids = await _products_with_local_cutouts(
                session,
                organization.id,
                bottle_cutout_dir or "",
            )
        run, candidate = await run_decision(
            session,
            organization,
            request.target_date,
            eligible_product_ids=eligible_product_ids,
            focus_category_override=request.focus_category,
            excluded_product_ids=request.excluded_product_ids,
            event_override=event_override,
            event_category_usage=request.event_category_usage,
            event_category_history=request.event_category_history,
            minimum_candidates=request.minimum_event_candidates,
            campaign_goal=request.campaign_goal,
        )
        if cutout_filter_applied:
            run.candidates = {
                **dict(run.candidates or {}),
                "media_eligibility_filter": {
                    "mode": "local_cutout_required",
                    "matched_products": len(eligible_product_ids or ()),
                },
            }
        decision_run_id = run.id
        rationale = run.rationale
        decision_payload = dict(run.candidates or {})
        ranked_candidates = list(decision_payload.get("candidates", []))
        if candidate is not None:
            selected_id = str(candidate.product_id)
            ranked_candidates.sort(
                key=lambda item: 0 if str(item.get("product_id")) == selected_id else 1
            )
        decision_summary = {
            "campaign_goal": decision_payload.get("campaign_goal"),
            "requested_category": decision_payload.get("requested_category"),
            "selected_category": decision_payload.get("selected_category"),
            "category_selection_mode": decision_payload.get("category_selection_mode"),
            "category_opportunities": decision_payload.get("category_opportunities", [])[:5],
            "alternatives": ranked_candidates[:3],
            "confidence": decision_payload.get("decision_confidence", "low"),
            "confidence_score": decision_payload.get("decision_confidence_score", 0.0),
        }
        if candidate is not None:
            product = (
                await session.execute(select(Product).where(Product.id == candidate.product_id))
            ).scalar_one_or_none()

        elif cutout_filter_applied:
            category_text = (
                f" in {request.focus_category.value}" if request.focus_category is not None else ""
            )
            raise ValidationFailedError(
                "No eligible in-stock product"
                f"{category_text} has a matching SKU image in the configured cutout folder.",
                code="no_image_ready_product",
            )

        elif request.focus_category is not None:
            raise ValidationFailedError(
                f"No eligible in-stock product was found in {request.focus_category.value}.",
                code="no_eligible_product_in_category",
            )

        elif event_override is not None:
            raise ValidationFailedError(
                run.rationale,
                code="no_eligible_event_product",
            )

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
        campaign_goal=request.campaign_goal,
        event_override=event_override,
    )

    system_prompt = build_system_prompt(context)
    user_content = build_user_content(context)

    # Any failure here raises before anything is added to the session — no half-saved drafts.
    result: LLMResult = await llm.generate_post(system_prompt, user_content)

    # Brand awareness, not direct sales: strip any price or transactional CTA the model produced
    # despite the prompt rules, *before* the required strings are appended. Doing it in this order
    # means the sanitiser can never eat the age/responsibility footer it is about to add.
    sanitized = sanitize_copy(
        caption=result.post.caption,
        first_comment=result.post.first_comment,
        cta=result.post.cta,
        store_name=organization.name,
    )

    caption, first_comment, hashtags = ensure_compliance_strings(
        sanitized.caption, sanitized.first_comment, result.post.hashtags, context
    )

    selection = await select_assets(
        session,
        organization.id,
        product_id=product.id if product else None,
        post_type=post_type,
    )

    creative_meta: dict[str, Any] | None = None
    if (
        renderer is not None
        and storage is not None
        and bottle_cutout_dir
        and product is not None
        and post_type not in {PostType.REEL, PostType.VIDEO}
    ):
        generated_selection, creative_meta = await _render_local_social_creative(
            session,
            organization,
            renderer,
            storage,
            bottle_cutout_dir=bottle_cutout_dir,
            product=product,
            context=context,
            headline=result.post.hook,
            cta=sanitized.cta,
            established_year=established_year,
        )
        if generated_selection is not None:
            selection = generated_selection
        elif not selection.needs_manual_asset and creative_meta.get("status") == "cutout_not_found":
            creative_meta = {
                **creative_meta,
                "status": "using_cleared_library_asset",
                "message": "No local cutout was found; an existing cleared product asset was used.",
            }

    # Reels and vertical video take the clip path instead. Without this branch the shape selector
    # could choose `reel` and the draft would arrive with nothing attached, blocked by the asset
    # check with no way for the operator to unblock it short of finding media themselves.
    video_meta: dict[str, Any] | None = None
    if (
        video_renderer is not None
        and storage is not None
        and product is not None
        and post_type in {PostType.REEL, PostType.VIDEO}
    ):
        video_selection, video_meta = await _render_social_video(
            session,
            organization,
            video_renderer,
            storage,
            product=product,
            context=context,
            # Reuse the still's direction when this draft also produced one, so the clip and the
            # poster are visibly the same campaign.
            direction=(creative_meta or {}).get("direction"),
        )
        if video_selection is not None:
            selection = video_selection

    generation_meta: dict[str, Any] = {
        **result.usage.as_dict(),
        "hook": result.post.hook,
        "llm_rationale": result.post.rationale,
        "asset_note": selection.note,
        "engagement_requested": engagement_type.value,
        "engagement_returned": result.post.engagement_type.value,
        "campaign_goal": request.campaign_goal.value,
    }
    if sanitized.changed:
        # The reviewer should see that the copy was altered and why — a silent rewrite of a
        # regulated-category post is exactly the kind of thing that has to stay auditable.
        generation_meta["compliance_sanitizer"] = sanitized.removals
    if rationale:
        generation_meta["decision_rationale"] = rationale
    if decision_run_id:
        generation_meta["decision_run_id"] = str(decision_run_id)
    if event_override is not None:
        generation_meta["event"] = {
            "id": str(event_override.id),
            "title": event_override.title,
            "starts_at": event_override.starts_at.isoformat(),
            "relevance": event_override.relevance,
        }
    if decision_summary is not None:
        generation_meta["decision"] = decision_summary
    if creative_meta is not None:
        generation_meta["creative"] = creative_meta
    if video_meta is not None:
        generation_meta["video"] = video_meta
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
        cta=sanitized.cta,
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


async def generate_artwork_for_draft(
    session: AsyncSession,
    organization: Organization,
    draft: PostDraft,
    renderer: CreativeRenderer,
    storage: MediaStorage,
    *,
    bottle_cutout_dir: str | None,
    established_year: str = "",
) -> PostDraft:
    """Retry only the media step after a missing SKU cutout has been supplied."""
    if draft.product_id is None:
        raise ValidationFailedError(
            "This draft has no selected product to render.", code="draft_has_no_product"
        )
    if draft.post_type in {PostType.REEL, PostType.VIDEO}:
        raise ValidationFailedError(
            "Reels and videos require video media rather than a bottle-image render.",
            code="video_media_required",
        )
    product = (
        await session.execute(
            select(Product).where(
                Product.id == draft.product_id,
                Product.organization_id == organization.id,
            )
        )
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError("Product not found")

    theme = None
    if draft.theme_id is not None:
        theme = (
            await session.execute(
                select(Theme).where(
                    Theme.id == draft.theme_id,
                    Theme.organization_id == organization.id,
                )
            )
        ).scalar_one_or_none()

    raw_goal = str((draft.generation_meta or {}).get("campaign_goal") or CampaignGoal.AUTO.value)
    try:
        campaign_goal = CampaignGoal(raw_goal)
    except ValueError:
        campaign_goal = CampaignGoal.AUTO
    context = await build_generation_context(
        session,
        organization,
        target_date=draft.target_date,
        product=product,
        theme=theme,
        post_type=draft.post_type,
        engagement_type=draft.engagement_type,
        target_platforms=[str(value) for value in draft.target_platforms],
        campaign_goal=campaign_goal,
    )
    headline = (
        str((draft.generation_meta or {}).get("hook") or "").strip()
        or draft.caption.splitlines()[0]
    )
    selection, creative_meta = await _render_local_social_creative(
        session,
        organization,
        renderer,
        storage,
        bottle_cutout_dir=bottle_cutout_dir or "",
        product=product,
        context=context,
        headline=headline,
        cta=draft.cta,
        established_year=established_year,
    )
    if selection is None:
        draft.generation_meta = {**dict(draft.generation_meta or {}), "creative": creative_meta}
        await session.commit()
        raise ValidationFailedError(
            f"No cutout image was found for SKU {product.sku!r}. Add {product.sku}.png and retry.",
            code="product_cutout_not_found",
        )

    draft.asset_ids = selection.as_str_ids
    draft.needs_manual_asset = selection.needs_manual_asset
    draft.generation_meta = {
        **dict(draft.generation_meta or {}),
        "asset_note": selection.note,
        "creative": creative_meta,
    }
    draft.compliance_status = ComplianceStatus.UNCHECKED
    draft.compliance_report = {}
    await session.commit()
    await session.refresh(draft)
    return draft


async def generate_video_for_draft(
    session: AsyncSession,
    organization: Organization,
    draft: PostDraft,
    video_renderer: SocialVideoRenderer,
    storage: MediaStorage,
) -> PostDraft:
    """Produce (or re-produce) the clip for an existing reel or video draft.

    The counterpart to `generate_artwork_for_draft`, and the reason it exists is the same: media is
    the step most likely to be unavailable when the draft is first written. Video adds two reasons of
    its own — the org may not have had a model configured yet, and a Sora call takes the better part
    of a minute, which is far too long to hold the draft-creation request open on a reel day.

    Without this, a reel generated while video was switched off could never be filled in. It would
    sit in the queue with no media, blocked by the compliance asset check, and the only way out would
    be to throw the copy away and generate the whole draft again.
    """
    if draft.post_type not in {PostType.REEL, PostType.VIDEO}:
        raise ValidationFailedError(
            "Only reels and video posts take a generated clip. Use generate-artwork for stills.",
            code="draft_is_not_video",
        )
    if draft.product_id is None:
        raise ValidationFailedError(
            "This draft has no selected product to film.", code="draft_has_no_product"
        )

    product = (
        await session.execute(
            select(Product).where(
                Product.id == draft.product_id,
                Product.organization_id == organization.id,
            )
        )
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError("Product not found")

    theme = None
    if draft.theme_id is not None:
        theme = (
            await session.execute(
                select(Theme).where(
                    Theme.id == draft.theme_id,
                    Theme.organization_id == organization.id,
                )
            )
        ).scalar_one_or_none()

    raw_goal = str((draft.generation_meta or {}).get("campaign_goal") or CampaignGoal.AUTO.value)
    try:
        campaign_goal = CampaignGoal(raw_goal)
    except ValueError:
        campaign_goal = CampaignGoal.AUTO

    context = await build_generation_context(
        session,
        organization,
        target_date=draft.target_date,
        product=product,
        theme=theme,
        post_type=draft.post_type,
        engagement_type=draft.engagement_type,
        target_platforms=[str(value) for value in draft.target_platforms],
        campaign_goal=campaign_goal,
    )

    existing_meta = dict(draft.generation_meta or {})
    selection, video_meta = await _render_social_video(
        session,
        organization,
        video_renderer,
        storage,
        product=product,
        context=context,
        # Reuse the art direction if this draft ever produced a still, so the clip matches it.
        direction=(existing_meta.get("creative") or {}).get("direction"),
    )

    if selection is None:
        # Record why, then fail loudly. Returning a draft that silently still has no media is how an
        # operator ends up clicking the same button four times.
        draft.generation_meta = {**existing_meta, "video": video_meta}
        await session.commit()
        raise ExternalServiceError(
            f"The video could not be generated: {video_meta.get('error', 'unknown error')}",
            code="video_generation_failed",
        )

    draft.asset_ids = selection.as_str_ids
    draft.needs_manual_asset = selection.needs_manual_asset
    draft.generation_meta = {
        **existing_meta,
        "asset_note": selection.note,
        "video": video_meta,
    }
    # New media means the previous verdict describes copy that no longer matches what will publish.
    draft.compliance_status = ComplianceStatus.UNCHECKED
    draft.compliance_report = {}
    await session.commit()
    await session.refresh(draft)
    return draft


async def create_auto_draft(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    target_date: date,
    *,
    post_type: PostType | None = None,
    automation_key: str | None = None,
    renderer: CreativeRenderer | None = None,
    storage: MediaStorage | None = None,
    bottle_cutout_dir: str | None = None,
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
        renderer=renderer,
        storage=storage,
        bottle_cutout_dir=bottle_cutout_dir,
    )


async def create_event_auto_draft(
    session: AsyncSession,
    organization: Organization,
    llm: LLMClient,
    target_date: date,
    event: LocalEvent,
    *,
    automation_key: str,
    excluded_product_ids: tuple[uuid.UUID, ...] = (),
    category_usage: dict[ProductCategory, int] | None = None,
    category_history: tuple[ProductCategory, ...] = (),
    minimum_candidates: int = 1,
    renderer: CreativeRenderer | None = None,
    storage: MediaStorage | None = None,
    bottle_cutout_dir: str | None = None,
) -> PostDraft:
    """Create one of the event's D-3/D-2/D-1/D0 slots without relaxing stock or cooldown rules."""

    return await create_draft(
        session,
        organization,
        llm,
        DraftRequest(
            target_date=target_date,
            origin=DraftOrigin.AUTO,
            automation_key=automation_key,
            event_id=event.id,
            excluded_product_ids=excluded_product_ids,
            event_category_usage=category_usage,
            event_category_history=category_history,
            minimum_event_candidates=minimum_candidates,
            operator_brief=(
                f"Create an adult-only local-event post for {event.title}. "
                "Use only the verified event details supplied in context."
            ),
        ),
        renderer=renderer,
        storage=storage,
        bottle_cutout_dir=bottle_cutout_dir,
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
