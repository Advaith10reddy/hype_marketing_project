"""Vertex Veo image-to-video adapter.

The rest of the application plans a directed keyframe for every treatment beat. This adapter turns
that keyframe into frame zero of a real Veo clip, then polls the documented long-running operation
until the generated MP4 can be downloaded. It deliberately owns no story logic: callers provide the
observable event and camera move, and the adapter compiles only the motion contract.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import httpx

from app.modules.integrations.video import RenderedVideo, VideoRequest

logger = logging.getLogger(__name__)

_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
_DURATIONS = (4, 6, 8)
_CAMERA_CONTROLS = {
    "hold": "fixed",
    "push_in": "push_in",
    "pull_out": "pull_out",
    "pan_left": "pan_left",
    "pan_right": "pan_right",
    "tilt_up": "tilt_up",
    "tilt_down": "tilt_down",
}


class VertexVideoError(RuntimeError):
    """A request, operation, or download failed without exposing credentials."""


def _provider_duration(seconds: float) -> int:
    """Round an editorial duration up to a duration Veo accepts."""
    return next((value for value in _DURATIONS if seconds <= value), _DURATIONS[-1])


def build_vertex_motion_prompt(request: VideoRequest) -> str:
    """Compile a beat into a motion-only prompt; the supplied image already owns composition."""
    event = request.motion_event or request.visual_story or "controlled light moves through the set"
    camera = request.camera or "hold"
    return " ".join(
        (
            "Use the supplied image as the exact first frame of one continuous shot.",
            f"Observable event: {event}.",
            f"Camera: {camera.replace('_', ' ')} only.",
            "Preserve the hero product's silhouette, cap, glass, liquid level, label, logo, colours, "
            "and every visible packaging detail throughout the clip.",
            "The product remains one rigid physical object; surrounding light, liquid, ice, vapour, "
            "condensation, garnish, or props may move only as the event requires.",
            "No cut, transition, scene change, duplicate product, morphing, generated typography, "
            "caption, watermark, price, or new packaging text.",
        )
    )


class VertexVeoVideoRenderer:
    """Generate text-to-video or first-frame-conditioned clips through Vertex Veo."""

    name = "vertex-veo"

    def __init__(
        self,
        *,
        project: str,
        location: str,
        model: str,
        output_bucket: str,
        resolution: str = "720p",
        poll_interval_seconds: float = 15.0,
        poll_timeout_seconds: float = 900.0,
        fidelity_threshold: float = 0.78,
        max_attempts: int = 2,
        service_account_json: str | None = None,
        client: httpx.AsyncClient | None = None,
        access_token: str | None = None,
        gcs_downloader: Callable[[str], Awaitable[bytes]] | None = None,
    ) -> None:
        if not all(value.strip() for value in (project, location, model, output_bucket)):
            raise ValueError("Vertex video requires project, location, model, and output bucket")
        if resolution not in {"720p", "1080p"}:
            raise ValueError("Vertex video resolution must be 720p or 1080p")
        self._project = project.strip()
        self._location = location.strip()
        self._model = model.strip()
        self._output_bucket = output_bucket.strip()
        self._resolution = resolution
        self._poll_interval = poll_interval_seconds
        self._poll_timeout = poll_timeout_seconds
        self.fidelity_threshold = fidelity_threshold
        self.max_attempts = max_attempts
        self._service_account_json = service_account_json
        self._client = client
        self._static_access_token = access_token
        self._gcs_downloader = gcs_downloader
        self._credentials: Any | None = None
        self._token_lock = asyncio.Lock()

    @property
    def _api_root(self) -> str:
        if self._location == "global":
            return "https://aiplatform.googleapis.com/v1"
        return f"https://{self._location}-aiplatform.googleapis.com/v1"

    @property
    def _model_path(self) -> str:
        return (
            f"projects/{self._project}/locations/{self._location}/publishers/google/models/"
            f"{self._model}"
        )

    def _new_storage_uri(self) -> str:
        root = self._output_bucket
        if not root.startswith("gs://"):
            root = f"gs://{root}"
        return f"{root.rstrip('/')}/pourcast-video/{uuid.uuid4()}/"

    async def _access_token(self) -> str:
        if self._static_access_token:
            return self._static_access_token

        async with self._token_lock:
            import google.auth
            from google.auth.transport.requests import Request

            if self._credentials is None:
                if self._service_account_json:
                    from google.oauth2 import service_account

                    self._credentials = service_account.Credentials.from_service_account_info(  # type: ignore[no-untyped-call]
                        json.loads(self._service_account_json), scopes=_SCOPES
                    )
                else:
                    self._credentials, _ = google.auth.default(scopes=_SCOPES)  # type: ignore[no-untyped-call]

            credentials = self._credentials
            if not credentials.valid or credentials.expired or not credentials.token:
                await anyio.to_thread.run_sync(credentials.refresh, Request())
            token = str(credentials.token or "").strip()
            if not token:
                raise VertexVideoError("Vertex authentication returned no access token")
            return token

    async def _post(self, client: httpx.AsyncClient, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                response = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {await self._access_token()}"},
                    json=payload,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    response.raise_for_status()
                if response.is_error:
                    detail = " ".join(response.text.strip().split())[:500]
                    raise VertexVideoError(
                        f"Vertex video request failed ({response.status_code}): {detail}"
                    )
                body = response.json()
                if not isinstance(body, dict):
                    raise VertexVideoError("Vertex video returned a non-object response")
                return body
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_error = exc
                if attempt == 3:
                    break
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
        raise VertexVideoError("Vertex video request failed after retries") from last_error

    async def _download_gcs(self, uri: str) -> bytes:
        if self._gcs_downloader is not None:
            return await self._gcs_downloader(uri)

        if not uri.startswith("gs://") or "/" not in uri[5:]:
            raise VertexVideoError("Vertex returned an invalid Cloud Storage URI")
        bucket_name, object_name = uri[5:].split("/", 1)

        def download() -> bytes:
            from google.cloud import storage

            client = storage.Client(project=self._project, credentials=self._credentials)
            return bytes(client.bucket(bucket_name).blob(object_name).download_as_bytes())

        data = await anyio.to_thread.run_sync(download)
        if not data:
            raise VertexVideoError("Vertex generated an empty video object")
        return data

    @staticmethod
    def _result_video(response: dict[str, Any]) -> tuple[str | None, bytes | None, str]:
        videos = response.get("videos")
        if isinstance(videos, list) and videos and isinstance(videos[0], dict):
            item = videos[0]
            encoded = item.get("bytesBase64Encoded")
            if isinstance(encoded, str) and encoded:
                return None, base64.b64decode(encoded), str(item.get("mimeType") or "video/mp4")
            uri = item.get("gcsUri")
            if isinstance(uri, str) and uri:
                return uri, None, str(item.get("mimeType") or "video/mp4")

        uris = response.get("gcsUris")
        if isinstance(uris, list) and uris and isinstance(uris[0], str):
            return uris[0], None, "video/mp4"
        raise VertexVideoError("Vertex completed without a generated video")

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
                raise VertexVideoError("Vertex first frame must be PNG or JPEG")
            instance["image"] = {
                "bytesBase64Encoded": base64.b64encode(request.first_frame_data).decode("ascii"),
                "mimeType": mime_type,
            }
            instance["cameraControl"] = _CAMERA_CONTROLS.get(request.camera or "hold", "fixed")

        provider_seconds = _provider_duration(float(request.seconds))
        payload = {
            "instances": [instance],
            "parameters": {
                "storageUri": self._new_storage_uri(),
                "sampleCount": 1,
                "durationSeconds": provider_seconds,
                "aspectRatio": "9:16" if request.size == "720x1280" else "16:9",
                "resolution": self._resolution,
                "personGeneration": request.person_generation or "dont_allow",
                "negativePrompt": request.negative_prompt,
                "enhancePrompt": False,
                "generateAudio": False,
                "task": "imageToVideo" if first_frame else "textToVideo",
            },
        }
        start_url = f"{self._api_root}/{self._model_path}:predictLongRunning"
        fetch_url = f"{self._api_root}/{self._model_path}:fetchPredictOperation"

        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=httpx.Timeout(60.0))
        try:
            started = await self._post(client, start_url, payload)
            operation_name = started.get("name")
            if not isinstance(operation_name, str) or not operation_name:
                raise VertexVideoError("Vertex did not return an operation name")

            deadline = time.monotonic() + self._poll_timeout
            operation = started
            while not operation.get("done"):
                if time.monotonic() >= deadline:
                    raise VertexVideoError("Vertex video operation timed out")
                await asyncio.sleep(self._poll_interval)
                operation = await self._post(
                    client, fetch_url, {"operationName": operation_name}
                )

            if isinstance(operation.get("error"), dict):
                error = operation["error"]
                raise VertexVideoError(
                    f"Vertex video operation failed: {str(error.get('message') or 'unknown')[:500]}"
                )
            response = operation.get("response")
            if not isinstance(response, dict):
                raise VertexVideoError("Vertex video operation completed without a response")
            uri, inline, content_type = self._result_video(response)
            data = inline if inline is not None else await self._download_gcs(str(uri))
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
        """Generate a whole text-to-video fallback when no keyframe plan is possible."""
        return await self._generate(request, first_frame=False)

    async def render_from_image(self, request: VideoRequest) -> RenderedVideo:
        """Generate one treatment beat from its exact directed first frame."""
        return await self._generate(request, first_frame=True)


__all__ = [
    "VertexVeoVideoRenderer",
    "VertexVideoError",
    "build_vertex_motion_prompt",
]
