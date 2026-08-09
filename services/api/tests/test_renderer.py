from __future__ import annotations

import base64

import httpx
import pytest

from app.modules.integrations.renderer import RenderRequest, VertexImageRenderer


def _request() -> RenderRequest:
    return RenderRequest(
        template_id="test",
        product_image_url=None,
        product_name="Store pick bourbon",
        price=None,
        theme_label="Weekend pick",
        disclaimer="21+ only. Please drink responsibly.",
        extra={"aspect_ratio": "1:1"},
    )


@pytest.mark.asyncio
async def test_gemini_renderer_uses_generate_content_and_reads_inline_image() -> None:
    image_bytes = b"fake-png"
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Here is the image."},
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(image_bytes).decode(),
                                    }
                                },
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        renderer = VertexImageRenderer(
            project="test-project",
            location="global",
            model="gemini-2.5-flash-image",
            client=client,
        )
        renderer._access_token = _fake_access_token  # type: ignore[method-assign]
        creative = await renderer.render(_request())

    assert creative.image_bytes == image_bytes
    assert creative.content_type == "image/png"
    assert calls[0].url == (
        "https://aiplatform.googleapis.com/v1/projects/test-project/locations/global/"
        "publishers/google/models/gemini-2.5-flash-image:generateContent"
    )
    assert calls[0].headers["authorization"] == "Bearer token"


@pytest.mark.asyncio
async def test_imagen_renderer_still_uses_predict() -> None:
    image_bytes = b"fake-png"
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "predictions": [
                    {
                        "bytesBase64Encoded": base64.b64encode(image_bytes).decode(),
                        "mimeType": "image/png",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        renderer = VertexImageRenderer(
            project="test-project",
            location="us-central1",
            model="imagen-3.0-generate-001",
            client=client,
        )
        renderer._access_token = _fake_access_token  # type: ignore[method-assign]
        creative = await renderer.render(_request())

    assert creative.image_bytes == image_bytes
    assert calls[0].url == (
        "https://us-central1-aiplatform.googleapis.com/v1/projects/test-project/locations/"
        "us-central1/publishers/google/models/imagen-3.0-generate-001:predict"
    )


async def _fake_access_token() -> str:
    return "token"
