"""Short-form video generation.

The two things worth testing here are the two that cannot be fixed after the fact: the clip is
vertical, and the prompt forbids everything a licensed alcohol retailer must never show. A caption
can be edited in review; eight seconds of generated footage cannot.
"""

from __future__ import annotations

import pytest

from app.core.config import AIProvider, Settings
from app.modules.integrations.openai_media import GeneratedMedia
from app.modules.integrations.video import (
    PORTRAIT_SIZE,
    NullSocialVideoRenderer,
    OpenAISocialVideoRenderer,
    VideoRequest,
    build_video_prompt,
    get_video_renderer,
)


def request(**overrides: object) -> VideoRequest:
    defaults: dict[str, object] = {
        "product_name": "Test Reserve Bourbon",
        "category": "whiskey",
        "concept_title": "Copper Constellation",
        "visual_story": "A bottle reveal in a pool of amber light.",
        "mood": "warm, dramatic",
        "lighting": "Warm rim light from camera left",
        "environment": "A dark stone counter in an architectural studio",
        "palette": ["#C98438", "#17131A"],
        "holiday_names": ["Thanksgiving"],
        "store_name": "Westford Wines",
    }
    return VideoRequest(**{**defaults, **overrides})  # type: ignore[arg-type]


# --- The prompt --------------------------------------------------------------


def test_the_prompt_forbids_people_and_drinking() -> None:
    """The whole compliance story for video lives in the prompt — there is no edit afterwards."""
    prompt = build_video_prompt(request()).lower()

    assert "no people" in prompt
    assert "no faces" in prompt
    assert "drinking" in prompt
    assert "no bar, club, party, or crowd scene" in prompt
    assert "under 25" in prompt


def test_the_prompt_forbids_rendered_text_and_price() -> None:
    """A price burned into a video is the Phase 1 problem in the medium nobody can edit."""
    prompt = build_video_prompt(request()).lower()

    assert "price tags" in prompt
    assert "watermarks" in prompt


def test_the_prompt_carries_the_still_s_art_direction() -> None:
    """A reel that ignores the poster's direction reads as a different campaign for the same bottle."""
    prompt = build_video_prompt(request())

    assert "Copper Constellation" in prompt
    assert "Warm rim light from camera left" in prompt
    assert "#C98438" in prompt
    assert "Thanksgiving" in prompt


def test_the_prompt_asks_for_one_continuous_shot() -> None:
    """Eight seconds cut three ways gives every beat under three seconds and lands none of them."""
    prompt = build_video_prompt(request()).lower()

    assert "single continuous" in prompt
    assert "no cuts" in prompt


def test_the_prompt_survives_missing_art_direction() -> None:
    """A draft with no still has no direction to inherit, and must still produce a usable clip."""
    prompt = build_video_prompt(VideoRequest(product_name="Plain Gin", category="gin"))

    assert "Plain Gin" in prompt
    assert "no people" in prompt.lower()


# --- The renderer ------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_renderer_returns_the_clip_and_the_prompt_it_used() -> None:
    """The prompt is stored on the draft: an operator asking 'why does it look like that' needs it."""

    class FakeMediaClient:
        def __init__(self) -> None:
            self.prompt = ""

        async def generate_video(self, prompt: str) -> GeneratedMedia:
            self.prompt = prompt
            return GeneratedMedia(
                data=b"fake-mp4",
                content_type="video/mp4",
                model="sora-2",
                external_id="video_123",
            )

    client = FakeMediaClient()
    rendered = await OpenAISocialVideoRenderer(client).render(request())

    assert rendered.data == b"fake-mp4"
    assert rendered.content_type == "video/mp4"
    assert rendered.model == "sora-2"
    assert rendered.external_id == "video_123"
    assert rendered.prompt == client.prompt
    assert rendered.size == PORTRAIT_SIZE


# --- Configuration -----------------------------------------------------------


def test_video_is_off_until_a_model_is_named() -> None:
    """Opt-in on purpose: this is the slowest, dearest call the product makes.

    The empty model is passed explicitly. A developer machine with video switched on in `.env` would
    otherwise turn this assertion green for the wrong reason — which is exactly what happened the
    first time video was configured locally.
    """
    settings = Settings(  # type: ignore[arg-type]
        ai_provider=AIProvider.OPENAI,
        openai_api_key="sk-test",
        openai_video_model="",
        video_i2v_enabled=False,
        vertex_ai_api_key=None,
    )

    assert isinstance(get_video_renderer(settings), NullSocialVideoRenderer)


def test_naming_a_model_turns_video_on() -> None:
    settings = Settings(  # type: ignore[arg-type]
        ai_provider=AIProvider.OPENAI,
        openai_api_key="sk-test",
        openai_video_model="sora-2",
        video_i2v_enabled=False,
        vertex_ai_api_key=None,
    )

    assert isinstance(get_video_renderer(settings), OpenAISocialVideoRenderer)


def test_video_without_credentials_stays_off() -> None:
    """Naming a model is not the same as being able to call it.

    Tested through `auto`, not `openai`: selecting the OpenAI provider without a key already fails
    validation at startup, so that combination cannot reach the renderer at all. `auto` is the one
    that can — it needs no key — and it is where a half-configured org actually lands.

    The key is passed as an explicit `None` rather than omitted because a developer machine has a
    real one in `.env`, which `Settings` would otherwise pick up and quietly turn this test green.
    """
    settings = Settings(  # type: ignore[arg-type]
        ai_provider=AIProvider.AUTO,
        openai_api_key=None,
        openai_video_model="sora-2",
        video_i2v_enabled=False,
        vertex_ai_api_key=None,
    )

    assert isinstance(get_video_renderer(settings), NullSocialVideoRenderer)


def test_the_default_clip_is_vertical() -> None:
    """Every destination for this clip is 9:16 — a landscape reel throws away two thirds of it.

    Asserted against the field default rather than an instance, for the same reason as above: a
    developer's `.env` must not be able to decide whether this passes.
    """
    assert Settings.model_fields["openai_video_size"].default == PORTRAIT_SIZE
    assert PORTRAIT_SIZE == "720x1280"
