"""Encrypted, organization-scoped AI provider configuration and runtime overlays."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AIProvider, Settings
from app.core.errors import ValidationFailedError
from app.modules.integrations.configuration_schemas import (
    AIConfigurationRead,
    AIConfigurationUpdate,
)
from app.modules.integrations.models import AIConfiguration, ConfiguredAIProvider


def _defaults(settings: Settings) -> dict[str, str]:
    return {
        "openai_base_url": settings.openai_base_url,
        "openai_text_model": settings.openai_text_model,
        "openai_image_model": settings.openai_image_model,
        "openai_image_quality": settings.openai_image_quality,
        "gemini_base_url": settings.gemini_base_url,
        "gemini_text_model": settings.gemini_text_model,
        "gemini_image_model": settings.gemini_image_model,
        "vertex_project": settings.gcp_project or "",
        "vertex_location": settings.vertex_ai_location,
        "vertex_text_model": settings.vertex_ai_gemini_model,
        "vertex_image_model": settings.vertex_ai_image_model,
        "custom_base_url": settings.custom_ai_base_url,
        "custom_text_model": settings.custom_ai_text_model,
        "custom_image_model": settings.custom_ai_image_model,
        "local_bottle_cutout_dir": settings.local_bottle_cutout_dir or "",
    }


async def get_configuration(
    session: AsyncSession, organization_id: uuid.UUID
) -> AIConfiguration | None:
    return (
        await session.execute(
            select(AIConfiguration).where(AIConfiguration.organization_id == organization_id)
        )
    ).scalar_one_or_none()


def configuration_read(row: AIConfiguration | None, settings: Settings) -> AIConfigurationRead:
    config = {**_defaults(settings), **(dict(row.config or {}) if row else {})}
    provider = ConfiguredAIProvider(row.provider) if row else ConfiguredAIProvider.ENVIRONMENT
    return AIConfigurationRead(
        provider=provider,
        environment_provider=settings.ai_provider.value,
        openai_api_key_configured=bool(
            (row and row.openai_api_key)
            or (settings.openai_api_key and settings.openai_api_key.get_secret_value())
        ),
        gemini_api_key_configured=bool(
            (row and row.gemini_api_key)
            or (settings.gemini_api_key and settings.gemini_api_key.get_secret_value())
        ),
        vertex_auth_mode=(
            "service_account"
            if row and row.vertex_service_account_json
            else "application_default_credentials"
            if config["vertex_project"]
            else "not_configured"
        ),
        custom_api_key_configured=bool(
            (row and row.custom_api_key)
            or (settings.custom_ai_api_key and settings.custom_ai_api_key.get_secret_value())
        ),
        **config,
    )


async def save_configuration(
    session: AsyncSession,
    organization_id: uuid.UUID,
    payload: AIConfigurationUpdate,
    settings: Settings,
) -> AIConfigurationRead:
    row = await get_configuration(session, organization_id)
    if row is None:
        row = AIConfiguration(
            organization_id=organization_id,
            provider=ConfiguredAIProvider.ENVIRONMENT.value,
            config={},
        )
        session.add(row)

    row.provider = payload.provider.value
    config = {**_defaults(settings), **dict(row.config or {})}
    for key in (
        "openai_base_url",
        "openai_text_model",
        "openai_image_model",
        "openai_image_quality",
        "gemini_base_url",
        "gemini_text_model",
        "gemini_image_model",
        "vertex_project",
        "vertex_location",
        "vertex_text_model",
        "vertex_image_model",
        "custom_base_url",
        "custom_text_model",
        "custom_image_model",
        "local_bottle_cutout_dir",
    ):
        value = getattr(payload, key)
        if value is not None:
            config[key] = value.strip()

    _update_secret(row, "openai_api_key", payload.openai_api_key, payload.clear_openai_api_key)
    _update_secret(row, "gemini_api_key", payload.gemini_api_key, payload.clear_gemini_api_key)
    _update_secret(row, "custom_api_key", payload.custom_api_key, payload.clear_custom_api_key)
    _update_secret(
        row,
        "vertex_service_account_json",
        payload.vertex_service_account_json,
        payload.clear_vertex_service_account,
    )
    if payload.vertex_service_account_json and payload.vertex_service_account_json.strip():
        _validate_service_account_json(payload.vertex_service_account_json)

    row.config = config
    _validate_active_provider(row, settings)
    await session.commit()
    await session.refresh(row)
    return configuration_read(row, settings)


def _update_secret(row: AIConfiguration, field: str, value: str | None, clear: bool) -> None:
    if clear:
        setattr(row, field, None)
    elif value is not None and value.strip():
        setattr(row, field, value.strip())


def _validate_service_account_json(value: str) -> None:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValidationFailedError(
            "Vertex service-account JSON is not valid JSON",
            code="invalid_vertex_service_account",
        ) from exc
    if (
        not isinstance(parsed, dict)
        or not parsed.get("client_email")
        or not parsed.get("private_key")
    ):
        raise ValidationFailedError(
            "Vertex service-account JSON must include client_email and private_key",
            code="invalid_vertex_service_account",
        )


def _validate_active_provider(row: AIConfiguration, settings: Settings) -> None:
    config = {**_defaults(settings), **dict(row.config or {})}
    provider = ConfiguredAIProvider(row.provider)
    if provider is ConfiguredAIProvider.OPENAI and not (
        row.openai_api_key or settings.openai_api_key
    ):
        raise ValidationFailedError("Add an OpenAI API key", code="ai_api_key_required")
    if provider is ConfiguredAIProvider.OPENAI:
        _require_config(
            config, "OpenAI", "openai_base_url", "openai_text_model", "openai_image_model"
        )
    if provider is ConfiguredAIProvider.GEMINI and not (
        row.gemini_api_key or settings.gemini_api_key
    ):
        raise ValidationFailedError("Add a Gemini API key", code="ai_api_key_required")
    if provider is ConfiguredAIProvider.GEMINI:
        _require_config(
            config, "Gemini", "gemini_base_url", "gemini_text_model", "gemini_image_model"
        )
    if provider is ConfiguredAIProvider.VERTEX:
        _require_config(
            config,
            "Vertex",
            "vertex_project",
            "vertex_location",
            "vertex_text_model",
            "vertex_image_model",
        )
    if provider is ConfiguredAIProvider.CUSTOM:
        if not (row.custom_api_key or settings.custom_ai_api_key):
            raise ValidationFailedError("Add an API key", code="ai_api_key_required")
        _require_config(
            config, "custom provider", "custom_base_url", "custom_text_model", "custom_image_model"
        )
    cutout_dir = config.get("local_bottle_cutout_dir")
    if cutout_dir and settings.is_local and not Path(cutout_dir).is_dir():
        raise ValidationFailedError(
            "The bottle cutout directory does not exist on the API server",
            code="cutout_directory_not_found",
        )


def _require_config(config: dict[str, str], provider: str, *fields: str) -> None:
    missing = [field for field in fields if not config.get(field, "").strip()]
    if missing:
        readable = ", ".join(field.replace("_", " ") for field in missing)
        raise ValidationFailedError(
            f"Add the required {provider} settings: {readable}",
            code="ai_configuration_required",
        )


async def effective_ai_settings(
    session: AsyncSession, organization_id: uuid.UUID, settings: Settings
) -> Settings:
    """Overlay encrypted org configuration without mutating the process-wide Settings singleton."""
    row = await get_configuration(session, organization_id)
    if row is None:
        return settings
    config = {**_defaults(settings), **dict(row.config or {})}
    if row.provider == ConfiguredAIProvider.ENVIRONMENT.value:
        return settings.model_copy(
            update={"local_bottle_cutout_dir": config["local_bottle_cutout_dir"] or None}
        )
    provider = ConfiguredAIProvider(row.provider)
    provider_map = {
        ConfiguredAIProvider.OPENAI: AIProvider.OPENAI,
        ConfiguredAIProvider.GEMINI: AIProvider.GEMINI,
        ConfiguredAIProvider.VERTEX: AIProvider.VERTEX,
        ConfiguredAIProvider.CUSTOM: AIProvider.CUSTOM,
    }
    updates: dict[str, Any] = {
        "ai_provider": provider_map[provider],
        "local_bottle_cutout_dir": config["local_bottle_cutout_dir"] or None,
        "openai_base_url": config["openai_base_url"],
        "openai_text_model": config["openai_text_model"],
        "openai_image_model": config["openai_image_model"],
        "openai_image_quality": config["openai_image_quality"],
        "gemini_base_url": config["gemini_base_url"],
        "gemini_text_model": config["gemini_text_model"],
        "gemini_image_model": config["gemini_image_model"],
        "gcp_project": config["vertex_project"] or None,
        "vertex_ai_location": config["vertex_location"],
        "vertex_ai_image_location": config["vertex_location"],
        "vertex_ai_gemini_model": config["vertex_text_model"],
        "vertex_ai_image_model": config["vertex_image_model"],
        "custom_ai_base_url": config["custom_base_url"],
        "custom_ai_text_model": config["custom_text_model"],
        "custom_ai_image_model": config["custom_image_model"],
    }
    if row.openai_api_key:
        updates["openai_api_key"] = SecretStr(row.openai_api_key)
    if row.gemini_api_key:
        updates["gemini_api_key"] = SecretStr(row.gemini_api_key)
    if row.custom_api_key:
        updates["custom_ai_api_key"] = SecretStr(row.custom_api_key)
    if row.vertex_service_account_json:
        updates["vertex_service_account_json"] = SecretStr(row.vertex_service_account_json)
    return settings.model_copy(update=updates)
