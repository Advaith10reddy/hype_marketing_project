"""API-key-authenticated Veo image-to-video integration.

This is the local/Express-mode counterpart to :mod:`vertex_video`. It uses Google's documented
``predictLongRunning`` contract, supplies each directed keyframe as the first frame, polls the
operation, and downloads the resulting MP4. No project ID, ADC installation, or GCS bucket is
required for this route.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.modules.integrations.vertex_video import (
    VertexVideoError,
    _provider_duration,
    build_vertex_motion_prompt,
)
from app.modules.integrations.video import RenderedVideo, VideoRequest

_OPERATION_NAME = re.compile(r"^(?:models/[^/]+/)?operations/[A-Za-z0-9._~-]+$")


def _trusted_google_download_host(host: str | None) -> bool:
    return bool(
        host
        and (
            host == "googleapis.com"
            or host.endswith(".googleapis.com")
            or host == "googleusercontent.com"
            or host.endswith(".googleusercontent.com")
        )
    )


class GoogleVeoApiKeyRenderer:
    """Generate Veo clips through the key-authenticated Gemini/Vertex API surface."""

    name = "google-veo-api-key"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        api_base: str = "https://generativelanguage.googleapis.com/v1beta",
        resolution: str = "720p",
        poll_interval_seconds: float = 15.0,
        poll_timeout_seconds: float = 900.0,
        fidelity_threshold: float = 0.78,
        max_attempts: int = 2,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip() or not model.strip():
            raise ValueError("Google Veo video requires an API key and model")
        parsed_base = urlparse(api_base.strip())
        if parsed_base.scheme != "https" or not parsed_base.netloc:
            raise ValueError("Google Veo API base must be an HTTPS URL")
        if resolution not in {"720p", "1080p"}:
            raise ValueError("Google Veo resolution must be 720p or 1080p")

        self._api_key = api_key.strip()
        self._api_base = api_base.rstrip("/")
        self._model = model.strip()
        self._resolution = resolution
        self._poll_interval = poll_interval_seconds
        self._poll_timeout = poll_timeout_seconds
        self.fidelity_threshold = fidelity_threshold
        self.max_attempts = max_attempts
        self._client = client

    @property
    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._api_key}

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                response = await client.request(
                    method,
                    url,
                    headers=self._headers,
                    json=payload,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    response.raise_for_status()
                if response.is_error:
                    detail = " ".join(response.text.strip().split())[:500]
                    raise VertexVideoError(
                        f"Google Veo request failed ({response.status_code}): {detail}"
                    )
                body = response.json()
                if not isinstance(body, dict):
                    raise VertexVideoError("Google Veo returned a non-object response")
                return body
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_error = exc
                if attempt == 3:
                    break
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
        raise VertexVideoError("Google Veo request failed after retries") from last_error

    @staticmethod
    def _video_result(operation: dict[str, Any]) -> tuple[str, str]:
        response = operation.get("response")
        if not isinstance(response, dict):
            raise VertexVideoError("Google Veo operation completed without a response")

        generate_response = response.get("generateVideoResponse")
        if isinstance(generate_response, dict):
            samples = generate_response.get("generatedSamples")
            if isinstance(samples, list) and samples and isinstance(samples[0], dict):
                video = samples[0].get("video")
                if isinstance(video, dict) and isinstance(video.get("uri"), str):
                    return str(video["uri"]), str(video.get("mimeType") or "video/mp4")

        videos = response.get("generatedVideos")
        if isinstance(videos, list) and videos and isinstance(videos[0], dict):
            video = videos[0].get("video")
            if isinstance(video, dict) and isinstance(video.get("uri"), str):
                return str(video["uri"]), str(video.get("mimeType") or "video/mp4")
        raise VertexVideoError("Google Veo completed without a generated video")

    async def _download(self, client: httpx.AsyncClient, uri: str) -> bytes:
        parsed = urlparse(uri)
        if parsed.scheme != "https" or not _trusted_google_download_host(parsed.hostname):
            raise VertexVideoError("Google Veo returned an untrusted video download URL")

        response = await client.get(uri, headers=self._headers, follow_redirects=False)
        for _ in range(5):
            if not response.is_redirect:
                break
            location = response.headers.get("location")
            if not location:
                raise VertexVideoError("Google Veo download redirect had no location")
            next_url = urljoin(str(response.url), location)
            next_host = urlparse(next_url).hostname
            if not _trusted_google_download_host(next_host):
                raise VertexVideoError("Google Veo download redirected to an untrusted host")
            # Signed storage URLs do not need the API key; never forward it away from the API host.
            headers = self._headers if next_host == "generativelanguage.googleapis.com" else {}
            response = await client.get(next_url, headers=headers, follow_redirects=False)
        response.raise_for_status()
        if not response.content:
            raise VertexVideoError("Google Veo generated an empty video")
        return bytes(response.content)

    async def _generate(self, request: VideoRequest, *, first_frame: bool) -> RenderedVideo:
        prompt = build_vertex_motion_prompt(request) if first_frame else request.prompt_override
        if not prompt:
            from app.modules.integrations.video import build_video_prompt

            prompt = build_video_prompt(request)

        instance: dict[str, Any] = {"prompt": prompt}
        if first_frame:
            if not request.first_frame_data:
                raise VertexVideoError("First-frame video generation requires image bytes")
            mime_type = request.first_frame_content_type or "image/png"
            if mime_type not in {"image/png", "image/jpeg"}:
                raise VertexVideoError("Google Veo first frame must be PNG or JPEG")
            # The current Google Gen AI SDK serializes `Image.image_bytes` to this prediction
            # shape. `inlineData` is used by generateContent, but Veo predictLongRunning rejects it.
            instance["image"] = {
                "bytesBase64Encoded": base64.b64encode(request.first_frame_data).decode("ascii"),
                "mimeType": mime_type,
            }

        provider_seconds = _provider_duration(float(request.seconds))
        parameters: dict[str, Any] = {
            "durationSeconds": provider_seconds,
            "aspectRatio": "9:16" if request.size == "720x1280" else "16:9",
            "resolution": self._resolution,
            "negativePrompt": request.negative_prompt,
        }
        # Veo 3.1 currently rejects `dont_allow` for I2V. The no-person rule remains in both the
        # positive and negative prompts, and every generated clip still requires human review.
        if request.person_generation in {"allow_adult", "allow_all"}:
            parameters["personGeneration"] = request.person_generation

        payload = {"instances": [instance], "parameters": parameters}
        start_url = f"{self._api_base}/models/{self._model}:predictLongRunning"

        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=httpx.Timeout(120.0))
        try:
            operation = await self._request_json(client, "POST", start_url, payload=payload)
            operation_name = operation.get("name")
            if not isinstance(operation_name, str) or not _OPERATION_NAME.fullmatch(operation_name):
                raise VertexVideoError("Google Veo did not return a valid operation name")

            deadline = time.monotonic() + self._poll_timeout
            while not operation.get("done"):
                if time.monotonic() >= deadline:
                    raise VertexVideoError("Google Veo video operation timed out")
                await asyncio.sleep(self._poll_interval)
                operation = await self._request_json(
                    client, "GET", f"{self._api_base}/{operation_name}"
                )

            if isinstance(operation.get("error"), dict):
                message = str(operation["error"].get("message") or "unknown")[:500]
                raise VertexVideoError(f"Google Veo video operation failed: {message}")
            video_uri, content_type = self._video_result(operation)
            data = await self._download(client, video_uri)
        finally:
            if owns_client:
                await client.aclose()

        return RenderedVideo(
            data=data,
            content_type=content_type,
            model=self._model,
            prompt=prompt,
            seconds=provider_seconds,
            size=request.size,
            external_id=operation_name,
        )

    async def render(self, request: VideoRequest) -> RenderedVideo:
        return await self._generate(request, first_frame=False)

    async def render_from_image(self, request: VideoRequest) -> RenderedVideo:
        return await self._generate(request, first_frame=True)


__all__ = ["GoogleVeoApiKeyRenderer"]
