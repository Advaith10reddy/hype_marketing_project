"""Configuration surface for the API service.

Everything comes from the environment. Local defaults are intentionally lightweight; deployed
environments fail fast when security-critical settings are missing.
"""

from __future__ import annotations

import base64
import binascii
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Any

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# A publicly-known key so local development and tests work with zero setup. It is rejected outside
# ENV=local, which is the only thing that makes it safe.
LOCAL_DEV_KEK = "bG9jYWwtZGV2LWtleS1kby1ub3QtdXNlLWluLXByb2Q="


class Environment(StrEnum):
    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    env: Environment = Environment.LOCAL
    log_level: str = "INFO"
    service_name: str = "pourcast-api"
    version: str = "0.1.0"

    # --- Database ---------------------------------------------------------
    # Supabase/Postgres connection string. Local and CI may still use SQLite URLs.
    database_url: str | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # --- Auth -------------------------------------------------------------
    auth_jwks_url: str | None = None
    auth_issuer: str | None = None
    auth_audience: str | None = None
    auth_jwks_cache_seconds: int = 600
    auth_leeway_seconds: int = 30
    auth_dev_bypass: bool = False

    # --- Crypto -----------------------------------------------------------
    encryption_key: str = LOCAL_DEV_KEK

    # --- GCP --------------------------------------------------------------
    gcp_project: str | None = None
    gcp_region: str = "us-central1"
    media_bucket: str | None = None
    tasks_location: str = "us-central1"
    tasks_queue_publish: str = "pourcast-publish"
    tasks_queue_insights: str = "pourcast-insights"
    tasks_queue_generate: str = "pourcast-generate"
    worker_service_account: str | None = None
    worker_oidc_audience: str | None = None

    # --- Media storage ----------------------------------------------------
    media_base_url: str | None = None
    media_local_dir: str = "var/media"

    # --- Events -----------------------------------------------------------
    events_provider: str = "none"
    ticketmaster_api_key: str | None = None
    eventbrite_api_key: str | None = None
    events_radius_km: int = 40
    events_window_days: int = 30

    # --- Vertex AI --------------------------------------------------------
    vertex_ai_location: str = "us-central1"
    vertex_ai_gemini_model: str = "gemini-2.5-flash"
    vertex_ai_image_location: str | None = None
    vertex_ai_image_model: str = "gemini-2.5-flash-image"
    vertex_ai_video_model: str = ""
    vertex_output_bucket: str | None = None
    llm_temperature: float = 0.7
    creative_renderer_api_key: str | None = None
    creative_renderer_url: str | None = None

    # --- Publishing -------------------------------------------------------
    meta_api_version: str = "v21.0"
    meta_app_id: str | None = None
    meta_app_secret: str | None = None
    tiktok_client_key: str | None = None
    tiktok_client_secret: str | None = None
    tiktok_api_base: str = "https://open.tiktokapis.com"
    publish_dry_run_default: bool = True
    meta_daily_post_limit: int = 100
    meta_hourly_post_limit: int = 25
    publish_max_attempts: int = 5

    # --- Generation defaults ---------------------------------------------
    daily_draft_count: int = 2
    daily_draft_lead_days: int = 1
    weekly_video_count: int = 1
    weekly_video_weekday: int = Field(default=6, ge=0, le=6)

    # --- HTTP -------------------------------------------------------------
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("encryption_key")
    @classmethod
    def _validate_kek(cls, value: str) -> str:
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("ENCRYPTION_KEY must be base64-encoded") from exc
        if len(raw) != 32:
            raise ValueError("ENCRYPTION_KEY must decode to exactly 32 bytes (AES-256)")
        return value

    @model_validator(mode="after")
    def _validate_environment_invariants(self) -> Settings:
        if self.env is Environment.LOCAL:
            return self

        if self.auth_dev_bypass:
            raise ValueError(f"AUTH_DEV_BYPASS must be false when ENV={self.env}")
        if self.encryption_key == LOCAL_DEV_KEK:
            raise ValueError(
                f"ENCRYPTION_KEY is the public local development key; ENV={self.env} needs a real "
                "KEK from Secret Manager"
            )
        missing = [
            name
            for name, value in (
                ("AUTH_JWKS_URL", self.auth_jwks_url),
                ("AUTH_ISSUER", self.auth_issuer),
                ("AUTH_AUDIENCE", self.auth_audience),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                f"Missing required auth settings for ENV={self.env}: {', '.join(missing)}"
            )
        if not self.sqlalchemy_url:
            raise ValueError("Set DATABASE_URL")
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sqlalchemy_url(self) -> str:
        """Async SQLAlchemy URL."""
        return self.database_url or ""

    @property
    def is_local(self) -> bool:
        return self.env is Environment.LOCAL

    @property
    def dev_bypass_enabled(self) -> bool:
        return self.auth_dev_bypass and self.is_local


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
