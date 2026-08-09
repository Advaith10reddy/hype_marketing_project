from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.modules.integrations.models import ConfiguredAIProvider


class AIConfigurationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: ConfiguredAIProvider
    environment_provider: str
    openai_api_key_configured: bool
    openai_base_url: str
    openai_text_model: str
    openai_image_model: str
    openai_image_quality: str
    gemini_api_key_configured: bool
    gemini_base_url: str
    gemini_text_model: str
    gemini_image_model: str
    vertex_project: str
    vertex_location: str
    vertex_text_model: str
    vertex_image_model: str
    vertex_auth_mode: str
    custom_api_key_configured: bool
    custom_base_url: str
    custom_text_model: str
    custom_image_model: str
    local_bottle_cutout_dir: str


class AIConfigurationUpdate(BaseModel):
    provider: ConfiguredAIProvider
    openai_api_key: str | None = Field(default=None, max_length=8192)
    clear_openai_api_key: bool = False
    openai_base_url: str | None = Field(default=None, max_length=500)
    openai_text_model: str | None = Field(default=None, max_length=120)
    openai_image_model: str | None = Field(default=None, max_length=120)
    openai_image_quality: str | None = Field(default=None, max_length=30)
    gemini_api_key: str | None = Field(default=None, max_length=8192)
    clear_gemini_api_key: bool = False
    gemini_base_url: str | None = Field(default=None, max_length=500)
    gemini_text_model: str | None = Field(default=None, max_length=120)
    gemini_image_model: str | None = Field(default=None, max_length=120)
    vertex_project: str | None = Field(default=None, max_length=200)
    vertex_location: str | None = Field(default=None, max_length=120)
    vertex_text_model: str | None = Field(default=None, max_length=120)
    vertex_image_model: str | None = Field(default=None, max_length=120)
    vertex_service_account_json: str | None = Field(default=None, max_length=32768)
    clear_vertex_service_account: bool = False
    custom_api_key: str | None = Field(default=None, max_length=8192)
    clear_custom_api_key: bool = False
    custom_base_url: str | None = Field(default=None, max_length=500)
    custom_text_model: str | None = Field(default=None, max_length=120)
    custom_image_model: str | None = Field(default=None, max_length=120)
    local_bottle_cutout_dir: str | None = Field(default=None, max_length=1000)
