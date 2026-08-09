from __future__ import annotations

import base64
from io import BytesIO

import httpx
import pytest

from app.modules.integrations.openai_media import GeneratedMedia
from app.modules.integrations.renderer import (
    OpenAISocialRenderer,
    RenderRequest,
    VertexImageRenderer,
)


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


@pytest.mark.asyncio
async def test_openai_social_renderer_composites_the_exact_cutout_and_typography() -> None:
    from PIL import Image, ImageDraw

    cutout = Image.new("RGBA", (300, 700), (0, 0, 0, 0))
    draw = ImageDraw.Draw(cutout)
    draw.rounded_rectangle((70, 30, 230, 680), radius=50, fill=(80, 28, 18, 255))
    draw.rectangle((80, 320, 220, 470), fill=(245, 240, 220, 255))
    cutout_buffer = BytesIO()
    cutout.save(cutout_buffer, format="PNG")

    class FakeMediaClient:
        def __init__(self) -> None:
            self.prompt = ""
            self.mask_bytes = b""
            self.reference_bytes = b""
            self.size = ""

        async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
            self.prompt = prompt
            return _creative_direction()

        async def edit_image(
            self,
            prompt: str,
            *,
            image_bytes: bytes,
            mask_bytes: bytes,
            size: str,
            **_: object,
        ) -> GeneratedMedia:
            self.prompt = prompt
            self.mask_bytes = mask_bytes
            self.reference_bytes = image_bytes
            self.size = size
            return GeneratedMedia(
                data=image_bytes, content_type="image/png", model="gpt-image-test"
            )

    media = FakeMediaClient()
    renderer = OpenAISocialRenderer(media)  # type: ignore[arg-type]
    request = RenderRequest(
        template_id="premium",
        product_image_url=None,
        product_image_bytes=cutout_buffer.getvalue(),
        product_image_content_type="image/png",
        product_name="Test Reserve Bourbon",
        price="39.99",
        theme_label="Holiday Hosting",
        disclaimer="21+ only. Please drink responsibly.",
        headline="Bring something memorable",
        cta="Visit us this week",
        store_name="Demo Bottle Shop",
        extra={
            "category": "whiskey",
            "holiday_names": ["Thanksgiving"],
            "post_type": "single_image",
            "target_date": "2026-11-26",
        },
    )

    result = await renderer.render(request)

    assert result.content_type == "image/png"
    assert (result.width, result.height) == (1088, 1360)
    assert media.size == "1088x1360"
    assert media.reference_bytes
    assert media.mask_bytes
    assert "preserve its exact position" in media.prompt.lower()
    assert result.metadata["direction"]["concept_title"] == "Copper Constellation"
    assert result.metadata["generation_mode"] == "masked_reference_edit"
    layout = result.metadata["layout"]
    copy_bounds = layout["copy_bounds"]
    bottle_bounds = layout["bottle_bounds"]
    assert layout["resolved_copy_position"] == "left"
    assert copy_bounds[2] < bottle_bounds[0]
    assert layout["disclaimer_bounds"][2] < bottle_bounds[0]
    assert " ".join(layout["disclaimer_lines"]) == request.disclaimer
    assert "…" not in layout["poster_headline"]
    assert "..." not in layout["poster_headline"]
    assert len(layout["poster_headline"].split()) <= 5
    with Image.open(BytesIO(result.image_bytes)) as final:
        assert final.size == (1088, 1360)
        assert final.mode == "RGB"


@pytest.mark.asyncio
async def test_openai_carousel_generates_three_coherent_but_distinct_frames() -> None:
    from PIL import Image, ImageDraw

    cutout = Image.new("RGBA", (240, 640), (0, 0, 0, 0))
    ImageDraw.Draw(cutout).rectangle((65, 20, 175, 620), fill=(92, 46, 22, 255))
    cutout_buffer = BytesIO()
    cutout.save(cutout_buffer, format="PNG")

    class FakeMediaClient:
        def __init__(self) -> None:
            self.edit_prompts: list[str] = []

        async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
            return _creative_direction()

        async def edit_image(
            self, prompt: str, *, image_bytes: bytes, **_: object
        ) -> GeneratedMedia:
            self.edit_prompts.append(prompt)
            return GeneratedMedia(
                data=image_bytes, content_type="image/png", model="gpt-image-test"
            )

    media = FakeMediaClient()
    renderer = OpenAISocialRenderer(media)  # type: ignore[arg-type]
    results = await renderer.render_set(
        RenderRequest(
            template_id="carousel",
            product_image_url=None,
            product_image_bytes=cutout_buffer.getvalue(),
            product_image_content_type="image/png",
            product_name="Test Reserve",
            price="45.00",
            theme_label="Holiday Hosting",
            disclaimer="21+ only. Please drink responsibly.",
            headline="A memorable pour",
            cta="Find it in store",
            extra={
                "category": "whiskey",
                "holiday_names": ["Thanksgiving"],
                "post_type": "carousel",
                "target_date": "2026-11-26",
            },
        )
    )

    assert len(results) == 3
    assert len(media.edit_prompts) == 3
    assert [item.metadata["beat"] for item in results] == [
        "hero reveal",
        "occasion and atmosphere",
        "product close and call to action",
    ]
    assert all((item.width, item.height) == (1088, 1360) for item in results)


def _creative_direction() -> dict[str, object]:
    return {
        "concept_title": "Copper Constellation",
        "poster_headline": "Raise The Moment",
        "poster_kicker": "Holiday Pick",
        "poster_cta": "Find It In Store",
        "archetype": "cinematic_hero",
        "visual_story": "A bottle reveal surrounded by precise copper light and sculptural shadow.",
        "mood": "warm, dramatic, modern",
        "palette": ["#C98438", "#17131A", "#F2E4CD"],
        "environment": "A cinematic architectural studio of copper and dark stone.",
        "props": ["copper arcs", "subtle seasonal foliage"],
        "lighting": "Warm rim light and a focused pool of amber light.",
        "camera": "Commercial product photograph with natural perspective.",
        "composition": "Asymmetrical hero composition with purposeful negative space.",
        "bottle_placement": "right",
        "bottle_scale": 0.62,
        "bottle_rotation_degrees": 0,
        # Deliberately conflicts with the right-side bottle; the compositor must resolve it.
        "copy_position": "right",
        "typography_style": "Bold editorial display type and clean sans serif.",
        "holiday_connection": "Use warm gathering light rather than literal holiday icons.",
        "category_connection": "Use oak and copper cues without making product claims.",
        "avoid": ["generic template", "readable generated text"],
    }
