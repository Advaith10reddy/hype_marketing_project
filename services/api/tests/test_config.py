"""Configuration guards.

These are the misconfigurations that would be catastrophic and silent: a dev auth bypass left on in
production, or the public local KEK encrypting real platform tokens. The service refuses to start.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import LOCAL_DEV_KEK, Environment, Settings

REAL_KEK = "Zm9ydHktdHdvLWJ5dGVzLW9mLWtleS1tYXRlcmlhbCE="

# auth_dev_bypass is passed explicitly because the test process itself runs with AUTH_DEV_BYPASS=true
# (conftest) — these cases are about what a deployed configuration may contain.
DEPLOYED_BASE = {
    "env": "production",
    "database_url": "postgresql+asyncpg://u:p@localhost/db",
    "auth_jwks_url": "https://example.test/.well-known/jwks.json",
    "auth_issuer": "https://example.test",
    "auth_audience": "pourcast-api",
    "encryption_key": REAL_KEK,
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


def test_missing_auth_settings_are_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="AUTH_JWKS_URL"):
        Settings(**{**DEPLOYED_BASE, "auth_jwks_url": None})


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


def test_cloud_sql_socket_url_is_built_when_no_database_url_is_given() -> None:
    settings = Settings(
        **{**DEPLOYED_BASE, "database_url": None},
        cloud_sql_connection_name="proj:us-central1:pourcast",
        db_user="pourcast",
        db_password="p@ss word",
        db_name="pourcast",
    )

    assert settings.sqlalchemy_url == (
        "postgresql+asyncpg://pourcast:p%40ss+word@/pourcast?host=/cloudsql/proj:us-central1:pourcast"
    )


def test_cors_origins_accept_a_comma_separated_string() -> None:
    settings = Settings(env="local", cors_origins="http://a.test, http://b.test")

    assert settings.cors_origins == ["http://a.test", "http://b.test"]
