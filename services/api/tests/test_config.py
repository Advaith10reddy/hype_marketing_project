"""Configuration guards.

These are the misconfigurations that would be catastrophic and silent: a dev auth bypass left on in
production, or the public local KEK encrypting real platform tokens. The service refuses to start.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import (
    LOCAL_DEV_KEK,
    LOCAL_DEV_TOKEN_SECRET,
    Environment,
    Settings,
)

REAL_KEK = "Zm9ydHktdHdvLWJ5dGVzLW9mLWtleS1tYXRlcmlhbCE="
REAL_TOKEN_SECRET = "a-real-token-secret-with-enough-entropy-to-pass"

# auth_dev_bypass is passed explicitly because the test process itself runs with AUTH_DEV_BYPASS=true
# (conftest) — these cases are about what a deployed configuration may contain.
DEPLOYED_BASE = {
    "env": "production",
    "database_url": "postgresql+asyncpg://u:p@localhost/db",
    "encryption_key": REAL_KEK,
    "auth_token_secret": REAL_TOKEN_SECRET,
    "auth_dev_bypass": False,
}


def test_a_valid_production_configuration_is_accepted() -> None:
    settings = Settings(**DEPLOYED_BASE)

    assert settings.env is Environment.PRODUCTION
    assert settings.dev_bypass_enabled is False


def test_dev_bypass_cannot_be_enabled_outside_local() -> None:
    with pytest.raises(ValidationError, match="AUTH_DEV_BYPASS"):
        Settings(**{**DEPLOYED_BASE, "auth_dev_bypass": True})


def test_the_public_local_kek_is_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="local development key"):
        Settings(**{**DEPLOYED_BASE, "encryption_key": LOCAL_DEV_KEK})


def test_the_public_local_token_secret_is_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="local development secret"):
        Settings(**{**DEPLOYED_BASE, "auth_token_secret": LOCAL_DEV_TOKEN_SECRET})


def test_a_short_token_secret_is_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(**{**DEPLOYED_BASE, "auth_token_secret": "too-short"})


def test_the_access_token_ttl_is_bounded() -> None:
    assert Settings(env="local", _env_file=None).auth_access_token_ttl_seconds == 86400

    with pytest.raises(ValidationError):
        Settings(**{**DEPLOYED_BASE, "auth_access_token_ttl_seconds": 5})


def test_a_short_encryption_key_is_refused() -> None:
    with pytest.raises(ValidationError, match="32 bytes"):
        Settings(**{**DEPLOYED_BASE, "encryption_key": "c2hvcnQ="})


def test_a_non_base64_encryption_key_is_refused() -> None:
    with pytest.raises(ValidationError, match="base64"):
        Settings(**{**DEPLOYED_BASE, "encryption_key": "not base64 at all!"})


def test_dev_bypass_needs_both_the_flag_and_local_env() -> None:
    assert Settings(env="local", auth_dev_bypass=True).dev_bypass_enabled is True
    assert Settings(env="local", auth_dev_bypass=False).dev_bypass_enabled is False
    assert Settings(**DEPLOYED_BASE).dev_bypass_enabled is False


def test_database_url_is_required_outside_local() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(**{**DEPLOYED_BASE, "database_url": None})


def test_generation_cadence_defaults_to_two_daily_and_one_weekly_video() -> None:
    settings = Settings(env="local", _env_file=None)

    assert settings.daily_draft_count == 2
    assert settings.weekly_video_count == 1
    assert settings.weekly_video_weekday == 6


def test_cors_origins_accept_a_comma_separated_string() -> None:
    settings = Settings(env="local", cors_origins="http://a.test, http://b.test")

    assert settings.cors_origins == ["http://a.test", "http://b.test"]


def test_openai_evaluation_requires_a_key() -> None:
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(env="local", ai_provider="openai", openai_api_key=None)


def test_openai_can_be_selected_in_a_deployed_environment() -> None:
    settings = Settings(
        **{
            **DEPLOYED_BASE,
            "ai_provider": "openai",
            "openai_api_key": "test-key",
        }
    )

    assert settings.ai_provider.value == "openai"


def test_gemini_requires_a_key_and_models() -> None:
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        Settings(env="local", ai_provider="gemini")

    with pytest.raises(ValidationError, match="Gemini base URL"):
        Settings(
            env="local",
            ai_provider="gemini",
            gemini_api_key="test-key",
            gemini_image_model="",
        )


def test_custom_provider_requires_an_openai_compatible_endpoint_and_models() -> None:
    with pytest.raises(ValidationError, match="CUSTOM_AI_BASE_URL"):
        Settings(env="local", ai_provider="custom", custom_ai_api_key="test-key")
