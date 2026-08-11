from __future__ import annotations

import base64
import json

import httpx

from app.core.config import Settings
from app.modules.integrations.google_media import GoogleMediaClient
from app.modules.integrations.llm import GeminiAPILLMClient
from app.modules.integrations.renderer import (
    OpenAISocialRenderer,
    VertexImageRenderer,
    get_creative_renderer,
)


async def test_gemini_llm_uses_api_key_and_validates_post_copy() -> None:
    calls: list[httpx.Request] = []
    post = {
        "caption": "A polished bottle feature. 21+ only. Please drink responsibly.",
        "hook": "An occasion-ready bottle",
        "hashtags": ["#DrinkResponsibly"],
        "first_comment": "#DrinkResponsibly",
        "cta": "Visit us this week.",
        "engagement_type": "none",
        "rationale": "The angle connects the product to the occasion.",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(post)}]}, "finishReason": "STOP"}
                ],
                "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 40},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = GeminiAPILLMClient(
            api_key="gemini-key",
            base_url="https://generativelanguage.googleapis.test/v1beta",
            model="gemini-test",
            temperature=0.7,
            client=client,
        )
        result = await llm.generate_post("system rules", "store data")

    assert result.post.hook == "An occasion-ready bottle"
    assert result.usage.input_tokens == 90
    assert calls[0].headers["x-goog-api-key"] == "gemini-key"
    assert calls[0].url == (
        "https://generativelanguage.googleapis.test/v1beta/models/gemini-test:generateContent"
    )
    payload = json.loads(calls[0].content)
    assert payload["systemInstruction"]["parts"][0]["text"] == "system rules"
    assert payload["generationConfig"]["responseMimeType"] == "application/json"


async def test_gemini_media_supports_visual_direction_and_reference_editing() -> None:
    calls: list[httpx.Request] = []
    generated = b"gemini-generated-image"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("gemini-text:generateContent"):
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "concept_title": "Holiday amber",
                                                "archetype": "editorial_magazine",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Created."},
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(generated).decode(),
                                    }
                                },
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        media = GoogleMediaClient(
            api_key="gemini-key",
            base_url="https://generativelanguage.googleapis.test/v1beta",
            text_model="gemini-text",
            image_model="gemini-image",
            client=client,
        )
        direction = await media.plan_creative(
            "Design around this exact bottle",
            image_bytes=b"bottle-cutout",
            image_content_type="image/png",
        )
        image = await media.edit_image(
            "Build the holiday environment",
            image_bytes=b"locked-reference",
            image_content_type="image/png",
            mask_bytes=b"protection-mask",
            size="1088x1360",
        )

    assert direction["concept_title"] == "Holiday amber"
    assert image.data == generated
    assert all(call.headers["x-goog-api-key"] == "gemini-key" for call in calls)
    plan_payload = json.loads(calls[0].content)
    assert (
        plan_payload["contents"][0]["parts"][1]["inlineData"]["data"]
        == base64.b64encode(b"bottle-cutout").decode()
    )
    edit_payload = json.loads(calls[1].content)
    assert len(edit_payload["contents"][0]["parts"]) == 3
    assert edit_payload["generationConfig"]["imageConfig"]["aspectRatio"] == "4:5"


def test_gemini_and_vertex_use_the_shared_directed_social_renderer() -> None:
    gemini = get_creative_renderer(
        Settings(env="local", ai_provider="gemini", gemini_api_key="gemini-key")
    )
    vertex = get_creative_renderer(
        Settings(env="local", ai_provider="vertex", gcp_project="test-project")
    )

    assert isinstance(gemini, OpenAISocialRenderer)
    assert gemini.name == "gemini-social"
    assert isinstance(vertex, OpenAISocialRenderer)
    assert vertex.name == "vertex-social"


def test_vertex_imagen_model_routes_to_the_predict_renderer() -> None:
    """An Imagen model cannot serve `:generateContent`, so it must not reach the directed renderer."""
    renderer = get_creative_renderer(
        Settings(
            env="local",
            ai_provider="vertex",
            gcp_project="test-project",
            vertex_ai_image_model="imagen-4.0-generate-001",
        )
    )

    assert isinstance(renderer, VertexImageRenderer)
    assert renderer.name == "vertex-imagen"
