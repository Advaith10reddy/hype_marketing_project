"""Templated creative rendering.

`04-EXTERNAL-INTEGRATIONS.md` prefers branded templates over raw AI image generation for retail
product posts: consistent, on-brand, and repeatable.

The hard rule (`PHASE-2` gotchas): **a templated creative may only be built from cleared inputs.**
Compositing an unverified product photo into a branded frame does not launder its rights — the output
would be just as unpublishable, only harder to notice.
"""

from __future__ import annotations

import base64
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)
REQUEST_TIMEOUT_SECONDS = 120.0


@dataclass(slots=True)
class RenderRequest:
    template_id: str
    #: Only ever populated from an asset whose rights_status is `cleared`.
    product_image_url: str | None
    product_name: str
    price: str | None
    theme_label: str | None
    disclaimer: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RenderedCreative:
    image_bytes: bytes
    content_type: str
    width: int | None = None
    height: int | None = None


class CreativeRenderer(ABC):
    """Interface for the templating service."""

    name: str

    @abstractmethod
    async def render(self, request: RenderRequest) -> RenderedCreative:
        """Produce a branded image from cleared inputs."""


class NullCreativeRenderer(CreativeRenderer):
    """What runs when no renderer is configured.

    Raises rather than returning something unusable: the caller treats "no renderer" as "fall back to
    a library asset", which is the correct behaviour and keeps the failure explicit.
    """

    name = "none"

    async def render(self, request: RenderRequest) -> RenderedCreative:
        raise NotImplementedError(
            "No creative renderer is configured. Set CREATIVE_RENDERER_URL and "
            "CREATIVE_RENDERER_API_KEY, or attach a cleared asset from the library instead."
        )


class VertexImageRenderer(CreativeRenderer):
    """Vertex AI Imagen renderer for branded generated stills."""

    name = "vertex-imagen"

    def __init__(self, *, project: str, location: str, model: str) -> None:
        self._project = project
        self._location = location
        self._model = model

    @property
    def _endpoint(self) -> str:
        return (
            f"https://{self._location}-aiplatform.googleapis.com/v1/projects/{self._project}"
            f"/locations/{self._location}/publishers/google/models/{self._model}:predict"
        )

    async def _access_token(self) -> str:
        import anyio
        import google.auth
        from google.auth.transport.requests import Request

        def _refresh() -> str:
            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            credentials.refresh(Request())
            return str(credentials.token)

        return await anyio.to_thread.run_sync(_refresh)

    async def render(self, request: RenderRequest) -> RenderedCreative:
        prompt = _imagen_prompt(request)
        token = await self._access_token()
        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": request.extra.get("aspect_ratio", "1:1"),
                "safetyFilterLevel": "block_some",
                "personGeneration": "dont_allow",
            },
        }
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                self._endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code >= 400:
            raise RuntimeError(f"Vertex Imagen rejected the request: {response.status_code}")

        body = response.json()
        try:
            prediction = body["predictions"][0]
            encoded = prediction["bytesBase64Encoded"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Vertex Imagen response did not include image bytes") from exc
        return RenderedCreative(
            image_bytes=base64.b64decode(encoded),
            content_type=str(prediction.get("mimeType") or "image/png"),
            width=prediction.get("width"),
            height=prediction.get("height"),
        )


def _imagen_prompt(request: RenderRequest) -> str:
    pieces = [
        "Create a polished retail social media image for a liquor store.",
        f"Product: {request.product_name}.",
    ]
    if request.price:
        pieces.append(f"Price shown subtly: {request.price}.")
    if request.theme_label:
        pieces.append(f"Theme: {request.theme_label}.")
    pieces.append(f"Include responsible alcohol context: {request.disclaimer}.")
    pieces.append("No people, no minors, no intoxication, no drinking while driving.")
    return " ".join(pieces)


def get_creative_renderer(settings: Settings) -> CreativeRenderer:
    """Pick the renderer from config.

    With GCP configured, use Vertex Imagen. Otherwise keep the explicit null fallback for local dev.
    """
    if settings.gcp_project:
        return VertexImageRenderer(
            project=settings.gcp_project,
            location=settings.vertex_ai_location,
            model=settings.vertex_ai_image_model,
        )
    if not settings.creative_renderer_url or not settings.creative_renderer_api_key:
        return NullCreativeRenderer()

    logger.warning(
        "creative_renderer_configured_but_unimplemented",
        extra={"url": settings.creative_renderer_url},
    )
    return NullCreativeRenderer()
