from __future__ import annotations

from pathlib import Path

from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.integrations.configuration import (
    effective_ai_settings,
    save_configuration,
)
from app.modules.integrations.configuration_schemas import AIConfigurationUpdate
from app.modules.integrations.models import AIConfiguration
from app.modules.organizations.models import Organization
from app.modules.users.models import User
from tests.conftest import DEMO_SUBJECT

AUTH = {"Authorization": f"Bearer dev:{DEMO_SUBJECT}"}


async def test_admin_can_store_an_encrypted_openai_configuration(
    client: AsyncClient,
    session: AsyncSession,
    organization: Organization,
    admin_user: User,
) -> None:
    del admin_user
    response = await client.put(
        "/ai-configuration",
        headers=AUTH,
        json={
            "provider": "openai",
            "openai_api_key": "sk-private-test-value",
            "openai_text_model": "gpt-test",
            "openai_image_model": "image-test",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "openai"
    assert body["openai_api_key_configured"] is True
    assert "openai_api_key" not in body

    stored_ciphertext = (
        await session.execute(text("SELECT openai_api_key FROM ai_configurations"))
    ).scalar_one()
    assert stored_ciphertext.startswith("v1.")
    assert "sk-private-test-value" not in stored_ciphertext

    row = (
        await session.execute(
            select(AIConfiguration).where(AIConfiguration.organization_id == organization.id)
        )
    ).scalar_one()
    assert row.openai_api_key == "sk-private-test-value"

    runtime = await effective_ai_settings(session, organization.id, Settings(env="local"))
    assert runtime.ai_provider.value == "openai"
    assert runtime.openai_api_key is not None
    assert runtime.openai_api_key.get_secret_value() == "sk-private-test-value"
    assert runtime.openai_text_model == "gpt-test"


async def test_blank_secret_preserves_the_existing_key(
    client: AsyncClient,
    session: AsyncSession,
    organization: Organization,
    admin_user: User,
) -> None:
    del organization, admin_user
    initial = await client.put(
        "/ai-configuration",
        headers=AUTH,
        json={"provider": "gemini", "gemini_api_key": "gemini-secret"},
    )
    assert initial.status_code == 200

    updated = await client.put(
        "/ai-configuration",
        headers=AUTH,
        json={"provider": "gemini", "gemini_api_key": ""},
    )

    assert updated.status_code == 200
    assert updated.json()["gemini_api_key_configured"] is True
    row = (await session.execute(select(AIConfiguration))).scalar_one()
    assert row.gemini_api_key == "gemini-secret"


async def test_environment_provider_keeps_the_dashboard_cutout_directory(
    session: AsyncSession,
    organization: Organization,
) -> None:
    cutout_dir = Path("test-tmp") / f"ai-configuration-{organization.id}"
    cutout_dir.mkdir(parents=True, exist_ok=False)
    try:
        base = Settings(env="local")
        await save_configuration(
            session,
            organization.id,
            AIConfigurationUpdate(
                provider="environment",
                local_bottle_cutout_dir=str(cutout_dir.resolve()),
            ),
            base,
        )

        runtime = await effective_ai_settings(session, organization.id, base)

        assert runtime.ai_provider == base.ai_provider
        assert runtime.local_bottle_cutout_dir == str(cutout_dir.resolve())
    finally:
        cutout_dir.rmdir()


async def test_active_provider_requires_its_credentials(
    client: AsyncClient,
    admin_user: User,
) -> None:
    del admin_user
    response = await client.put(
        "/ai-configuration",
        headers=AUTH,
        json={"provider": "gemini", "clear_gemini_api_key": True},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ai_api_key_required"
