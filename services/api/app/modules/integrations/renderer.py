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
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AIProvider, Settings
from app.modules.generation.creative_direction import (
    CreativeDirection,
    creative_director_prompt,
    fallback_direction,
)
from app.modules.integrations.google_media import GoogleMediaClient
from app.modules.integrations.openai_media import get_openai_media_client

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
    product_image_bytes: bytes | None = None
    product_image_content_type: str | None = None
    headline: str | None = None
    cta: str | None = None
    store_name: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RenderedCreative:
    image_bytes: bytes
    content_type: str
    width: int | None = None
    height: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class CreativeRenderer(ABC):
    """Interface for the templating service."""

    name: str

    @abstractmethod
    async def render(self, request: RenderRequest) -> RenderedCreative:
        """Produce a branded image from cleared inputs."""

    async def render_set(self, request: RenderRequest) -> list[RenderedCreative]:
        """Produce all ordered frames for a format; legacy renderers return one frame."""
        return [await self.render(request)]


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


class OpenAISocialRenderer(CreativeRenderer):
    """Provider-neutral directed renderer built around an OpenAI-style media-client boundary."""

    name = "openai-social"

    def __init__(self, client: Any, *, name: str = "openai-social") -> None:
        self._client = client
        self.name = name

    async def render(self, request: RenderRequest) -> RenderedCreative:
        return (await self.render_set(request))[0]

    async def render_set(self, request: RenderRequest) -> list[RenderedCreative]:
        if request.product_image_bytes is None:
            raise ValueError("A bottle cutout is required for directed social rendering")

        import anyio

        palette = await anyio.to_thread.run_sync(
            _extract_product_palette, request.product_image_bytes
        )
        post_type = str(request.extra.get("post_type") or "single_image")
        recent = request.extra.get("recent_creatives")
        recent_creatives = recent if isinstance(recent, list) else []
        holidays = request.extra.get("holiday_names") or []
        holiday = _first_string(holidays)
        direction = fallback_direction(
            category=str(request.extra.get("category") or "spirits"),
            product_name=request.product_name,
            holiday=holiday,
            theme=request.theme_label,
            palette=palette,
            post_type=post_type,
            target_date=str(request.extra.get("target_date") or ""),
            recent_creatives=recent_creatives,
        )
        used_fallback = False
        director_data = {
            "product_name": _safe_prompt_label(request.product_name),
            "category": _safe_prompt_label(str(request.extra.get("category") or "spirits")),
            "subcategory": _safe_prompt_label(str(request.extra.get("subcategory") or "")),
            "brand": _safe_prompt_label(str(request.extra.get("brand") or "")),
            "visible_product_palette": palette,
            "holiday_names": [_safe_prompt_label(str(value)) for value in holidays[:3]],
            "theme": _safe_prompt_label(request.theme_label or ""),
            "campaign_goal": _safe_prompt_label(str(request.extra.get("campaign_goal") or "auto")),
            "caption_hook": _safe_prompt_label(request.headline or ""),
            "call_to_action": _safe_prompt_label(request.cta or ""),
            "post_type": post_type,
            "target_date": str(request.extra.get("target_date") or ""),
            "recent_creatives": recent_creatives[:8],
        }
        try:
            planned = await self._client.plan_creative(
                creative_director_prompt(request_data=director_data, fallback=direction),
                image_bytes=request.product_image_bytes,
                image_content_type=request.product_image_content_type or "image/png",
            )
            planned_direction = CreativeDirection.model_validate(planned)
            recent_archetypes = {
                str(item.get("archetype"))
                for item in recent_creatives[:3]
                if isinstance(item, dict)
            }
            if planned_direction.archetype in recent_archetypes:
                used_fallback = True
                logger.info(
                    "creative_direction_deduplicated",
                    extra={"repeated_archetype": planned_direction.archetype},
                )
            else:
                direction = planned_direction
        except Exception as exc:
            used_fallback = True
            logger.warning("creative_direction_fallback", extra={"reason": str(exc)[:200]})

        slide_count = 3 if post_type == "carousel" else 1
        output: list[RenderedCreative] = []
        for index in range(slide_count):
            size = _format_size(post_type)
            reference, mask, exact_overlay = await anyio.to_thread.run_sync(
                _build_product_reference,
                request.product_image_bytes,
                direction,
                size,
                index,
                slide_count,
            )
            beat = _slide_beat(index, slide_count)
            prompt = _openai_scene_prompt(request, direction, beat)
            generation_mode = "masked_reference_edit"
            try:
                generated = await self._client.edit_image(
                    prompt,
                    image_bytes=reference,
                    image_content_type="image/png",
                    mask_bytes=mask,
                    size=f"{size[0]}x{size[1]}",
                )
            except Exception as exc:
                generation_mode = "background_fallback"
                logger.warning("reference_edit_fallback", extra={"reason": str(exc)[:200]})
                generated = await self._client.generate_image(
                    _openai_fallback_background_prompt(request, direction, beat),
                    size=f"{size[0]}x{size[1]}",
                )

            image_bytes, width, height, layout_meta = await anyio.to_thread.run_sync(
                _compose_directed_social_post,
                generated.data,
                exact_overlay,
                request,
                direction,
                index,
                slide_count,
                size,
            )
            output.append(
                RenderedCreative(
                    image_bytes=image_bytes,
                    content_type="image/png",
                    width=width,
                    height=height,
                    metadata={
                        "direction": direction.model_dump(mode="json"),
                        "slide_index": index + 1,
                        "slide_count": slide_count,
                        "beat": beat,
                        "generation_mode": generation_mode,
                        "director_fallback": used_fallback,
                        "product_palette": palette,
                        "layout": layout_meta,
                    },
                )
            )
        return output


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


