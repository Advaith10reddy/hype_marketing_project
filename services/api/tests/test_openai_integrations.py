from __future__ import annotations

import base64
import json

import httpx

from app.modules.integrations.llm import OpenAIResponsesLLMClient
from app.modules.integrations.openai_media import OpenAIMediaClient


async def test_openai_responses_client_returns_validated_post_copy() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        post = {
            "caption": "A polished bottle feature. 21+ only. Please drink responsibly.",
            "hook": "An occasion-ready bottle",
            "hashtags": ["#DrinkResponsibly"],
            "first_comment": "#DrinkResponsibly",
            "cta": "Visit us this week.",
            "engagement_type": "none",
            "rationale": "The angle connects the product to the occasion.",
        }
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps(post)}],
                    }
                ],
                "usage": {"input_tokens": 100, "output_tokens": 60},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = OpenAIResponsesLLMClient(
            api_key="test-key",
            base_url="https://api.openai.test/v1",
            model="gpt-test",
            client=client,
        )
        result = await llm.generate_post("system rules", "store data")

    assert result.post.hook == "An occasion-ready bottle"
    assert result.usage.input_tokens == 100
    assert calls[0].url == "https://api.openai.test/v1/responses"
    assert calls[0].headers["authorization"] == "Bearer test-key"
    payload = json.loads(calls[0].content)
    assert payload["text"]["format"] == {"type": "json_object"}
    assert payload["input"][0] == {"role": "system", "content": "system rules"}


async def test_openai_image_client_requests_a_background_with_configured_quality() -> None:
    image_bytes = b"generated-background"
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={"data": [{"b64_json": base64.b64encode(image_bytes).decode()}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        media = OpenAIMediaClient(
            api_key="test-key",
            base_url="https://api.openai.test/v1",
            image_model="gpt-image-test",
            image_size="1024x1024",
            image_quality="medium",
            video_model="",
            video_size="1280x720",
            video_seconds=8,
            poll_interval_seconds=0,
            poll_timeout_seconds=30,
            client=client,
        )
        result = await media.generate_image("premium background only")

    assert result.data == image_bytes
    assert calls[0].url == "https://api.openai.test/v1/images/generations"
    payload = json.loads(calls[0].content)
    assert payload == {
        "model": "gpt-image-test",
        "prompt": "premium background only",
        "size": "1024x1024",
        "quality": "medium",
    }


async def test_openai_image_client_sends_reference_and_mask_to_edit_endpoint() -> None:
    generated = b"edited-image"
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={"data": [{"b64_json": base64.b64encode(generated).decode()}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        media = OpenAIMediaClient(
            api_key="test-key",
            base_url="https://api.openai.test/v1",
            image_model="gpt-image-2",
            image_size="1024x1024",
            image_quality="high",
            video_model="",
            video_size="1280x720",
            video_seconds=8,
            poll_interval_seconds=0,
            poll_timeout_seconds=30,
            client=client,
        )
        result = await media.edit_image(
            "build a scene around the product",
            image_bytes=b"reference-png",
            image_content_type="image/png",
            mask_bytes=b"mask-png",
            size="1088x1360",
        )

    assert result.data == generated
    assert calls[0].url == "https://api.openai.test/v1/images/edits"
    assert calls[0].headers["content-type"].startswith("multipart/form-data;")
    multipart = calls[0].content
    assert b'name="image[]"' in multipart
    assert b"reference-png" in multipart
    assert b'name="mask"' in multipart
    assert b"mask-png" in multipart
    assert b"1088x1360" in multipart


async def test_openai_media_client_plans_creative_from_text_and_product_image() -> None:
    calls: list[httpx.Request] = []
    direction = {"concept_title": "Bottle-specific campaign", "archetype": "editorial_magazine"}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps(direction)}],
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        media = OpenAIMediaClient(
            api_key="test-key",
            base_url="https://api.openai.test/v1",
            image_model="gpt-image-2",
            image_size="1024x1024",
            image_quality="medium",
            video_model="",
            video_size="1280x720",
            video_seconds=8,
            poll_interval_seconds=0,
            poll_timeout_seconds=30,
            creative_model="gpt-5.4",
            client=client,
        )
        result = await media.plan_creative(
            "Return a creative direction",
            image_bytes=b"product-png",
            image_content_type="image/png",
        )

    assert result == direction
    assert calls[0].url == "https://api.openai.test/v1/responses"
    payload = json.loads(calls[0].content)
    assert payload["model"] == "gpt-5.4"
    assert payload["text"]["format"] == {"type": "json_object"}
    content = payload["input"][0]["content"]
    assert content[0] == {"type": "input_text", "text": "Return a creative direction"}
    assert content[1]["image_url"].startswith("data:image/png;base64,")
    assert content[1]["detail"] == "high"
