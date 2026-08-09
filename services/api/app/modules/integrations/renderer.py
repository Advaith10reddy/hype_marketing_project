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
    """Vertex AI renderer for branded generated stills.

    Gemini image-generation models use `:generateContent` and return image bytes in
    `inlineData`; Imagen models use `:predict` and return `bytesBase64Encoded`. Supporting both
    keeps production flexible while access to individual Google media models varies by project/org.
    """

    name = "vertex-imagen"

    def __init__(
        self,
        *,
        project: str,
        location: str,
        model: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._project = project
        self._location = location
        self._model = model
        self._client = client

    @property
    def _base_endpoint(self) -> str:
        if self._location == "global":
            return "https://aiplatform.googleapis.com/v1"
        return f"https://{self._location}-aiplatform.googleapis.com/v1"

    @property
    def _publisher_model(self) -> str:
        return (
            f"projects/{self._project}/locations/{self._location}/publishers/google/models/"
            f"{self._model}"
        )

    @property
    def _imagen_endpoint(self) -> str:
        return f"{self._base_endpoint}/{self._publisher_model}:predict"

    @property
    def _gemini_endpoint(self) -> str:
        return f"{self._base_endpoint}/{self._publisher_model}:generateContent"

    async def _access_token(self) -> str:
        import anyio
        import google.auth
        from google.auth.transport.requests import Request

        def _refresh() -> str:
            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            credentials.refresh(Request())  # type: ignore[no-untyped-call]
            return str(credentials.token)

        return await anyio.to_thread.run_sync(_refresh)

    async def render(self, request: RenderRequest) -> RenderedCreative:
        if self._model.startswith("gemini-"):
            return await self._render_with_gemini(request)
        return await self._render_with_imagen(request)

    async def _render_with_imagen(self, request: RenderRequest) -> RenderedCreative:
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
        if self._client is not None:
            response = await self._client.post(
                self._imagen_endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    self._imagen_endpoint,
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
        if response.status_code >= 400:
            raise RuntimeError(
                "Vertex Imagen rejected the request: "
                f"{response.status_code} {_trim_response_text(response)}"
            )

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

    async def _render_with_gemini(self, request: RenderRequest) -> RenderedCreative:
        prompt = _gemini_image_prompt(request)
        token = await self._access_token()
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "candidateCount": 1,
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {"aspectRatio": request.extra.get("aspect_ratio", "1:1")},
            },
        }
        if self._client is not None:
            response = await self._client.post(
                self._gemini_endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
        else:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    self._gemini_endpoint,
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
        if response.status_code >= 400:
            raise RuntimeError(
                "Vertex Gemini image generation rejected the request: "
                f"{response.status_code} {_trim_response_text(response)}"
            )

        body = response.json()
        try:
            parts = body["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Vertex Gemini response did not include content parts") from exc

        for part in parts:
            inline_data = part.get("inlineData") or part.get("inline_data")
            if not inline_data:
                continue
            encoded = inline_data.get("data")
            if not encoded:
                continue
            return RenderedCreative(
                image_bytes=base64.b64decode(encoded),
                content_type=str(inline_data.get("mimeType") or "image/png"),
            )

        text_parts = [str(part["text"]) for part in parts if "text" in part]
        raise RuntimeError(
            "Vertex Gemini response did not include image bytes"
            + (f"; text response was: {' '.join(text_parts)[:500]}" if text_parts else "")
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


def _gemini_image_prompt(request: RenderRequest) -> str:
    return (
        f"{_imagen_prompt(request)} Generate one square social-media creative image. "
        "Return image output along with only a very short text note if needed."
    )


def _trim_response_text(response: httpx.Response) -> str:
    text = response.text.strip().replace("\n", " ")
    return text[:1000]


def get_creative_renderer(settings: Settings) -> CreativeRenderer:
    """Pick the renderer from config.

    With GCP configured, use Vertex Imagen. Otherwise keep the explicit null fallback for local dev.
    """
    if settings.gcp_project:
        return VertexImageRenderer(
            project=settings.gcp_project,
            location=settings.vertex_ai_image_location or settings.vertex_ai_location,
            model=settings.vertex_ai_image_model,
        )
    if not settings.creative_renderer_url or not settings.creative_renderer_api_key:
        return NullCreativeRenderer()

    logger.warning(
        "creative_renderer_configured_but_unimplemented",
        extra={"url": settings.creative_renderer_url},
    )
    return NullCreativeRenderer()
