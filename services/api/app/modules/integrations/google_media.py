"""Gemini API and Vertex Gemini media clients for the shared directed-social renderer."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ExternalServiceError
from app.modules.integrations.audit import record_call
from app.modules.integrations.models import ExternalService
from app.modules.integrations.openai_media import GeneratedMedia

REQUEST_TIMEOUT_SECONDS = 180.0


class GoogleMediaError(ExternalServiceError):
    code = "google_media_error"


class GoogleMediaClient:
    """One generateContent transport supporting Gemini API keys and Vertex authentication."""

    def __init__(
        self,
        *,
        text_model: str,
        image_model: str,
        api_key: str | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        project: str | None = None,
        location: str = "us-central1",
        service_account_json: str | None = None,
        session: AsyncSession | None = None,
        organization_id: uuid.UUID | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._text_model = text_model
        self._image_model = image_model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._project = project
        self._location = location
        self._service_account_json = service_account_json
        self._session = session
        self._organization_id = organization_id
        self._client = client

    @property
    def provider_name(self) -> str:
        return "vertex" if self._project else "gemini"

    def _endpoint(self, model: str) -> str:
        if self._project:
            root = (
                "https://aiplatform.googleapis.com/v1"
                if self._location == "global"
                else f"https://{self._location}-aiplatform.googleapis.com/v1"
            )
            return (
                f"{root}/projects/{self._project}/locations/{self._location}/publishers/google/"
                f"models/{model}:generateContent"
            )
        return f"{self._base_url}/models/{model}:generateContent"

    async def _headers(self) -> dict[str, str]:
        if self._project:
            return {"Authorization": f"Bearer {await self._access_token()}"}
        if not self._api_key:
            raise GoogleMediaError("Gemini API key is not configured")
        return {"x-goog-api-key": self._api_key}

    async def _access_token(self) -> str:
        import anyio
        import google.auth
        from google.auth.transport.requests import Request

        service_account_json = self._service_account_json

        def _refresh() -> str:
            if service_account_json:
                from google.oauth2 import service_account

                info = json.loads(service_account_json)
                credentials = service_account.Credentials.from_service_account_info(  # type: ignore[no-untyped-call]
                    info, scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            else:
                credentials, _ = google.auth.default(
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            credentials.refresh(Request())
            return str(credentials.token)

        return await anyio.to_thread.run_sync(_refresh)

    @asynccontextmanager
    async def _audit(self, purpose: str, model: str) -> AsyncIterator[Any]:
        if self._session is None or self._organization_id is None:
            yield None
            return
        async with record_call(
            self._session,
            organization_id=self._organization_id,
            service=ExternalService.RENDERER,
            endpoint=f"{self.provider_name}/{model}/{purpose}",
            request_summary={"model": model},
        ) as call:
            yield call

    async def _generate(
        self, *, model: str, payload: dict[str, Any], purpose: str
    ) -> dict[str, Any]:
        try:
            async with self._audit(purpose, model) as call:
                headers = await self._headers()
                if self._client is not None:
                    response = await self._client.post(
                        self._endpoint(model), json=payload, headers=headers
                    )
                else:
                    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                        response = await client.post(
                            self._endpoint(model), json=payload, headers=headers
                        )
                if call is not None:
                    call.response_status = response.status_code
                if response.status_code >= 400:
                    raise GoogleMediaError(
                        f"{self.provider_name.title()} rejected the generation request",
                        detail={"status": response.status_code},
                    )
                body = response.json()
                if not isinstance(body, dict):
                    raise GoogleMediaError("Google returned an invalid generation response")
                return body
        except GoogleMediaError:
            raise
        except (httpx.HTTPError, ValueError, json.JSONDecodeError) as exc:
            raise GoogleMediaError(f"Could not reach {self.provider_name.title()}") from exc

    async def plan_creative(
        self,
        prompt: str,
        *,
        image_bytes: bytes,
        image_content_type: str,
    ) -> dict[str, Any]:
        body = await self._generate(
            model=self._text_model,
            purpose="plan_creative",
            payload={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": prompt},
                            {
                                "inlineData": {
                                    "mimeType": image_content_type,
                                    "data": base64.b64encode(image_bytes).decode(),
                                }
                            },
                        ],
                    }
                ],
                "generationConfig": {
                    "temperature": 0.8,
                    "responseMimeType": "application/json",
                },
            },
        )
        text = self._first_text(body)
        try:
            result = json.loads(text)
        except json.JSONDecodeError as exc:
            raise GoogleMediaError("Gemini returned invalid creative direction JSON") from exc
        if not isinstance(result, dict):
            raise GoogleMediaError("Gemini returned an invalid creative direction")
        return result

    async def edit_image(
        self,
        prompt: str,
        *,
        image_bytes: bytes,
        image_content_type: str,
        mask_bytes: bytes | None = None,
        size: str | None = None,
        filename: str = "product-reference.png",
    ) -> GeneratedMedia:
        del filename
        parts: list[dict[str, Any]] = [
            {
                "text": (
                    "The first image is the locked product/layout reference. The optional second "
                    "image is its protection mask: preserve every opaque product pixel. " + prompt
                )
            },
            {
                "inlineData": {
                    "mimeType": image_content_type,
                    "data": base64.b64encode(image_bytes).decode(),
                }
            },
        ]
        if mask_bytes:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": "image/png",
                        "data": base64.b64encode(mask_bytes).decode(),
                    }
                }
            )
        body = await self._generate(
            model=self._image_model,
            purpose="edit_image",
            payload={
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {
                    "responseModalities": ["TEXT", "IMAGE"],
                    "imageConfig": {"aspectRatio": _aspect_ratio(size)},
                },
            },
        )
        data, content_type = self._first_image(body)
        return GeneratedMedia(data=data, content_type=content_type, model=self._image_model)

    async def generate_image(self, prompt: str, *, size: str | None = None) -> GeneratedMedia:
        body = await self._generate(
            model=self._image_model,
            purpose="generate_image",
            payload={
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["TEXT", "IMAGE"],
                    "imageConfig": {"aspectRatio": _aspect_ratio(size)},
                },
            },
        )
        data, content_type = self._first_image(body)
        return GeneratedMedia(data=data, content_type=content_type, model=self._image_model)

    @staticmethod
    def _parts(body: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            parts = body["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GoogleMediaError("Gemini response did not include content parts") from exc
        return [part for part in parts if isinstance(part, dict)]

    @classmethod
    def _first_text(cls, body: dict[str, Any]) -> str:
        for part in cls._parts(body):
            if isinstance(part.get("text"), str):
                return str(part["text"])
        raise GoogleMediaError("Gemini response did not include text")

    @classmethod
    def _first_image(cls, body: dict[str, Any]) -> tuple[bytes, str]:
        for part in cls._parts(body):
            inline = part.get("inlineData") or part.get("inline_data")
            if not isinstance(inline, dict) or not isinstance(inline.get("data"), str):
                continue
            try:
                data = base64.b64decode(inline["data"], validate=True)
            except ValueError as exc:
                raise GoogleMediaError("Gemini returned invalid image bytes") from exc
            if data:
                return data, str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
        raise GoogleMediaError("Gemini response did not include image bytes")


def _aspect_ratio(size: str | None) -> str:
    if not size or "x" not in size:
        return "1:1"
    try:
        width, height = (int(value) for value in size.lower().split("x", 1))
    except ValueError:
        return "1:1"
    ratio = width / max(height, 1)
    if ratio < 0.64:
        return "9:16"
    if ratio < 0.9:
        return "4:5"
    if ratio > 1.5:
        return "16:9"
    return "1:1"
