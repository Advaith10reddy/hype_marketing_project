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

from pydantic import Field, SecretStr, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# A publicly-known key so local development and tests work with zero setup. It is rejected outside
# ENV=local, which is the only thing that makes it safe.
LOCAL_DEV_KEK = "bG9jYWwtZGV2LWtleS1kby1ub3QtdXNlLWluLXByb2Q="

# Same bargain for the access-token signing secret: zero-setup locally, refused everywhere else.
LOCAL_DEV_TOKEN_SECRET = "local-dev-token-secret-do-not-use-in-prod"  # noqa: S105

#: Shortest signing secret a deployed environment may use. 32 chars of real entropy is the floor for
#: HMAC-SHA256; anything less is guessable offline from a single captured token.
MIN_TOKEN_SECRET_LENGTH = 32


class Environment(StrEnum):
    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class AIProvider(StrEnum):
    """Provider selection for generation.

    ``auto`` preserves the existing deployment behaviour: Vertex when GCP is configured and the
    deterministic fake locally. Explicit providers may also be selected through an encrypted,
    organization-scoped dashboard configuration.
    """

    AUTO = "auto"
    VERTEX = "vertex"
    OPENAI = "openai"
    GEMINI = "gemini"
    CUSTOM = "custom"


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
    # Access tokens are minted and verified by this service against the `users` table. There is no
    # external identity provider in the request path.
    auth_token_secret: SecretStr = SecretStr(LOCAL_DEV_TOKEN_SECRET)
    auth_access_token_ttl_seconds: int = Field(default=86400, ge=60, le=60 * 60 * 24 * 30)
    # Not secrets — the issuer/audience pair a token must carry to be accepted here.
    auth_token_issuer: str = "pourcast-api"  # noqa: S105
    auth_token_audience: str = "pourcast-api"  # noqa: S105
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
    serpapi_api_key: str | None = None
    ticketmaster_api_key: str | None = None
    eventbrite_api_key: str | None = None
    events_radius_km: int = 40
    events_window_days: int = 30
    events_refresh_hours: int = Field(default=48, ge=1, le=168)
    events_search_location: str = "Westford, Massachusetts, United States"
    events_timezone: str = "America/New_York"
    # Recipe search uses the same SerpApi credential as events, but is independently enabled and
    # never trusts a search snippet. An empty allowlist makes recipe content ineligible.
    recipe_discovery_enabled: bool = False
    recipe_trusted_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    recipe_fetch_timeout_seconds: float = Field(default=12.0, ge=1.0, le=30.0)
    recipe_search_max_results: int = Field(default=5, ge=1, le=10)

    # --- Vertex AI --------------------------------------------------------
    vertex_ai_location: str = "us-central1"
    vertex_ai_gemini_model: str = "gemini-2.5-flash"
    vertex_ai_image_location: str | None = None
    vertex_ai_image_model: str = "gemini-2.5-flash-image"
    # An API/authorization key is the no-ADC path used by Vertex Express Mode and the Gemini API.
    # Keep it separate from GEMINI_API_KEY: copy/stills may stay on OpenAI while motion uses Veo.
    vertex_ai_api_key: SecretStr | None = None
    vertex_ai_video_api_base: str = "https://generativelanguage.googleapis.com/v1beta"
    # Veo is intentionally a separate switch from the text/image provider. A shop may keep OpenAI
    # for copy and stills while routing motion through its own Vertex project.
    vertex_ai_video_model: str = ""
    vertex_output_bucket: str | None = None
    video_i2v_enabled: bool = False
    vertex_ai_video_resolution: str = "720p"
    vertex_ai_video_poll_interval_seconds: float = Field(default=15.0, ge=0.1, le=60.0)
    vertex_ai_video_poll_timeout_seconds: float = Field(default=900.0, gt=0, le=3600.0)
    video_i2v_max_attempts: int = Field(default=2, ge=1, le=3)
    video_label_fidelity_threshold: float = Field(default=0.78, ge=0.0, le=1.0)
    # Licensed audio is opt-in until a rights-reviewed manifest and files are mounted.
    video_audio_enabled: bool = False
    video_audio_library_dir: str | None = None
    video_audio_manifest: str = "manifest.json"
    video_audio_target_lufs: float = Field(default=-14.0, ge=-24.0, le=-8.0)
    video_audio_true_peak_db: float = Field(default=-1.0, ge=-6.0, le=0.0)
    video_audio_grid_tolerance_ms: int = Field(default=80, ge=20, le=250)
    llm_temperature: float = 0.7
    creative_renderer_api_key: str | None = None
    creative_renderer_url: str | None = None

    # --- AI provider fallbacks --------------------------------------------
    ai_provider: AIProvider = AIProvider.AUTO
    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_text_model: str = "gpt-5.6-sol"
    openai_image_model: str = "gpt-image-2"
    openai_image_size: str = "1024x1024"
    openai_image_quality: str = "medium"
    # Direct Gemini API. Vertex remains available separately for GCP-native deployments.
    gemini_api_key: SecretStr | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_text_model: str = "gemini-2.5-flash"
    gemini_image_model: str = "gemini-2.5-flash-image"
    # OpenAI-compatible endpoint for other providers.
    custom_ai_api_key: SecretStr | None = None
    custom_ai_base_url: str = ""
    custom_ai_text_model: str = ""
    custom_ai_image_model: str = ""
    # Optional encrypted per-organization service account is overlaid here at request time.
    vertex_service_account_json: SecretStr | None = None
    # Short-form video. `sora-2` is the standard tier and `sora-2-pro` the higher-quality, slower,
    # dearer one; both answer on the same `/videos` endpoint with the same polling contract.
    #
    # Left empty by default deliberately. Video is the slowest and most expensive call the product
    # makes, so an organization opts in by naming a model rather than discovering one on its bill.
    openai_video_model: str = ""
    # Vertical, because every destination for this clip is 9:16 — Reels, Stories, TikTok. A landscape
    # video letterboxed into a Reel throws away two thirds of the frame.
    openai_video_size: str = "720x1280"
    # The API accepts a small set of durations rather than a free integer; 4 / 8 / 12 are what
    # `sora-2` takes, and 8 seconds is the length a single-shot product film actually needs.
    openai_video_seconds: int = Field(default=8, ge=4, le=12)
    openai_video_poll_interval_seconds: float = Field(default=5.0, ge=0)
    openai_video_poll_timeout_seconds: float = Field(default=600.0, gt=0)
    # --- Character-led creative -------------------------------------------------------------
    #
    # Both of these put a *character* on screen, which is the highest-reach and highest-scrutiny
    # register available to an alcohol account. They are flags rather than hard-coded behaviour for
    # one reason: if a platform or a distributor objects, the fix has to be one environment variable
    # and a redeploy, not a code change.
    #
    # `video_character_motif` allows an anthropomorphised bottle. The advertising codes do not ban
    # characters outright — the ASA has cleared sardonic, adult-styled ones (Cobra Beer) while
    # banning cute and slapstick ones (Camden Town Brewery's "soft facial features and rounded
    # cheeks", Diageo's colourful parrot). `CHARACTER_RULES` is what keeps the generated character on
    # the cleared side of that line; it is not optional dressing.
    video_character_motif: bool = True
    # A photoreal, unsmiling, non-anthropomorphic animal. Separate flag because it fails differently:
    # video models pull hard toward adorable, and a generated clip cannot be edited afterwards.
    video_animal_motif: bool = False
    # Proposed category-specific relaxations. Part D requires every one to preserve today's strict
    # behavior until a human owner explicitly signs it off.
    video_allow_adult_hands: bool = False
    video_allow_professional_preparation_pours: bool = False
    video_allow_synthetic_adults: bool = False
    video_allow_bar_environments: bool = False
    video_allow_craving_framing: bool = False
    video_allow_real_person_spotlights: bool = False
    # A server-side directory, never accepted from an HTTP request. In local OpenAI mode the selected
    # product's SKU/Stock Code is resolved to <identifier>.(png|jpg|jpeg|webp) on demand.
    local_bottle_cutout_dir: str | None = None
    # Etched onto the store's branding asset inside generated creatives — "WESTFORD WINES AND
    # SPIRITS EST. 1978". Left empty, the plaque simply carries the store name.
    store_established_year: str = ""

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

    @field_validator("cors_origins", "recipe_trusted_domains", mode="before")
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
        if self.ai_provider is AIProvider.OPENAI and (
            self.openai_api_key is None or not self.openai_api_key.get_secret_value().strip()
        ):
            raise ValueError("Set OPENAI_API_KEY when AI_PROVIDER=openai")
        if self.ai_provider is AIProvider.OPENAI and not all(
            value.strip()
            for value in (self.openai_base_url, self.openai_text_model, self.openai_image_model)
        ):
            raise ValueError("Set OpenAI base URL, text model, and image model")
        if self.ai_provider is AIProvider.GEMINI and (
            self.gemini_api_key is None or not self.gemini_api_key.get_secret_value().strip()
        ):
            raise ValueError("Set GEMINI_API_KEY when AI_PROVIDER=gemini")
        if self.ai_provider is AIProvider.GEMINI and not all(
            value.strip()
            for value in (self.gemini_base_url, self.gemini_text_model, self.gemini_image_model)
        ):
            raise ValueError("Set Gemini base URL, text model, and image model")
        if self.ai_provider is AIProvider.CUSTOM:
            if (
                self.custom_ai_api_key is None
                or not self.custom_ai_api_key.get_secret_value().strip()
            ):
                raise ValueError("Set CUSTOM_AI_API_KEY when AI_PROVIDER=custom")
            if not all(
                value.strip()
                for value in (
                    self.custom_ai_base_url,
                    self.custom_ai_text_model,
                    self.custom_ai_image_model,
                )
            ):
                raise ValueError(
                    "Set CUSTOM_AI_BASE_URL, CUSTOM_AI_TEXT_MODEL, and CUSTOM_AI_IMAGE_MODEL "
                    "when AI_PROVIDER=custom"
                )
        if self.env is Environment.LOCAL:
            return self

        if self.auth_dev_bypass:
            raise ValueError(f"AUTH_DEV_BYPASS must be false when ENV={self.env}")
        if self.encryption_key == LOCAL_DEV_KEK:
            raise ValueError(
                f"ENCRYPTION_KEY is the public local development key; ENV={self.env} needs a real "
                "KEK from Secret Manager"
            )
        secret = self.auth_token_secret.get_secret_value()
        if secret == LOCAL_DEV_TOKEN_SECRET:
            raise ValueError(
                f"AUTH_TOKEN_SECRET is the public local development secret; ENV={self.env} needs a "
                "real secret from Secret Manager"
            )
        if len(secret.strip()) < MIN_TOKEN_SECRET_LENGTH:
            raise ValueError(
                f"AUTH_TOKEN_SECRET must be at least {MIN_TOKEN_SECRET_LENGTH} characters"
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
