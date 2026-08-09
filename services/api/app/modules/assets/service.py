"""The media asset library.

The rule this module exists to enforce: **only `rights_status='cleared'` assets may be published**.
Scraped and unverified media is internal reference only — publishing a scraped brand image from a
commercial account is a copyright and takedown risk (`03-COMPLIANCE-AND-GUARDRAILS.md`).

Uploads default to `unverified`. A human promotes an asset to `cleared`; nothing does it automatically.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from io import BytesIO

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationFailedError
from app.modules.assets.models import Asset, AssetSource, AssetType, RightsStatus
from app.modules.assets.schemas import AssetRegister, AssetUpdate, ProductNeedingAsset
from app.modules.assets.storage import MediaStorage, safe_object_name
from app.modules.catalog.models import Product

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime"}

#: Instagram rejects oversized media; this also keeps a stray 200 MB upload from filling the bucket.
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_VIDEO_BYTES = 300 * 1024 * 1024

THUMBNAIL_MAX_EDGE = 480


class AssetValidationError(ValidationFailedError):
    code = "invalid_asset"


def classify_content_type(content_type: str | None) -> AssetType:
    if content_type in ALLOWED_IMAGE_TYPES:
        return AssetType.IMAGE
    if content_type in ALLOWED_VIDEO_TYPES:
        return AssetType.VIDEO
    allowed = ", ".join(sorted(ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES))
    raise AssetValidationError(
        f"Unsupported media type {content_type!r}. Allowed: {allowed}",
    )


def _image_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """Best-effort width/height. Never fatal — a missing dimension is not worth failing an upload."""
    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as image:
            return image.width, image.height
    except Exception as exc:
        logger.info("image_dimensions_unavailable", extra={"reason": type(exc).__name__})
        return None, None


def _thumbnail(data: bytes) -> tuple[bytes, str] | None:
    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as opened:
            # Flatten to RGB so PNG transparency and CMYK JPEGs both encode cleanly.
            thumbnail = opened.convert("RGB")
            thumbnail.thumbnail((THUMBNAIL_MAX_EDGE, THUMBNAIL_MAX_EDGE))
            buffer = BytesIO()
            thumbnail.save(buffer, format="JPEG", quality=82)
            return buffer.getvalue(), "image/jpeg"
    except Exception as exc:
        logger.info("thumbnail_generation_failed", extra={"reason": type(exc).__name__})
        return None


async def upload_asset(
    session: AsyncSession,
    storage: MediaStorage,
    *,
    organization_id: uuid.UUID,
    data: bytes,
    filename: str | None,
    content_type: str | None,
    source: AssetSource,
    rights_status: RightsStatus,
    product_id: uuid.UUID | None = None,
    tags: Sequence[object] | None = None,
    notes: str | None = None,
    commit: bool = True,
) -> Asset:
    """Store bytes at a public URL and record the asset."""
    asset_type = classify_content_type(content_type)

    limit = MAX_IMAGE_BYTES if asset_type is AssetType.IMAGE else MAX_VIDEO_BYTES
    if len(data) > limit:
        raise AssetValidationError(
            f"File is larger than the {limit // (1024 * 1024)} MB limit for {asset_type.value}s"
        )
    if not data:
        raise AssetValidationError("The uploaded file is empty")

    if product_id is not None:
        await _assert_product_exists(session, organization_id, product_id)

    object_name = safe_object_name(organization_id, filename)
    storage_url = await storage.save(object_name, data, content_type)

    width = height = None
    thumbnail_url = None
    if asset_type is AssetType.IMAGE:
        width, height = _image_dimensions(data)
        thumb = _thumbnail(data)
        if thumb is not None:
            thumb_bytes, thumb_type = thumb
            thumbnail_url = await storage.save(f"{object_name}.thumb.jpg", thumb_bytes, thumb_type)

    asset = Asset(
        organization_id=organization_id,
        product_id=product_id,
        type=asset_type,
        storage_url=storage_url,
        thumbnail_url=thumbnail_url,
        storage_path=object_name,
        source=source,
        rights_status=rights_status,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        width=width,
        height=height,
        tags=list(tags or []),
        notes=notes,
    )
    session.add(asset)
    if commit:
        await session.commit()
    else:
        await session.flush()
    await session.refresh(asset)
    logger.info(
        "asset_uploaded",
        extra={
            "asset_id": str(asset.id),
            "type": asset_type.value,
            "rights_status": rights_status.value,
        },
    )
    return asset


async def register_asset(
    session: AsyncSession, organization_id: uuid.UUID, payload: AssetRegister
) -> Asset:
    """Record an asset that already has a public URL — the bulk path for pre-scraped reference images.

    Scraped media is imported as reference only. It is never publishable until a human clears it.
    """
    if payload.product_id is not None:
        await _assert_product_exists(session, organization_id, payload.product_id)

    asset = Asset(
        organization_id=organization_id,
        product_id=payload.product_id,
        type=payload.type,
        storage_url=payload.storage_url,
        source=payload.source,
        rights_status=payload.rights_status,
        filename=payload.filename,
        tags=list(payload.tags),
        notes=payload.notes,
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return asset


async def get_asset(
    session: AsyncSession, organization_id: uuid.UUID, asset_id: uuid.UUID
) -> Asset:
    asset = (
        await session.execute(
            select(Asset).where(Asset.id == asset_id, Asset.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if asset is None:
        raise NotFoundError("Asset not found")
    return asset


async def update_asset(
    session: AsyncSession, organization_id: uuid.UUID, asset_id: uuid.UUID, payload: AssetUpdate
) -> Asset:
    asset = await get_asset(session, organization_id, asset_id)
    changes = payload.model_dump(exclude_unset=True)

    if changes.get("product_id") is not None:
        await _assert_product_exists(session, organization_id, changes["product_id"])

    previous_rights = asset.rights_status
    for key, value in changes.items():
        setattr(asset, key, value)
    await session.commit()
    await session.refresh(asset)

    if "rights_status" in changes and changes["rights_status"] != previous_rights:
        # Clearing an asset is the decision that makes it publishable — worth a log line of its own.
        logger.info(
            "asset_rights_changed",
            extra={
                "asset_id": str(asset.id),
                "from": previous_rights.value,
                "to": asset.rights_status.value,
            },
        )
    return asset


async def list_assets(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    product_id: uuid.UUID | None = None,
    rights_status: RightsStatus | None = None,
    source: AssetSource | None = None,
    asset_type: AssetType | None = None,
    unassigned: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Asset], int]:
    query = select(Asset).where(Asset.organization_id == organization_id)

    if product_id is not None:
        query = query.where(Asset.product_id == product_id)
    if unassigned:
        query = query.where(Asset.product_id.is_(None))
    if rights_status is not None:
        query = query.where(Asset.rights_status == rights_status)
    if source is not None:
        query = query.where(Asset.source == source)
    if asset_type is not None:
        query = query.where(Asset.type == asset_type)

    total = int(
        (
            await session.execute(select(func.count()).select_from(query.order_by(None).subquery()))
        ).scalar_one()
    )
    rows = (
        (await session.execute(query.order_by(Asset.created_at.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return list(rows), total


async def products_needing_assets(
    session: AsyncSession, organization_id: uuid.UUID, *, limit: int = 100
) -> list[ProductNeedingAsset]:
    """Active products with no cleared asset.

    This is the work queue that keeps Phase 2 from producing drafts nobody can publish.
    """
    cleared = (
        select(Asset.product_id, func.count().label("cleared"))
        .where(
            Asset.organization_id == organization_id,
            Asset.rights_status == RightsStatus.CLEARED,
            Asset.product_id.is_not(None),
        )
        .group_by(Asset.product_id)
        .subquery()
    )
    total = (
        select(Asset.product_id, func.count().label("total"))
        .where(Asset.organization_id == organization_id, Asset.product_id.is_not(None))
        .group_by(Asset.product_id)
        .subquery()
    )

    rows = (
        await session.execute(
            select(
                Product.id,
                Product.sku,
                Product.name,
                func.coalesce(total.c.total, 0),
                func.coalesce(cleared.c.cleared, 0),
            )
            .outerjoin(cleared, cleared.c.product_id == Product.id)
            .outerjoin(total, total.c.product_id == Product.id)
            .where(
                Product.organization_id == organization_id,
                Product.active.is_(True),
                func.coalesce(cleared.c.cleared, 0) == 0,
            )
            .order_by(Product.name)
            .limit(limit)
        )
    ).all()

    return [
        ProductNeedingAsset(
            product_id=row[0],
            sku=row[1],
            name=row[2],
            total_assets=int(row[3]),
            cleared_assets=int(row[4]),
        )
        for row in rows
    ]


async def publishable_assets(
    session: AsyncSession, organization_id: uuid.UUID, asset_ids: Sequence[uuid.UUID]
) -> list[Asset]:
    """Return only the assets that may legally be published, in the order requested.

    Phases 3 and 4 call this before a draft can be approved or scheduled. It fails closed: an id that
    does not resolve, belongs to another org, or is not cleared simply does not come back.
    """
    if not asset_ids:
        return []
    rows = (
        (
            await session.execute(
                select(Asset).where(
                    Asset.organization_id == organization_id,
                    Asset.id.in_(asset_ids),
                    Asset.rights_status == RightsStatus.CLEARED,
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {asset.id: asset for asset in rows}
    return [by_id[asset_id] for asset_id in asset_ids if asset_id in by_id]


async def _assert_product_exists(
    session: AsyncSession, organization_id: uuid.UUID, product_id: uuid.UUID
) -> None:
    exists = (
        await session.execute(
            select(Product.id).where(
                Product.id == product_id, Product.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise NotFoundError("Product not found")