def _safe_prompt_label(value: str) -> str:
    return " ".join(value.replace("<", " ").replace(">", " ").split())[:120]


def _format_size(post_type: str) -> tuple[int, int]:
    if post_type == "story":
        return 1088, 1920
    return 1088, 1360


def _slide_beat(index: int, count: int) -> str:
    if count == 1:
        return "hero reveal"
    return ("hero reveal", "occasion and atmosphere", "product close and call to action")[index]


def _extract_product_palette(cutout_bytes: bytes) -> list[str]:
    """Extract visible bottle colors so art direction relates to the actual pack design."""
    from collections import Counter

    from PIL import Image, ImageDraw

    with Image.open(BytesIO(cutout_bytes)) as opened:
        had_alpha = "A" in opened.getbands()
        image = opened.convert("RGBA")
    if not had_alpha:
        for point in ((0, 0), (image.width - 1, 0), (0, image.height - 1), (image.width - 1, image.height - 1)):
            ImageDraw.floodfill(image, point, (255, 255, 255, 0), thresh=28)
    image.thumbnail((180, 180))
    visible_pixels: list[tuple[int, int, int]] = []
    for y in range(image.height):
        for x in range(image.width):
            pixel = image.getpixel((x, y))
            if not isinstance(pixel, tuple) or len(pixel) != 4:
                continue
            red, green, blue, alpha = pixel
            if alpha > 40:
                visible_pixels.append((int(red), int(green), int(blue)))
    if not visible_pixels:
        return ["#D6A84B", "#151A22", "#F5EFE3"]
    color_counts = Counter(
        tuple(min(255, (channel // 24) * 24 + 12) for channel in pixel)
        for pixel in visible_pixels
    )
    palette: list[str] = []
    for (red, green, blue), _ in color_counts.most_common(12):
        if max(red, green, blue) > 246 and min(red, green, blue) > 236:
            continue
        color = f"#{red:02X}{green:02X}{blue:02X}"
        if color not in palette:
            palette.append(color)
        if len(palette) == 5:
            break
    return palette or ["#D6A84B", "#151A22", "#F5EFE3"]


def _prepare_cutout(cutout_bytes: bytes) -> Any:
    from PIL import Image, ImageDraw

    with Image.open(BytesIO(cutout_bytes)) as opened:
        had_alpha = "A" in opened.getbands()
        cutout = opened.convert("RGBA")
    if not had_alpha:
        for point in (
            (0, 0),
            (max(cutout.width - 1, 0), 0),
            (0, max(cutout.height - 1, 0)),
            (max(cutout.width - 1, 0), max(cutout.height - 1, 0)),
        ):
            ImageDraw.floodfill(cutout, point, (255, 255, 255, 0), thresh=28)
    bounds = cutout.getchannel("A").getbbox()
    if bounds is None:
        raise ValueError("The bottle cutout contains no visible pixels")
    return cutout.crop(bounds)


def _build_product_reference(
    cutout_bytes: bytes,
    direction: CreativeDirection,
    size: tuple[int, int],
    slide_index: int,
    slide_count: int,
) -> tuple[bytes, bytes, bytes]:
    """Position the exact cutout and protect it with an edit mask."""
    from PIL import Image, ImageFilter

    width, height = size
    cutout = _prepare_cutout(cutout_bytes)
    scale_adjustments = (1.0, 1.16, 0.9) if slide_count > 1 else (1.0,)
    scale_value = min(0.86, direction.bottle_scale * scale_adjustments[slide_index])
    max_height = int(height * scale_value)
    max_width = int(width * (0.48 if direction.bottle_placement != "center" else 0.56))
    ratio = min(max_width / cutout.width, max_height / cutout.height)
    cutout = cutout.resize(
        (max(1, round(cutout.width * ratio)), max(1, round(cutout.height * ratio))),
        Image.Resampling.LANCZOS,
    )
    rotation = direction.bottle_rotation_degrees
    if slide_count > 1:
        rotation += (-1.5, 1.5, 0.0)[slide_index]
    if rotation:
        cutout = cutout.rotate(rotation, resample=Image.Resampling.BICUBIC, expand=True)

    placement = direction.bottle_placement
    # Text-led retail artwork needs a reliable clear column. A director may request a centred hero,
    # but the deterministic compositor always resolves it to a side before any copy is placed.
    if placement == "center":
        placement = "right" if slide_index % 2 == 0 else "left"
    if slide_count > 1 and slide_index == 2:
        placement = "left" if placement == "right" else "right"
    side_margin = int(width * 0.065)
    if placement == "left":
        x = side_margin
    elif placement == "right":
        x = width - cutout.width - side_margin
    else:
        x = (width - cutout.width) // 2
    y = height - cutout.height - int(height * (0.055 if slide_index != 1 else 0.025))
    x, y = max(0, x), max(0, y)

    base = _hex_rgba(_darkest_color(direction.palette))
    reference = Image.new("RGBA", size, base)
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow_mask = cutout.getchannel("A").filter(ImageFilter.GaussianBlur(max(9, width // 48)))
    shadow_mask = shadow_mask.point(lambda value: round(value * 0.35))
    shadow = Image.new("RGBA", cutout.size, (0, 0, 0, 0))
    shadow.putalpha(shadow_mask)
    overlay.alpha_composite(shadow, (x + width // 70, y + height // 100))
    overlay.alpha_composite(cutout, (x, y))
    reference = Image.alpha_composite(reference, overlay)

    # Transparent mask pixels may be edited; opaque bottle pixels are protected.
    mask = Image.new("RGBA", size, (0, 0, 0, 0))
    protected = Image.new("RGBA", cutout.size, (255, 255, 255, 0))
    protected.putalpha(cutout.getchannel("A"))
    mask.alpha_composite(protected, (x, y))

    return _png_bytes(reference), _png_bytes(mask), _png_bytes(overlay)


def _openai_scene_prompt(
    request: RenderRequest, direction: CreativeDirection, beat: str
) -> str:
    props = ", ".join(_safe_prompt_label(value) for value in direction.props)
    avoid = ", ".join(_safe_prompt_label(value) for value in direction.avoid)
    return (
        "Use the attached layout reference as the locked composition for a high-end social media "
        "advertisement. The existing bottle is protected: preserve its exact position, proportions, "
        "silhouette, cap, label, colors, and every package detail. Build the editable environment "
        "naturally around it and create realistic contact, rim, and reflected light without covering "
        f"the product. Campaign concept: {direction.concept_title}. Slide beat: {beat}. Visual story: "
        f"{direction.visual_story} Mood: {direction.mood}. Environment: {direction.environment}. "
        f"Props: {props}. Lighting: {direction.lighting}. Camera: {direction.camera}. Composition: "
        f"{direction.composition}. Occasion treatment: {direction.holiday_connection} Category cue: "
        f"{direction.category_connection} Palette: {', '.join(direction.palette)}. Leave intentional "
        f"negative space near the {direction.copy_position} for copy added later. Photorealistic "
        "commercial art direction with dimensional depth and a distinctive campaign idea. Do not add "
        "another bottle, package, drinking glass, person, hand, face, readable text, logo, watermark, "
        f"or generated label. Avoid: {avoid}. Adult, tasteful licensed-retailer context."
    )


def _openai_fallback_background_prompt(
    request: RenderRequest, direction: CreativeDirection, beat: str
) -> str:
    return (
        f"Create a distinctive photorealistic commercial advertising BACKGROUND. Concept: "
        f"{direction.concept_title}. Slide beat: {beat}. Story: {direction.visual_story}. Environment: "
        f"{direction.environment}. Lighting: {direction.lighting}. Mood: {direction.mood}. Palette: "
        f"{', '.join(direction.palette)}. Occasion: {direction.holiday_connection}. Leave negative "
        f"space near the {direction.copy_position}. Background only: no bottle, package, product, "
        "glass, person, hand, readable text, logo, label, or watermark."
    )


def _compose_directed_social_post(
    scene_bytes: bytes,
    exact_overlay_bytes: bytes,
    request: RenderRequest,
    direction: CreativeDirection,
    slide_index: int,
    slide_count: int,
    size: tuple[int, int],
) -> tuple[bytes, int, int, dict[str, Any]]:
    """Restore the exact product and add format-native, crisp copy."""
    from PIL import Image, ImageDraw

    width, height = size
    with Image.open(BytesIO(scene_bytes)) as opened:
        canvas = opened.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    with Image.open(BytesIO(exact_overlay_bytes)) as opened:
        exact_overlay = opened.convert("RGBA")
    bottle_bounds = exact_overlay.getchannel("A").getbbox()
    if bottle_bounds is None:
        raise ValueError("The positioned bottle overlay contains no visible pixels")
    canvas = Image.alpha_composite(canvas, exact_overlay)

    preferred_position = direction.copy_position
    if slide_count > 1 and slide_index == 2:
        preferred_position = "right" if preferred_position == "left" else "left"
    layout = _resolve_copy_layout(size, preferred_position, bottle_bounds)
    canvas = Image.alpha_composite(canvas, _copy_legibility_panel(size, layout))
    # Re-overlay after the panel too: generated pixels and readability gradients never obscure label.
    canvas = Image.alpha_composite(canvas, exact_overlay)
    draw = ImageDraw.Draw(canvas)
    margin = int(width * 0.065)
    accent = _hex_rgba(_best_accent(direction.palette))
    white = (250, 248, 242, 255)
    muted = (222, 224, 226, 255)
    dark = (14, 17, 22, 255)

    store_font = _load_font(max(15, width // 52), bold=True)
    kicker_font = _load_font(max(16, width // 48), bold=True)
    product_font = _load_font(max(20, width // 36), bold=False)
    small_font = _load_font(max(13, width // 66), bold=False)
    price_font = _load_font(max(27, width // 29), bold=True)

    x, y, copy_width = layout.x, layout.y, layout.width
    align = layout.align
    text_anchor = "ma" if align == "center" else None

    store_name = _short_poster_copy(
        request.store_name or "THE BOTTLE SHOP",
        max_words=4,
        max_chars=30,
        fallback="THE BOTTLE SHOP",
    ).upper()
    draw.text((x, y), store_name, font=store_font, fill=muted, anchor=text_anchor)
    y += int(height * 0.045)
    kicker = _short_poster_copy(
        direction.poster_kicker,
        max_words=3,
        max_chars=24,
        fallback="FEATURED POUR",
    ).upper()
    draw.text((x, y), kicker, font=kicker_font, fill=accent, anchor=text_anchor)
    y += int(height * 0.04)

    headline = _slide_headline(request, direction, slide_index, slide_count)
    headline_font = _fit_display_font(
        draw,
        headline,
        copy_width,
        archetype=direction.archetype,
        starting_size=max(42, width // 16),
    )
    lines = _poster_lines(draw, headline, headline_font, copy_width, max_lines=2)
    line_height = _font_line_height(draw, headline_font)
    for line in lines:
        text_x = x if align == "left" else width // 2
        draw.text(
            (text_x, y),
            line,
            font=headline_font,
            fill=white,
            stroke_width=1,
            anchor=text_anchor,
        )
        y += line_height
    y += int(height * 0.018)

    if slide_count == 1 or slide_index != 1:
        product_name = _short_poster_copy(
            request.product_name,
            max_words=5,
            max_chars=42,
            fallback="Featured Bottle",
        )
        product_lines = _poster_lines(
            draw, product_name, product_font, copy_width, max_lines=2
        )
        product_height = _font_line_height(draw, product_font) * len(product_lines)
        if y + product_height <= layout.bottom:
            for line in product_lines:
                text_x = x if align == "left" else width // 2
                draw.text(
                    (text_x, y), line, font=product_font, fill=muted, anchor=text_anchor
                )
                y += _font_line_height(draw, product_font)

    if request.price and slide_index != 1:
        price = request.price if request.price.startswith("$") else f"${request.price}"
        box = draw.textbbox((0, 0), price, font=price_font)
        padding_x, padding_y = width // 45, height // 120
        box_width = box[2] - box[0] + padding_x * 2
        box_height = box[3] - box[1] + padding_y * 2
        box_x = x if align == "left" else (width - box_width) // 2
        box_y = y + int(height * 0.02)
        if box_y + box_height <= layout.bottom:
            draw.rounded_rectangle(
                (box_x, box_y, box_x + box_width, box_y + box_height),
                radius=max(8, height // 90),
                fill=accent,
            )
            draw.text(
                (box_x + padding_x, box_y + padding_y - box[1]),
                price,
                font=price_font,
                fill=dark,
            )
            y = int(box_y + box_height + int(height * 0.018))

    if slide_count == 1:
        cta = _short_poster_copy(
            direction.poster_cta,
            max_words=4,
            max_chars=28,
            fallback="Find It In Store",
        )
        cta_font = _fit_plain_font(
            draw,
            cta,
            copy_width,
            starting_size=max(20, width // 36),
        )
        cta_lines = [cta]
        cta_height = _font_line_height(draw, cta_font)
        if y + cta_height <= layout.bottom:
            for line in cta_lines:
                text_x = x if align == "left" else width // 2
                draw.text(
                    (text_x, y), line, font=cta_font, fill=white, anchor=text_anchor
                )
                y += _font_line_height(draw, cta_font)

    disclaimer_x, disclaimer_width = _disclaimer_column(size, bottle_bounds)
    disclaimer_lines = _wrap_all_text(draw, request.disclaimer, small_font, disclaimer_width)
    disclaimer_line_height = _font_line_height(draw, small_font)
    disclaimer_y = height - margin - disclaimer_line_height * len(disclaimer_lines)
    disclaimer_bounds = (
        disclaimer_x - 8,
        disclaimer_y - 5,
        disclaimer_x + disclaimer_width + 8,
        height - margin + 4,
    )
    draw.rounded_rectangle(disclaimer_bounds, radius=6, fill=(8, 10, 14, 155))
    for line in disclaimer_lines:
        draw.text((disclaimer_x, disclaimer_y), line, font=small_font, fill=muted)
        disclaimer_y += disclaimer_line_height
    if slide_count > 1:
        marker = f"{slide_index + 1}/{slide_count}"
        marker_width = draw.textbbox((0, 0), marker, font=small_font)[2]
        draw.text((width - margin - marker_width, margin), marker, font=small_font, fill=muted)

    # Absolute final safeguard: no deterministic copy can ever be visible over the bottle or label.
    canvas = Image.alpha_composite(canvas, exact_overlay)

    output = BytesIO()
    canvas.convert("RGB").save(output, format="PNG", optimize=True)
    copy_left = layout.x - layout.width // 2 if layout.align == "center" else layout.x
    return (
        output.getvalue(),
        width,
        height,
        {
            "resolved_copy_position": layout.position,
            "copy_bounds": [copy_left, layout.y, copy_left + layout.width, layout.bottom],
            "bottle_bounds": list(bottle_bounds),
            "disclaimer_bounds": list(disclaimer_bounds),
            "disclaimer_lines": disclaimer_lines,
            "poster_headline": headline,
        },
    )


@dataclass(frozen=True, slots=True)
class _CopyLayout:
    position: str
    x: int
    y: int
    width: int
    bottom: int
    align: str


def _resolve_copy_layout(
    size: tuple[int, int], preferred: str, bottle_bounds: tuple[int, int, int, int]
) -> _CopyLayout:
    width, height = size
    margin = int(width * 0.065)
    gap = int(width * 0.04)
    left_width = max(1, bottle_bounds[0] - gap - margin)
    right_x = bottle_bounds[2] + gap
    right_width = max(1, width - margin - right_x)
    top_bottom = max(margin + 1, bottle_bounds[1] - gap)
    bottom_y = min(height - margin - 1, bottle_bounds[3] + gap)
    candidates = {
        "left": _CopyLayout("left", margin, margin, left_width, height - margin, "left"),
        "right": _CopyLayout(
            "right", right_x, margin, right_width, height - margin, "left"
        ),
        "top": _CopyLayout(
            "top", width // 2, margin, width - margin * 2, top_bottom, "center"
        ),
        "bottom": _CopyLayout(
            "bottom", width // 2, bottom_y, width - margin * 2, height - margin, "center"
        ),
    }

    def usable(layout: _CopyLayout) -> bool:
        area_height = layout.bottom - layout.y
        min_width = int(width * (0.3 if layout.position in {"left", "right"} else 0.6))
        min_height = int(height * (0.34 if layout.position in {"left", "right"} else 0.22))
        return layout.width >= min_width and area_height >= min_height

    preferred_layout = candidates.get(preferred)
    if preferred_layout is not None and usable(preferred_layout):
        return preferred_layout
    usable_candidates = [layout for layout in candidates.values() if usable(layout)]
    if usable_candidates:
        return max(usable_candidates, key=lambda layout: layout.width * (layout.bottom - layout.y))
    return max(candidates.values(), key=lambda layout: layout.width * (layout.bottom - layout.y))


def _copy_legibility_panel(size: tuple[int, int], layout: _CopyLayout) -> Any:
    from PIL import Image, ImageDraw, ImageFilter

    width, height = size
    panel = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(panel)
    padding = int(width * 0.025)
    left = layout.x - layout.width // 2 if layout.align == "center" else layout.x
    box = (
        max(0, left - padding),
        max(0, layout.y - padding),
        min(width, left + layout.width + padding),
        min(height, layout.bottom + padding),
    )
    draw.rectangle(box, fill=(7, 10, 16, 165))
    return panel.filter(ImageFilter.GaussianBlur(max(12, width // 32)))


def _slide_headline(
    request: RenderRequest,
    direction: CreativeDirection,
    slide_index: int,
    slide_count: int,
) -> str:
    if slide_count == 1 or slide_index == 0:
        return _short_poster_copy(
            direction.poster_headline,
            max_words=5,
            max_chars=32,
            fallback=direction.concept_title,
        )
    if slide_index == 1:
        holiday = _first_string(request.extra.get("holiday_names")) or request.theme_label
        return _short_poster_copy(
            f"For {holiday}" if holiday else direction.poster_kicker,
            max_words=4,
            max_chars=28,
            fallback=direction.poster_headline,
        )
    return _short_poster_copy(
        direction.poster_cta,
        max_words=4,
        max_chars=28,
        fallback="Find It In Store",
    )


def _short_poster_copy(
    value: str, *, max_words: int, max_chars: int, fallback: str
) -> str:
    """Return complete short words only; poster copy never uses an ellipsis."""
    normalized = " ".join(value.replace("…", " ").replace("...", " ").split()).strip()
    words = normalized.strip(" .,:;!?-—").split()
    selected: list[str] = []
    for word in words:
        candidate = " ".join([*selected, word])
        if selected and (len(selected) >= max_words or len(candidate) > max_chars):
            break
        if not selected and len(word) > max_chars:
            break
        selected.append(word)
    result = " ".join(selected).strip()
    if result:
        return result
    clean_fallback = " ".join(fallback.replace("…", " ").replace("...", " ").split())
    return " ".join(clean_fallback.split()[:max_words])[:max_chars].strip()


def _poster_lines(
    draw: Any, text: str, font: Any, max_width: int, *, max_lines: int
) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
            lines.append(current)
            if len(lines) == max_lines:
                return lines
            current = word
        else:
            current = candidate
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines or [text]


def _fit_display_font(
    draw: Any,
    text: str,
    max_width: int,
    *,
    archetype: str,
    starting_size: int,
) -> Any:
    for size in range(starting_size, 31, -3):
        font = _load_display_font(size, archetype)
        lines = _wrap_all_text(draw, text, font, max_width)
        if len(lines) <= 2 and all(
            draw.textbbox((0, 0), line, font=font)[2] <= max_width for line in lines
        ):
            return font
    return _load_display_font(31, archetype)


def _fit_plain_font(
    draw: Any, text: str, max_width: int, *, starting_size: int
) -> Any:
    for size in range(starting_size, 15, -2):
        font = _load_font(size, bold=False)
        if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
            return font
    return _load_font(15, bold=False)


def _wrap_all_text(draw: Any, text: str, font: Any, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [text]


def _disclaimer_column(
    size: tuple[int, int], bottle_bounds: tuple[int, int, int, int]
) -> tuple[int, int]:
    width, _ = size
    margin = int(width * 0.065)
    gap = int(width * 0.035)
    left_width = max(1, bottle_bounds[0] - gap - margin)
    right_x = bottle_bounds[2] + gap
    right_width = max(1, width - margin - right_x)
    if right_width > left_width:
        return right_x, right_width
    return margin, left_width


def _hex_rgba(value: str) -> tuple[int, int, int, int]:
    cleaned = value.lstrip("#")
    if len(cleaned) != 6:
        return 214, 168, 75, 255
    try:
        return int(cleaned[:2], 16), int(cleaned[2:4], 16), int(cleaned[4:], 16), 255
    except ValueError:
        return 214, 168, 75, 255


def _color_luminance(value: str) -> float:
    red, green, blue, _ = _hex_rgba(value)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _darkest_color(palette: list[str]) -> str:
    valid = [value for value in palette if value.startswith("#")]
    return min(valid, key=_color_luminance) if valid else "#161A22"


def _best_accent(palette: list[str]) -> str:
    valid = [value for value in palette if value.startswith("#")]
    if not valid:
        return "#D6A84B"
    mid_bright = [value for value in valid if _color_luminance(value) >= 100]
    return max(mid_bright or valid, key=_color_luminance)


def _png_bytes(image: Any) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _first_string(value: Any) -> str | None:
    if isinstance(value, list) and value and isinstance(value[0], str):
        return value[0]
    return None


def _load_font(size: int, *, bold: bool) -> Any:
    from PIL import ImageFont

    filenames = (
        ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf")
        if bold
        else ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf")
    )
    roots = (
        Path("C:/Windows/Fonts"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/liberation2"),
    )
    for root in roots:
        for filename in filenames:
            candidate = root / filename
            if candidate.is_file():
                return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


def _load_display_font(size: int, archetype: str) -> Any:
    from PIL import ImageFont

    serif = archetype in {"heritage_craft", "editorial_magazine", "festive_still_life"}
    filenames = (
        ("georgiab.ttf", "Georgia Bold.ttf", "DejaVuSerif-Bold.ttf")
        if serif
        else ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf")
    )
    roots = (
        Path("C:/Windows/Fonts"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/liberation2"),
    )
    for root in roots:
        for filename in filenames:
            candidate = root / filename
            if candidate.is_file():
                return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


def _wrap_text(draw: Any, text: str, font: Any, max_width: int, *, max_lines: int) -> list[str]:
    words = " ".join(text.split()).split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        box = draw.textbbox((0, 0), candidate, font=font)
        if current and box[2] - box[0] > max_width:
            lines.append(current)
            current = word
            if len(lines) == max_lines - 1:
                break
        else:
            current = candidate
    if current and len(lines) < max_lines:
        remaining_start = sum(len(line.split()) for line in lines)
        remaining = words[remaining_start:]
        final = " ".join(remaining) if len(lines) == max_lines - 1 else current
        if draw.textbbox((0, 0), final, font=font)[2] > max_width:
            while final and draw.textbbox((0, 0), final + "…", font=font)[2] > max_width:
                final = final[:-1]
            final = final.rstrip() + "…"
        lines.append(final)
    return lines or [text]


def _font_line_height(draw: Any, font: Any) -> int:
    box = draw.textbbox((0, 0), "Ag", font=font)
    return round((int(box[3]) - int(box[1])) * 1.2)


def _trim_response_text(response: httpx.Response) -> str:
    text = response.text.strip().replace("\n", " ")
    return text[:1000]


def get_creative_renderer(
    settings: Settings,
    *,
    session: AsyncSession | None = None,
    organization_id: uuid.UUID | None = None,
) -> CreativeRenderer:
    """Pick the renderer from config.

    With GCP configured, use Vertex Imagen. Otherwise keep the explicit null fallback for local dev.
    """
    if settings.ai_provider in {AIProvider.OPENAI, AIProvider.CUSTOM}:
        client = get_openai_media_client(settings, session=session, organization_id=organization_id)
        if client is None:
            return NullCreativeRenderer()
        return OpenAISocialRenderer(
            client,
            name="custom-social" if settings.ai_provider is AIProvider.CUSTOM else "openai-social",
        )
    if settings.ai_provider is AIProvider.GEMINI:
        if settings.gemini_api_key is None:
            return NullCreativeRenderer()
        return OpenAISocialRenderer(
            GoogleMediaClient(
                api_key=settings.gemini_api_key.get_secret_value(),
                base_url=settings.gemini_base_url,
                text_model=settings.gemini_text_model,
                image_model=settings.gemini_image_model,
                session=session,
                organization_id=organization_id,
            ),
            name="gemini-social",
        )
    if settings.gcp_project and settings.ai_provider in {AIProvider.AUTO, AIProvider.VERTEX}:
        return OpenAISocialRenderer(
            GoogleMediaClient(
                project=settings.gcp_project,
                location=settings.vertex_ai_image_location or settings.vertex_ai_location,
                text_model=settings.vertex_ai_gemini_model,
                image_model=settings.vertex_ai_image_model,
                service_account_json=(
                    settings.vertex_service_account_json.get_secret_value()
                    if settings.vertex_service_account_json
                    else None
                ),
                session=session,
                organization_id=organization_id,
            ),
            name="vertex-social",
        )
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
