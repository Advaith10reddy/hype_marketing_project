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
            self.director_prompt = ""
            self.size = ""

        async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
            self.director_prompt = prompt
            return _creative_direction()

        async def generate_image(self, prompt: str, *, size: str) -> GeneratedMedia:
            self.prompt = prompt
            self.size = size
            generated = Image.new("RGB", tuple(int(value) for value in size.split("x")), "#25344A")
            output = BytesIO()
            generated.save(output, format="PNG")
            return GeneratedMedia(
                data=output.getvalue(), content_type="image/png", model="gpt-image-test"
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
        store_name="Westford Wines and Spirits",
        extra={
            "category": "whiskey",
            "holiday_names": ["Thanksgiving"],
            "verified_product_facts": [
                "Small Batch Bourbon",
                "45% ABV • 750 ML",
                "Tasting Notes: Toasted oak and dark chocolate",
            ],
            "store_location": "Westford, Massachusetts",
            "post_type": "single_image",
            "target_date": "2026-11-26",
        },
    )

    result = await renderer.render(request)

    assert result.content_type == "image/png"
    assert (result.width, result.height) == (1088, 1360)
    assert media.size == "1088x1360"
    assert "absolutely no bottle" in media.prompt.lower()
    assert result.metadata["direction"]["concept_title"] == "Copper Constellation"
    assert result.metadata["generation_mode"] == "background_generation_exact_overlay"
    # The occasion that drove concept selection is auditable from the draft afterwards.
    signals = result.metadata["theme_signals"]
    assert signals["selection_basis"] == "occasion"
    assert "gathering" in signals["occasions"]
    # The director is handed the same signals the deterministic selector scored against.
    assert "theme_signals" in media.director_prompt
    assert "ARCHETYPE MENU" in media.director_prompt
    assert "POSTER COPY HIERARCHY" in media.director_prompt
    layout = result.metadata["layout"]
    copy_bounds = layout["copy_bounds"]
    bottle_bounds = layout["bottle_bounds"]
    assert layout["resolved_copy_position"] == "left"
    assert copy_bounds[2] < bottle_bounds[0]
    assert layout["disclaimer_bounds"][2] < bottle_bounds[0]
    assert " ".join(layout["disclaimer_lines"]) == request.disclaimer
    # The caller handed the renderer a shelf price. It must not reach the pixels: a price on an
    # alcohol creative reads as a direct offer to sell, and unlike a caption nobody can edit it out.
    assert layout["price_tag_text"] == "AVAILABLE IN STORE"
    assert layout["price_tag_label"] == "FIND IT AT"
    assert layout["price_tag_bounds"]
    assert layout["frame_bounds"]
    assert layout["poster_headline"] == "Raise The Moment"
    assert layout["poster_copy_tiers"] == {
        "tier_1_event_badge": "THANKSGIVING SPECIAL",
        "tier_2_creative_headline": "Raise The Moment",
        "tier_3_offer": "AVAILABLE IN STORE",
        "tier_4_product_details": ["45% ABV • 750 ML"],
        "tier_5_cta": "Find It In Store",
        "tier_5_store_location": "Westford, Massachusetts",
        "tier_5_compliance": request.disclaimer,
    }
    assert layout["contrast_treatment"] == "directional_gradient_with_keyline"
    assert layout["font_pairing"] == "Bahnschrift + Segoe UI"
    assert layout["font_sizes"]["headline"] >= 60
    assert layout["font_sizes"]["store"] >= 24
    assert layout["font_sizes"]["product"] >= 30
    assert layout["font_sizes"]["details"] >= 22
    assert layout["font_sizes"]["cta"] >= 26
    assert layout["font_sizes"]["disclaimer"] >= 20
    assert layout["store_name"] == "WESTFORD WINES AND SPIRITS"
    assert layout["store_location_lines"] == ["WESTFORD, MASSACHUSETTS"]
    assert layout["font_sizes"]["location"] >= 20
    assert "…" not in layout["poster_headline"]
    assert "..." not in layout["poster_headline"]
    assert 3 <= len(layout["poster_headline"].split()) <= 7
    with Image.open(BytesIO(result.image_bytes)) as final:
        assert final.size == (1088, 1360)
        assert final.mode == "RGB"
        # Contrast fades smoothly across the copy side instead of forming the old grey rectangle.
        sample_y = 700
        left = copy_bounds[0] + 30
        middle = (copy_bounds[0] + copy_bounds[2]) // 2
        right = copy_bounds[2] - 20
        brightness = [sum(final.getpixel((x, sample_y))) for x in (left, middle, right)]
        assert brightness[0] < brightness[1] < brightness[2]

    request.extra["post_type"] = "story"
    story = await renderer.render(request)
    assert (story.width, story.height) == (1088, 1920)
    assert story.metadata["layout"]["price_tag_text"] == "AVAILABLE IN STORE"
    assert story.metadata["layout"]["font_sizes"]["headline"] >= 60

    request.price = "GUESS THE PRICE"
    request.extra["engagement_type"] = "guess_price"
    guess = await renderer.render(request)
    assert guess.metadata["layout"]["price_tag_label"] == "COMMENT YOUR GUESS"
    assert guess.metadata["layout"]["price_tag_text"] == "GUESS THE PRICE"
    assert guess.metadata["layout"]["poster_copy_tiers"]["tier_3_offer"] == "GUESS THE PRICE"


