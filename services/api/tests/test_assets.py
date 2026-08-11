"""The asset library, and the rights gate that decides what may ever be published.

`03-COMPLIANCE-AND-GUARDRAILS.md`: only `rights_status='cleared'` assets may be published; `scraped`
and `unverified` are internal reference only. This is a copyright and takedown risk for a commercial
account, so the gate fails closed.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import AssetSource, AssetType, Organization, RightsStatus
from app.modules.assets import service
from app.modules.assets.schemas import AssetRegister, AssetUpdate
from app.modules.assets.storage import LocalMediaStorage, build_storage, safe_object_name
from tests.factories import make_product


@pytest.fixture
def storage(tmp_path: Path) -> LocalMediaStorage:
    return LocalMediaStorage(tmp_path, "http://cdn.test")


def png_bytes(width: int = 64, height: int = 48) -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (width, height), "navy").save(buffer, format="PNG")
    return buffer.getvalue()


def test_local_mode_uses_local_storage_even_when_a_bucket_placeholder_exists(
    tmp_path: Path,
) -> None:
    settings = Settings(
        env="local",
        database_url="sqlite+aiosqlite:///:memory:",
        media_bucket="pourcast-media-local",
        media_base_url="http://localhost:8080/media",
        media_local_dir=str(tmp_path),
    )

    selected = build_storage(settings)

    assert isinstance(selected, LocalMediaStorage)


async def test_upload_stores_the_file_and_records_a_public_url(
    session: AsyncSession, organization: Organization, storage: LocalMediaStorage
) -> None:
    asset = await service.upload_asset(
        session,
        storage,
        organization_id=organization.id,
        data=png_bytes(),
        filename="bottle.png",
        content_type="image/png",
        source=AssetSource.CLIENT_SHOT,
        rights_status=RightsStatus.CLEARED,
    )

    assert asset.storage_url.startswith("http://cdn.test/")
    assert asset.type is AssetType.IMAGE
    assert asset.width == 64
    assert asset.height == 48
    assert asset.thumbnail_url is not None
    assert asset.size_bytes == len(png_bytes())


async def test_uploads_default_to_unverified(
    session: AsyncSession, organization: Organization, storage: LocalMediaStorage
) -> None:
    """Nothing becomes publishable automatically — a human clears it."""
    asset = await service.upload_asset(
        session,
        storage,
        organization_id=organization.id,
        data=png_bytes(),
        filename="bottle.png",
        content_type="image/png",
        source=AssetSource.SCRAPED,
        rights_status=RightsStatus.UNVERIFIED,
    )

    assert asset.is_publishable is False


async def test_unsupported_media_types_are_rejected(
    session: AsyncSession, organization: Organization, storage: LocalMediaStorage
) -> None:
    with pytest.raises(service.AssetValidationError):
        await service.upload_asset(
            session,
            storage,
            organization_id=organization.id,
            data=b"%PDF-1.4",
            filename="sheet.pdf",
            content_type="application/pdf",
            source=AssetSource.CLIENT_SHOT,
            rights_status=RightsStatus.UNVERIFIED,
        )


def test_uploaded_filenames_cannot_escape_the_bucket_prefix() -> None:
    """Client-supplied filenames are attacker-controlled and routinely contain `../`."""
    import uuid

    org_id = uuid.uuid4()
    name = safe_object_name(org_id, "../../../etc/passwd")

    assert ".." not in name
    assert name.startswith(f"{org_id}/")


async def test_only_cleared_assets_come_back_from_the_publishable_gate(
    session: AsyncSession, organization: Organization
) -> None:
    cleared = await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/ok.jpg",
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.CLEARED,
        ),
    )
    scraped = await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/scraped.jpg",
            source=AssetSource.SCRAPED,
            rights_status=RightsStatus.UNVERIFIED,
        ),
    )
    internal = await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/internal.jpg",
            source=AssetSource.CLIENT_SHOT,
            rights_status=RightsStatus.INTERNAL_ONLY,
        ),
    )

    publishable = await service.publishable_assets(
        session, organization.id, [cleared.id, scraped.id, internal.id]
    )

    assert [asset.id for asset in publishable] == [cleared.id]


async def test_the_publishable_gate_ignores_another_organizations_asset(
    session: AsyncSession, organization: Organization
) -> None:
    """Fails closed: an id from another tenant simply does not come back."""
    other = Organization(name="Other Store", timezone="UTC", country="US")
    session.add(other)
    await session.commit()

    theirs = await service.register_asset(
        session,
        other.id,
        AssetRegister(
            storage_url="https://cdn.test/theirs.jpg",
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.CLEARED,
        ),
    )

    assert await service.publishable_assets(session, organization.id, [theirs.id]) == []


async def test_clearing_an_asset_makes_it_publishable(
    session: AsyncSession, organization: Organization
) -> None:
    asset = await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/x.jpg",
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.UNVERIFIED,
        ),
    )
    assert await service.publishable_assets(session, organization.id, [asset.id]) == []

    await service.update_asset(
        session, organization.id, asset.id, AssetUpdate(rights_status=RightsStatus.CLEARED)
    )

    publishable = await service.publishable_assets(session, organization.id, [asset.id])
    assert [item.id for item in publishable] == [asset.id]


async def test_scraped_bulk_import_lands_as_reference_only(
    session: AsyncSession, organization: Organization
) -> None:
    """Pre-scraped images are a copyright risk; they come in unverified by default."""
    asset = await service.register_asset(
        session,
        organization.id,
        AssetRegister(storage_url="https://example.com/found.jpg", source=AssetSource.SCRAPED),
    )

    assert asset.rights_status is RightsStatus.UNVERIFIED
    assert asset.is_publishable is False


async def test_needs_image_lists_products_without_a_cleared_asset(
    session: AsyncSession, organization: Organization
) -> None:
    covered = await make_product(session, organization.id, sku="HAS-ART")
    bare = await make_product(session, organization.id, sku="NO-ART")
    unverified_only = await make_product(session, organization.id, sku="UNVERIFIED-ART")

    await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/a.jpg",
            product_id=covered.id,
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.CLEARED,
        ),
    )
    await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/b.jpg",
            product_id=unverified_only.id,
            source=AssetSource.SCRAPED,
            rights_status=RightsStatus.UNVERIFIED,
        ),
    )

    needing = await service.products_needing_assets(session, organization.id)

    skus = {item.sku for item in needing}
    assert skus == {"NO-ART", "UNVERIFIED-ART"}
    assert bare.sku in skus


async def test_listing_filters_by_rights_status(
    session: AsyncSession, organization: Organization
) -> None:
    await service.register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/a.jpg",
            source=AssetSource.OFFICIAL_BRAND,
            rights_status=RightsStatus.CLEARED,
        ),
    )
    await service.register_asset(
        session,
        organization.id,
        AssetRegister(storage_url="https://cdn.test/b.jpg", source=AssetSource.SCRAPED),
    )

    cleared, total = await service.list_assets(
        session, organization.id, rights_status=RightsStatus.CLEARED
    )

    assert total == 1
    assert cleared[0].storage_url.endswith("a.jpg")
