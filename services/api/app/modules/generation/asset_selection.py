"""Choosing the media for a draft.

Only `cleared` assets are ever eligible. When nothing cleared exists the draft is still created with
`needs_manual_asset=true` so a human can supply an image in the approval queue — a draft with no
picture is useful; a draft with an unlicensed picture is a liability
(`PHASE-2` task 14, `03-COMPLIANCE-AND-GUARDRAILS.md`).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.assets.models import Asset, AssetSource, AssetType, RightsStatus
from app.modules.generation.enums import PostType

logger = logging.getLogger(__name__)

#: Preference order for published creative. Official brand media first, then the client's own photos,
#: then anything we templated ourselves.
SOURCE_PRIORITY: dict[AssetSource, int] = {
    AssetSource.OFFICIAL_BRAND: 0,
    AssetSource.CLIENT_SHOT: 1,
    AssetSource.TEMPLATED: 2,
    AssetSource.AI_GENERATED: 3,
    AssetSource.SCRAPED: 9,  # never publishable, so this only matters if one is ever cleared by hand
}

#: How many items each post type wants.
ASSETS_WANTED: dict[PostType, int] = {
    PostType.SINGLE_IMAGE: 1,
    PostType.CAROUSEL: 5,
    PostType.REEL: 1,
    PostType.VIDEO: 1,
    PostType.STORY: 1,
}

VIDEO_POST_TYPES = frozenset({PostType.REEL, PostType.VIDEO})


@dataclass(slots=True)
class AssetSelection:
    asset_ids: list[uuid.UUID]
    needs_manual_asset: bool
    note: str | None = None

    @property
    def as_str_ids(self) -> list[str]:
        return [str(asset_id) for asset_id in self.asset_ids]


def _rank(asset: Asset) -> tuple[int, float]:
    """Sort key: preferred source first, then newest — brands refresh their photography."""
    return (SOURCE_PRIORITY.get(asset.source, 5), -asset.created_at.timestamp())


async def select_assets(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    product_id: uuid.UUID | None,
    post_type: PostType,
) -> AssetSelection:
    """Pick cleared media for a draft, falling back to generic lifestyle imagery."""
    wanted = ASSETS_WANTED.get(post_type, 1)
    needs_video = post_type in VIDEO_POST_TYPES
    asset_type = AssetType.VIDEO if needs_video else AssetType.IMAGE

    conditions = [
        Asset.organization_id == organization_id,
        Asset.rights_status == RightsStatus.CLEARED,
        Asset.type == asset_type,
    ]

    product_assets: list[Asset] = []
    if product_id is not None:
        product_assets = list(
            (
                await session.execute(
                    select(Asset).where(*conditions, Asset.product_id == product_id)
                )
            )
            .scalars()
            .all()
        )

    chosen = sorted(product_assets, key=_rank)[:wanted]

    # Carousels can be padded with generic lifestyle imagery; a single feature post should not be
    # silently swapped for a stock photo of somebody else's bottle.
    if len(chosen) < wanted and post_type is PostType.CAROUSEL and chosen:
        generic = list(
            (await session.execute(select(Asset).where(*conditions, Asset.product_id.is_(None))))
            .scalars()
            .all()
        )
        chosen.extend(sorted(generic, key=_rank)[: wanted - len(chosen)])

    if not chosen and product_id is None:
        # A draft with no product (a general brand post) legitimately uses generic imagery.
        generic = list(
            (await session.execute(select(Asset).where(*conditions, Asset.product_id.is_(None))))
            .scalars()
            .all()
        )
        chosen = sorted(generic, key=_rank)[:wanted]

    if not chosen:
        note = (
            f"No cleared {asset_type.value} asset is available"
            + (" for this product" if product_id else "")
            + ". A human must attach one before this can be scheduled."
        )
        logger.info(
            "draft_needs_manual_asset",
            extra={
                "product_id": str(product_id) if product_id else None,
                "post_type": post_type.value,
            },
        )
        return AssetSelection(asset_ids=[], needs_manual_asset=True, note=note)

    selected_note = "Video selected from the cleared library." if needs_video else None
    return AssetSelection(
        asset_ids=[asset.id for asset in chosen], needs_manual_asset=False, note=selected_note
    )