@pytest.mark.asyncio
async def test_openai_carousel_generates_three_coherent_but_distinct_frames() -> None:
    from PIL import Image, ImageDraw

    cutout = Image.new("RGBA", (240, 640), (0, 0, 0, 0))
    ImageDraw.Draw(cutout).rectangle((65, 20, 175, 620), fill=(92, 46, 22, 255))
    cutout_buffer = BytesIO()
    cutout.save(cutout_buffer, format="PNG")

    class FakeMediaClient:
        def __init__(self) -> None:
            self.background_prompts: list[str] = []

        async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
            return _creative_direction()

        async def generate_image(self, prompt: str, *, size: str) -> GeneratedMedia:
            self.background_prompts.append(prompt)
            generated = Image.new("RGB", tuple(int(value) for value in size.split("x")), "#281A20")
            output = BytesIO()
            generated.save(output, format="PNG")
            return GeneratedMedia(
                data=output.getvalue(), content_type="image/png", model="gpt-image-test"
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
    assert len(media.background_prompts) == 3
    assert all("absolutely no bottle" in prompt.lower() for prompt in media.background_prompts)
    assert [item.metadata["beat"] for item in results] == [
        "hero reveal",
        "occasion and atmosphere",
        "product close and call to action",
    ]
    assert all((item.width, item.height) == (1088, 1360) for item in results)
    assert all(
        item.metadata["layout"]["price_tag_text"] == "AVAILABLE IN STORE" for item in results
    )
    assert all(
        item.metadata["layout"]["store_name"] == "WESTFORD WINES AND SPIRITS" for item in results
    )
    assert all(
        item.metadata["layout"]["store_location_lines"] == ["WESTFORD, MASSACHUSETTS"]
        for item in results
    )


def _creative_direction() -> dict[str, object]:
    return {
        "concept_title": "Copper Constellation",
        "poster_copy": {
            "tier_1_event_badge": "HOLIDAY PICK",
            "tier_2_creative_headline": "Raise The Moment",
            "tier_3_offer": "$1.00",
            "tier_4_product_details": ["Aged 18 Years", "45% ABV • 750 ML"],
            "tier_5_cta": "Find It In Store",
            "tier_5_store_location": "Somewhere Else",
            "tier_5_compliance": "Made-up compliance text",
        },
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


# --- Physically integrated rendering ----------------------------------------
#
# The previous pipeline generated an empty set, pasted the cutout on, and drew every word with PIL.
# Nothing in it could produce a contact shadow, which is why the output read as a collage. These
# tests cover the replacement: one integrated render built around the real bottle.


def _integrated_request() -> RenderRequest:
    from io import BytesIO

    from PIL import Image

    cutout = BytesIO()
    Image.new("RGBA", (300, 700), (120, 40, 30, 255)).save(cutout, format="PNG")
    return RenderRequest(
        template_id="premium",
        product_image_url=None,
        product_image_bytes=cutout.getvalue(),
        product_image_content_type="image/png",
        product_name="Costamolino",
        price="39.99",
        theme_label="Coastal",
        disclaimer="21+ only. Please drink responsibly.",
        headline="Meet the coastal origin",
        cta="Find it in store",
        store_name="Westford Wines and Spirits",
        extra={
            "category": "wine",
            "brand": "Argiolas",
            "spec_line": "Wine • 750 ML",
            "store_plaque": "WESTFORD WINES AND SPIRITS EST. 1978",
            "store_location": "Westford, Massachusetts",
            "post_type": "single_image",
            "target_date": "2026-07-04",
            "holiday_names": ["Fourth of July"],
        },
    )


class _IntegratingClient:
    """A media client that supports the edit endpoint, so the integrated path is taken."""

    def __init__(self) -> None:
        self.edit_prompt = ""
        self.edit_prompts: list[str] = []
        self.generate_called = False

    async def plan_creative(self, prompt: str, **_: object) -> dict[str, object]:
        return _creative_direction()

    async def generate_image(self, prompt: str, *, size: str) -> GeneratedMedia:
        self.generate_called = True
        return _png(size)

    async def edit_image(
        self, prompt: str, *, image_bytes: bytes, image_content_type: str, size: str
    ) -> GeneratedMedia:
        self.edit_prompt = prompt
        self.edit_prompts.append(prompt)
        return _png(size)


def _png(size: str) -> GeneratedMedia:
    from io import BytesIO

    from PIL import Image

    output = BytesIO()
    Image.new("RGB", tuple(int(v) for v in size.split("x")), "#2A2018").save(output, format="PNG")
    return GeneratedMedia(data=output.getvalue(), content_type="image/png", model="gpt-image-test")


@pytest.mark.asyncio
async def test_the_bottle_is_sent_to_the_model_and_integrated_physically() -> None:
    client = _IntegratingClient()
    renderer = OpenAISocialRenderer(client)  # type: ignore[arg-type]

    result = await renderer.render(_integrated_request())

    assert result.metadata["generation_mode"] == "integrated_scene_with_stamped_legal_line"
    # The two-stage compositor must not have run: that is the path being replaced.
    assert client.generate_called is False

    prompt = client.edit_prompt.lower()
    assert "contact shadow" in prompt
    assert "ambient occlusion" in prompt
    assert "colour bounce" in prompt or "color bounce" in prompt
    assert "no flat 2d overlay" in prompt


def test_the_prompt_asks_for_typography_as_physical_objects() -> None:
    from app.modules.generation.creative_direction import CreativeDirection
    from app.modules.integrations.renderer import _integrated_scene_prompt

    direction = CreativeDirection.model_validate(_creative_direction())
    prompt = _integrated_scene_prompt(_integrated_request(), direction, "hero reveal")

    assert "PHYSICAL OBJECTS" in prompt
    assert "Never render flat 2D vector text" in prompt
    assert "3D-extruded" in prompt


def test_the_text_slots_are_filled_from_the_product_not_hardcoded() -> None:
    """A tequila post must never come back saying ARGIOLAS."""
    from app.modules.generation.creative_direction import CreativeDirection
    from app.modules.integrations.renderer import _integrated_scene_prompt

    direction = CreativeDirection.model_validate(_creative_direction())

    wine = _integrated_scene_prompt(_integrated_request(), direction, "hero reveal")
    assert '"Argiolas"' in wine
    assert '"Costamolino"' in wine
    assert '"Wine • 750 ML"' in wine
    assert '"WESTFORD WINES AND SPIRITS EST. 1978"' in wine

    other = _integrated_request()
    other.product_name = "Milagro Silver"
    other.extra = {**other.extra, "brand": "Milagro", "spec_line": "Tequila • 750 ML"}
    tequila = _integrated_scene_prompt(other, direction, "hero reveal")

    assert "Argiolas" not in tequila
    assert '"Milagro"' in tequila
    assert '"Tequila • 750 ML"' in tequila


def test_no_price_reaches_the_integrated_prompt() -> None:
    """Phase 1 still holds: the caller passes a price, and it must never be describable."""
    from app.modules.generation.creative_direction import CreativeDirection
    from app.modules.integrations.renderer import _integrated_scene_prompt

    direction = CreativeDirection.model_validate(_creative_direction())
    prompt = _integrated_scene_prompt(_integrated_request(), direction, "hero reveal")

    assert "39.99" not in prompt
    assert "$" not in prompt
    assert "no price, currency symbol, or discount" in prompt


@pytest.mark.asyncio
async def test_the_legal_line_is_stamped_deterministically() -> None:
    """The one string that never goes through the image model, because a typo there is a breach."""
    client = _IntegratingClient()
    result = await OpenAISocialRenderer(client).render(_integrated_request())  # type: ignore[arg-type]

    layout = result.metadata["layout"]
    assert "21+ only. Please drink responsibly." in layout["legal_line"]
    assert "Westford" in layout["legal_line"]
    assert layout["legal_line_bounds"]


@pytest.mark.asyncio
async def test_a_failed_integration_falls_back_to_the_compositor() -> None:
    """Art direction must never cost the post. A flatter frame still publishes."""

    class BrokenEditClient(_IntegratingClient):
        async def edit_image(self, prompt: str, **_: object) -> GeneratedMedia:  # type: ignore[override]
            raise RuntimeError("edit endpoint unavailable")

    client = BrokenEditClient()
    result = await OpenAISocialRenderer(client).render(_integrated_request())  # type: ignore[arg-type]

    assert result.metadata["generation_mode"] == "background_generation_exact_overlay"
    assert client.generate_called is True
    assert "unavailable" in result.metadata["layout"]["integration_error"]


@pytest.mark.asyncio
async def test_four_video_beats_render_as_clean_treatment_driven_keyframes() -> None:
    client = _IntegratingClient()
    renderer = OpenAISocialRenderer(client)  # type: ignore[arg-type]
    request = _integrated_request()
    request.extra["post_type"] = "video"
    request.extra["video_beats"] = [
        {
            "shot": f"Distinct shot {index}",
            "event": f"distinct event {index} reaches its final visual state",
        }
        for index in range(1, 5)
    ]

    frames = await renderer.render_frames(request, count=4)

    assert len(frames) == 4
    assert len(client.edit_prompts) == 4
    assert "Distinct shot 4" in client.edit_prompts[3]
    assert "distinct event 4" in client.edit_prompts[3]
    assert all("PICTURE ONLY" in prompt for prompt in client.edit_prompts)
    assert all("Raise The Moment" not in prompt for prompt in client.edit_prompts)
    assert all(frame.metadata["generation_mode"] == "integrated_scene_clean" for frame in frames)


def test_the_prompt_forbids_invented_product_claims_on_props() -> None:
    """A real render put "2022" on the neck tag and "FRANCE" on the base plaque.

    Neither is in the catalogue, and an invented vintage or origin is a product claim — the same
    class of thing the copy rules have always forbidden, just expressed in pixels where no reviewer
    reading the caption would catch it.
    """
    from app.modules.generation.creative_direction import CreativeDirection
    from app.modules.integrations.renderer import _integrated_scene_prompt

    direction = CreativeDirection.model_validate(_creative_direction())
    prompt = _integrated_scene_prompt(_integrated_request(), direction, "hero reveal")

    assert "must be BLANK" in prompt
    assert "no invented vintage, year, medal, award, or origin claim" in prompt
    # The label itself is reproduced, never restyled or translated.
    assert "Do not redraw, restyle, translate, or add wording to it." in prompt
