"""The single configuration surface. Everything comes from the environment; nothing is hard-coded.

Real values live in the client's Secret Manager and are injected as env vars at deploy time
(see `05-OWNERSHIP-AND-HANDOVER.md` — no agency-only secrets, ever).
"""

from __future__ import annotations

import base64
import binascii
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Any
from urllib.parse import quote_plus

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# A publicly-known key so `docker compose up` and the test suite work with zero setup. It is rejected
# outside ENV=local, which is the only thing that makes it safe.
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
    # Either a full DATABASE_URL (local, CI, proxy) or the Cloud SQL socket triplet (Cloud Run).
    database_url: str | None = None
    cloud_sql_connection_name: str | None = None
    db_user: str = "pourcast"
    db_password: str = ""
    db_name: str = "pourcast"
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # --- Auth -------------------------------------------------------------
    auth_jwks_url: str | None = None
    auth_issuer: str | None = None
    auth_audience: str | None = None
    auth_jwks_cache_seconds: int = 600
    auth_leeway_seconds: int = 30
    # Local-only escape hatch: accept `Bearer dev:<auth_provider_id>`. Blocked outside ENV=local.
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
    # Service account whose OIDC tokens may call /workers/*, and the audience those tokens carry.
    worker_service_account: str | None = None
    worker_oidc_audience: str | None = None

    # --- Media storage ----------------------------------------------------
    # Public base URL media is served from (CDN domain, or the bucket's public endpoint). Platforms
    # pull creative from these URLs, so they must be reachable from the open internet.
    media_base_url: str | None = None
    # Local dev only: where uploads land when there is no GCS bucket configured.
    media_local_dir: str = "var/media"

    # --- Events (Phase 1) -------------------------------------------------
    # ticketmaster | eventbrite | none
    events_provider: str = "none"
    ticketmaster_api_key: str | None = None
    eventbrite_api_key: str | None = None
    events_radius_km: int = 40
    events_window_days: int = 30

    # --- LLM (Phase 2) ----------------------------------------------------
    # Provider is swappable behind LLMClient; with no key the fake client keeps the pipeline working.
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.7
    # Templated branded creatives (Bannerbear-style). Optional; without it drafts use library assets.
    creative_renderer_api_key: str | None = None
    creative_renderer_url: str | None = None

    # --- Publishing (Phase 4) ---------------------------------------------
    # Centralised so a Graph API version bump is one config change, never a code search
    # (`04-EXTERNAL-INTEGRATIONS.md`: do not hard-code a version string in an evergreen way).
    meta_api_version: str = "v21.0"
    meta_app_id: str | None = None
    meta_app_secret: str | None = None
    tiktok_client_key: str | None = None
    tiktok_client_secret: str | None = None
    tiktok_api_base: str = "https://open.tiktokapis.com"
    #: Safety default: publishing starts as a dry run everywhere and is switched on deliberately,
    #: per account, after the formats have been verified (`PHASE-4` gotchas: go live gradually).
    publish_dry_run_default: bool = True
    #: Meta's documented ceiling is 100 API-published posts per rolling 24h per account.
    meta_daily_post_limit: int = 100
    meta_hourly_post_limit: int = 25
    #: How long before a scheduled job is considered abandoned rather than late.
    publish_max_attempts: int = 5

    # --- Generation defaults ----------------------------------------------
    # How many auto drafts the daily job produces per organization.
    daily_draft_count: int = 1
    # How far ahead the daily job plans.
    daily_draft_lead_days: int = 1

    # --- HTTP -------------------------------------------------------------
    # NoDecode: take the raw env string and split it ourselves rather than requiring JSON.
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

        # Everything below is a deployment-safety guard: these misconfigurations are the kind that
        # look fine until they quietly authenticate the wrong person.
        if self.auth_dev_bypass:
            raise ValueError(f"AUTH_DEV_BYPASS must be false when ENV={self.env}")
        if self.encryption_key == LOCAL_DEV_KEK:
            raise ValueError(
                f"ENCRYPTION_KEY is the public local development key; ENV={self.env} needs a real KEK "
                "from Secret Manager"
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
            raise ValueError(
                "Set DATABASE_URL, or CLOUD_SQL_CONNECTION_NAME + DB_USER/DB_PASSWORD/DB_NAME"
            )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sqlalchemy_url(self) -> str:
        """Async SQLAlchemy URL, preferring an explicit DATABASE_URL over the Cloud SQL socket."""
        if self.database_url:
            return self.database_url
        if self.cloud_sql_connection_name:
            # asyncpg treats a `host` starting with `/` as a unix socket directory — this is the
            # socket Cloud Run mounts for us, which is the managed Auth Proxy path.
            socket_dir = f"/cloudsql/{self.cloud_sql_connection_name}"
            return (
                f"postgresql+asyncpg://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
                f"@/{self.db_name}?host={socket_dir}"
            )
        return ""

    @property
    def is_local(self) -> bool:
        return self.env is Environment.LOCAL

    @property
    def dev_bypass_enabled(self) -> bool:
        """Dev tokens require BOTH the flag and ENV=local — never one or the other."""
        return self.auth_dev_bypass and self.is_local


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
