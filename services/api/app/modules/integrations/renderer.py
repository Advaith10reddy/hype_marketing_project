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
from app.modules.compliance.checker import find_terms
from app.modules.compliance.rules import DIRECT_COMMERCE, PURCHASE_PROMPT
from app.modules.generation.creative_direction import (
    CreativeDirection,
    archetype_uses_serif,
    creative_director_prompt,
    fallback_direction,
    theme_signals,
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
    #: The corner badge on the poster. Despite the name this is *availability* wording, not a shelf
    #: price — `_price_tag_text` replaces anything price-shaped with `DEFAULT_AVAILABILITY_TAG`,
    #: because Meta treats a price on an alcohol post as an offer to sell.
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

    async def _plan_direction(
        self, request: RenderRequest
    ) -> tuple[CreativeDirection, list[str], Any, bool, bytes]:
        """Choose the art direction for a request.

        Extracted so the still path and the video-frame path plan identically. A clip whose art
        direction was chosen by different code than the poster it ships beside would read as a
        different campaign, which is exactly what the concept library exists to prevent.

        Returns the cutout alongside the direction. The `None` check lives here, so handing the bytes
        back is what lets both callers use them without re-proving they exist.
        """
        if request.product_image_bytes is None:
            raise ValueError("A bottle cutout is required for directed social rendering")

        import anyio

        palette = await anyio.to_thread.run_sync(
            _extract_product_palette, request.product_image_bytes
        )
        post_type = str(request.extra.get("post_type") or "single_image")
        recent = request.extra.get("recent_creatives")
        recent_creatives = recent if isinstance(recent, list) else []
        holidays = [str(value) for value in (request.extra.get("holiday_names") or [])]
        category = str(request.extra.get("category") or "spirits")
        product_facts = _verified_product_facts(request, category)
        event_badge = _poster_event_badge(request)
        poster_offer = _price_tag_text(request.price)
        store_location = _poster_store_location(request)
        # Occasion first, bottle second: with nothing on the calendar the pack's own colours and
        # category choose the concept, which is what stops a quiet week looking identical.
        signals = theme_signals(holidays=holidays, theme=request.theme_label, palette=palette)
        direction = fallback_direction(
            category=category,
            product_name=request.product_name,
            signals=signals,
            palette=palette,
            post_type=post_type,
            target_date=str(request.extra.get("target_date") or ""),
            recent_creatives=recent_creatives,
            poster_offer=poster_offer,
            product_facts=product_facts,
            event_badge=event_badge,
            store_location=store_location,
            compliance_line=request.disclaimer,
        )
        used_fallback = False
        director_data = {
            "product_name": _safe_prompt_label(request.product_name),
            "category": _safe_prompt_label(category),
            "subcategory": _safe_prompt_label(str(request.extra.get("subcategory") or "")),
            "brand": _safe_prompt_label(str(request.extra.get("brand") or "")),
            "region": _safe_prompt_label(str(request.extra.get("region") or "")),
            "visible_product_palette": palette,
            "holiday_names": [_safe_prompt_label(str(value)) for value in holidays[:3]],
            "event_titles": [
                _safe_prompt_label(str(value))
                for value in (request.extra.get("event_titles") or [])[:3]
            ],
            "theme": _safe_prompt_label(request.theme_label or ""),
            "theme_signals": signals.as_dict(),
            "campaign_goal": _safe_prompt_label(str(request.extra.get("campaign_goal") or "auto")),
            "engagement_type": _safe_prompt_label(
                str(request.extra.get("engagement_type") or "none")
            ),
            "caption_hook": _safe_prompt_label(request.headline or ""),
            "call_to_action": _safe_prompt_label(request.cta or ""),
            "store_name": _safe_prompt_label(request.store_name or "Westford Wines and Spirits"),
            "store_location": store_location,
            "poster_offer": poster_offer,
            "verified_product_facts": product_facts,
            "compliance_line": _safe_prompt_label(request.disclaimer),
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
            planned_direction = _ground_poster_copy(
                planned_direction,
                fallback=direction,
                event_badge=event_badge,
                poster_offer=poster_offer,
                product_facts=product_facts,
                store_location=store_location,
                compliance_line=request.disclaimer,
            )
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

        return direction, palette, signals, used_fallback, request.product_image_bytes

    async def plan_video_treatment(
        self,
        *,
        concept: Any,
        request_data: dict[str, Any],
        fallback: Any,
        allow_characters: bool = False,
        image_bytes: bytes,
        image_content_type: str = "image/png",
    ) -> Any:
        """Ask the director for a beat-by-beat treatment, falling back to the supplied one.

        Lives on the renderer for the same reason `_plan_direction` does: the media client is behind
        this boundary, and putting the call here keeps the generation service free of provider
        details. A director failure is never fatal — the deterministic fallback is a weaker video,
        not a broken one.
        """
        from app.modules.generation.prompts import (
            ANTI_GENERIC_RULES,
            COMPLIANCE_RULES,
            INJECTION_GUARD,
        )
        from app.modules.generation.video_treatment import VideoTreatment, video_director_prompt

        prompt = video_director_prompt(
            request_data=request_data,
            concept=concept,
            fallback=fallback,
            allow_characters=allow_characters,
            compliance_rules=COMPLIANCE_RULES,
            anti_generic_rules=ANTI_GENERIC_RULES,
            injection_guard=INJECTION_GUARD,
        )
        try:
            planned = await self._client.plan_creative(
                prompt, image_bytes=image_bytes, image_content_type=image_content_type
            )
            return VideoTreatment.model_validate(planned)
        except Exception as exc:
            logger.warning("video_treatment_fallback", extra={"reason": str(exc)[:200]})
            return fallback

    async def render_frames(self, request: RenderRequest, *, count: int) -> list[RenderedCreative]:
        """Clean scene frames for video assembly — no poster copy composited.

        The still path stamps the five copy tiers onto every frame it returns. A video beat carries
        its own on-screen line from the treatment, so handing the assembler a finished poster would
        put two competing blocks of type on the same frame. These are the same art-directed scenes,
        returned before any copy is drawn on them.

        Falls back to the fully composed poster when the integrated path is unavailable: a frame with
        doubled type is a worse video, but a draft with no media at all is a blocked one.
        """
        import anyio

        direction, palette, signals, used_fallback, cutout = await self._plan_direction(request)
        post_type = str(request.extra.get("post_type") or "reel")
        size = _format_size(post_type)
        frames: list[RenderedCreative] = []

        raw_video_beats = request.extra.get("video_beats")
        video_beats = raw_video_beats if isinstance(raw_video_beats, list) else []

        for index in range(max(1, count)):
            beat = _video_beat_brief(video_beats, index, count)
            try:
                scene = await self._client.edit_image(
                    _integrated_video_frame_prompt(request, direction, beat),
                    image_bytes=cutout,
                    image_content_type=request.product_image_content_type or "image/png",
                    size=f"{size[0]}x{size[1]}",
                )
                image_bytes = scene.data
                mode = "integrated_scene_clean"
            except Exception as exc:
                # Any provider failure falls back the same way — see the docstring.
                logger.warning(
                    "video_frame_fallback",
                    extra={"reason": str(exc)[:200], "product": request.product_name},
                )
                exact_overlay = await anyio.to_thread.run_sync(
                    _build_product_overlay, cutout, direction, size, index, 1
                )
                generated = await self._client.generate_image(
                    _background_scene_prompt(request, direction, beat),
                    size=f"{size[0]}x{size[1]}",
                )
                image_bytes = await anyio.to_thread.run_sync(
                    _compose_clean_video_frame,
                    generated.data,
                    exact_overlay,
                    size,
                )
                mode = "clean_scene_exact_overlay_fallback"

            frames.append(
                RenderedCreative(
                    image_bytes=image_bytes,
                    content_type="image/png",
                    width=size[0],
                    height=size[1],
                    metadata={
                        "direction": direction.model_dump(mode="json"),
                        "beat": beat,
                        "beat_index": index,
                        "generation_mode": mode,
                        "director_fallback": used_fallback,
                        "product_palette": palette,
                        "theme_signals": signals.as_dict(),
                    },
                )
            )
        return frames

    async def render_set(self, request: RenderRequest) -> list[RenderedCreative]:
        import anyio

        direction, palette, signals, used_fallback, cutout = await self._plan_direction(request)
        post_type = str(request.extra.get("post_type") or "single_image")

        slide_count = 3 if post_type == "carousel" else 1
        output: list[RenderedCreative] = []
        for index in range(slide_count):
            size = _format_size(post_type)
            exact_overlay = await anyio.to_thread.run_sync(
                _build_product_overlay,
                cutout,
                direction,
                size,
                index,
                slide_count,
            )
            beat = _slide_beat(index, slide_count)

            # Preferred path: hand the real cutout to the image model and let it build one physically
            # integrated photograph around it — contact shadows, colour bounce, 3D typography. This
            # is the difference between an advertisement and a collage.
            integrated: Any | None = None
            integration_error: str | None = None
            try:
                integrated = await self._client.edit_image(
                    _integrated_scene_prompt(request, direction, beat),
                    image_bytes=cutout,
                    image_content_type=request.product_image_content_type or "image/png",
                    size=f"{size[0]}x{size[1]}",
                )
            except Exception as exc:
                # Never lose the post over art direction. The two-stage compositor below still
                # produces a publishable, compliant frame — it just looks flatter.
                integration_error = str(exc)[:200]
                logger.warning(
                    "integrated_render_fallback",
                    extra={"reason": integration_error, "product": request.product_name},
                )

            if integrated is not None:
                image_bytes, width, height, layout_meta = await anyio.to_thread.run_sync(
                    _stamp_legal_line,
                    integrated.data,
                    request,
                    size,
                )
                generation_mode = "integrated_scene_with_stamped_legal_line"
            else:
                # The scene model never receives bottle pixels here. It creates an empty advertising
                # set and the exact local cutout is composited once afterwards, which prevents a
                # model-rendered second bottle sitting beside the real product.
                generated = await self._client.generate_image(
                    _background_scene_prompt(request, direction, beat),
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
                generation_mode = "background_generation_exact_overlay"
                layout_meta = {**layout_meta, "integration_error": integration_error}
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
                        "theme_signals": signals.as_dict(),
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
                "aspectRatio": _request_aspect_ratio(request),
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
                "imageConfig": {"aspectRatio": _request_aspect_ratio(request)},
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
    # No price is ever described to an image model: it would render one into the artwork, where no
    # reviewer can remove it. The badge is availability wording instead.
    pieces.append(f"Corner badge text, rendered cleanly: {_price_tag_text(request.price)}.")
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


def _is_imagen_model(model: str) -> bool:
    """Imagen publishes on `:predict`; Gemini image models publish on `:generateContent`."""
    return model.strip().lower().startswith("imagen")


def _request_aspect_ratio(request: RenderRequest) -> str:
    """Honour an explicit ratio, else match the format the directed renderer would have used."""
    explicit = str(request.extra.get("aspect_ratio") or "").strip()
    if explicit:
        return explicit
    return "9:16" if str(request.extra.get("post_type") or "") == "story" else "4:5"


def _safe_prompt_label(value: str) -> str:
    return " ".join(value.replace("<", " ").replace(">", " ").split())[:120]


def _verified_product_facts(request: RenderRequest, category: str) -> list[str]:
    """Return only catalog-backed fact strings; never derive claims from the pack image or name."""
    raw_facts = request.extra.get("verified_product_facts")
    if isinstance(raw_facts, list):
        has_verified_facts = True
        facts = [_safe_prompt_label(str(value)) for value in raw_facts if str(value).strip()]
    else:
        has_verified_facts = False
        facts = []
    if not has_verified_facts:
        subcategory = _safe_prompt_label(str(request.extra.get("subcategory") or ""))
        facts.append((subcategory or category.replace("_", " ")).title())
        region = _safe_prompt_label(str(request.extra.get("region") or ""))
        if region:
            facts.append(f"Region: {region}")
        specifications: list[str] = []
        abv = _safe_prompt_label(str(request.extra.get("abv") or ""))
        if abv:
            specifications.append(f"{abv.rstrip('%')}% ABV")
        size_ml = _safe_prompt_label(str(request.extra.get("size_ml") or ""))
        if size_ml:
            specifications.append(f"{size_ml} ML")
        if specifications:
            facts.append(" • ".join(specifications))

    unique: list[str] = []
    seen: set[str] = set()
    for fact in facts:
        normalized = fact.casefold()
        if fact and normalized not in seen:
            unique.append(fact[:120])
            seen.add(normalized)
    return unique[:8]


def _poster_event_badge(request: RenderRequest) -> str:
    """Resolve a truthful Tier 1 badge from the active calendar or engagement mechanic."""
    holidays = request.extra.get("holiday_names")
    events = request.extra.get("event_titles")
    candidates = [
        *(holidays if isinstance(holidays, list) else []),
        *(events if isinstance(events, list) else []),
    ]
    source = next((str(value) for value in candidates if str(value).strip()), "")
    if not source and request.theme_label:
        source = request.theme_label.split("(", 1)[0].strip()
    if not source and str(request.extra.get("engagement_type") or "") == "guess_price":
        source = "Bottle Challenge"
    source = _safe_prompt_label(source or "Bottle Spotlight")
    if len(source.split()) == 1:
        source = f"{source} Special"
    return _short_poster_copy(
        source,
        max_words=4,
        max_chars=32,
        fallback="Bottle Spotlight",
    ).upper()


def _poster_store_location(request: RenderRequest) -> str:
    explicit = _safe_prompt_label(str(request.extra.get("store_location") or ""))
    if explicit:
        return explicit
    city = _safe_prompt_label(str(request.extra.get("store_city") or "Westford"))
    state = _safe_prompt_label(str(request.extra.get("store_state") or "Massachusetts"))
    if state.upper() == "MA":
        state = "Massachusetts"
    return f"{city}, {state}"


def _ground_poster_copy(
    direction: CreativeDirection,
    *,
    fallback: CreativeDirection,
    event_badge: str,
    poster_offer: str,
    product_facts: list[str],
    store_location: str,
    compliance_line: str,
) -> CreativeDirection:
    """Keep creative phrasing, but replace every factual tier with trusted request data."""
    allowed_facts = {fact.casefold(): fact for fact in product_facts}
    selected_facts: list[str] = []
    for candidate in direction.poster_copy.tier_4_product_details:
        matched = allowed_facts.get(_safe_prompt_label(candidate).casefold())
        if matched and matched not in selected_facts:
            selected_facts.append(matched)
    if not selected_facts:
        selected_facts = fallback.poster_copy.tier_4_product_details

    headline = _short_poster_copy(
        direction.poster_copy.tier_2_creative_headline,
        max_words=7,
        max_chars=52,
        fallback=fallback.poster_copy.tier_2_creative_headline,
    )
    if not 3 <= len(headline.split()) <= 7:
        headline = fallback.poster_copy.tier_2_creative_headline

    cta = _short_poster_copy(
        direction.poster_copy.tier_5_cta,
        max_words=5,
        max_chars=40,
        fallback=fallback.poster_copy.tier_5_cta,
    )
    if not 2 <= len(cta.split()) <= 5:
        cta = fallback.poster_copy.tier_5_cta
    if find_terms(cta, DIRECT_COMMERCE + PURCHASE_PROMPT):
        # "BUY NOW" or "DM TO ORDER" burned into the artwork is the direct-sales framing Meta
        # prohibits, and unlike a caption nobody can edit it out afterwards. The fallback CTA is
        # availability wording, which is always publishable.
        cta = fallback.poster_copy.tier_5_cta

    grounded = direction.poster_copy.model_copy(
        update={
            "tier_1_event_badge": event_badge,
            "tier_2_creative_headline": headline,
            "tier_3_offer": poster_offer,
            "tier_4_product_details": selected_facts[:2],
            "tier_5_cta": cta,
            "tier_5_store_location": store_location,
            "tier_5_compliance": compliance_line,
        }
    )
    return direction.model_copy(update={"poster_copy": grounded})


def _format_size(post_type: str) -> tuple[int, int]:
    # Reels and video are 9:16 like stories. Rendering them at 4:5 and letterboxing into a vertical
    # frame throws away a third of the only format where vertical space is the whole advantage.
    if post_type in {"story", "reel", "video"}:
        return 1088, 1920
    return 1088, 1360


def _slide_beat(index: int, count: int) -> str:
    if count == 1:
        return "hero reveal"
    beats = (
        "hero reveal",
        "occasion and atmosphere",
        "product close and call to action",
        "resolution and transition to the store end card",
    )
    if index < len(beats):
        return beats[index]
    return f"story beat {index + 1} of {count}"


def _video_beat_brief(video_beats: list[Any], index: int, count: int) -> str:
    """Translate one validated treatment beat into the image model's keyframe brief."""
    if index < len(video_beats) and isinstance(video_beats[index], dict):
        raw = video_beats[index]
        shot = _safe_prompt_label(str(raw.get("shot") or ""))
        event = _safe_prompt_label(str(raw.get("event") or ""))
        if shot or event:
            return f"Shot: {shot}. Event culmination: {event}.".strip()
    return _slide_beat(index, count)


def _extract_product_palette(cutout_bytes: bytes) -> list[str]:
    """Extract visible bottle colors so art direction relates to the actual pack design."""
    from collections import Counter

    from PIL import Image, ImageDraw

    with Image.open(BytesIO(cutout_bytes)) as opened:
        had_alpha = "A" in opened.getbands()
        image = opened.convert("RGBA")
    if not had_alpha:
        for point in (
            (0, 0),
            (image.width - 1, 0),
            (0, image.height - 1),
            (image.width - 1, image.height - 1),
        ):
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
        tuple(min(255, (channel // 24) * 24 + 12) for channel in pixel) for pixel in visible_pixels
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


def _build_product_overlay(
    cutout_bytes: bytes,
    direction: CreativeDirection,
    size: tuple[int, int],
    slide_index: int,
    slide_count: int,
) -> bytes:
    """Position the exact cutout for one final compositor pass."""
    from PIL import Image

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

    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    overlay.alpha_composite(cutout, (x, y))
    return _png_bytes(overlay)


def _stamp_legal_line(
    scene_bytes: bytes,
    request: RenderRequest,
    size: tuple[int, int],
) -> tuple[bytes, int, int, dict[str, Any]]:
    """Draw the age and responsibility line onto a finished scene, crisply and correctly.

    The one piece of text that does not go through the image model. Everything else gains from being
    rendered as a physical object in the scene; this gains nothing and risks everything, because an
    image model that returns "21+ Plese drink responsibley" has produced a compliance failure that no
    automated check will catch — the checker reads the caption, not the pixels.

    It is drawn small, in the quiet strip the prompt reserves at the foot of the frame, which is
    where real alcohol advertising puts it anyway.
    """
    from PIL import Image, ImageDraw

    width, height = size
    with Image.open(BytesIO(scene_bytes)) as opened:
        canvas = opened.convert("RGB").resize(size, Image.Resampling.LANCZOS)

    legal = " ".join(str(request.disclaimer or "").split())
    location = _poster_store_location(request)
    if location:
        legal = f"{legal}  {location}" if legal else location
    if not legal:
        return _encode_png(canvas), width, height, {"legal_line": None}

    draw = ImageDraw.Draw(canvas, "RGBA")
    font_size = max(14, width // 62)
    font = _fit_bold_font(draw, legal, int(width * 0.9), starting_size=font_size, minimum_size=11)
    box = draw.textbbox((0, 0), legal, font=font)
    text_width = box[2] - box[0]
    text_height = box[3] - box[1]

    pad_x = max(10, width // 90)
    pad_y = max(6, height // 160)
    x = (width - text_width) // 2
    y = height - text_height - pad_y * 3

    # A soft dark scrim behind the line so it stays legible whatever the scene did with that strip.
    draw.rounded_rectangle(
        (x - pad_x, y - pad_y, x + text_width + pad_x, y + text_height + pad_y),
        radius=pad_y + 2,
        fill=(10, 12, 16, 150),
    )
    draw.text((x, y), legal, font=font, fill=(238, 236, 232, 255))

    return (
        _encode_png(canvas),
        width,
        height,
        {
            "legal_line": legal,
            "legal_line_bounds": [
                x - pad_x,
                y - pad_y,
                x + text_width + pad_x,
                y + text_height + pad_y,
            ],
            "font_sizes": {"legal": int(getattr(font, "size", font_size))},
        },
    )


def _encode_png(canvas: Any) -> bytes:
    buffer = BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


def _integrated_scene_prompt(
    request: RenderRequest, direction: CreativeDirection, beat: str
) -> str:
    """The whole advertisement in one pass, built around the real bottle.

    This replaces the previous two-stage approach — generate an empty set, then paste the cutout and
    draw the type with PIL — which is why the old output read as a collage. Nothing in that pipeline
    could produce a contact shadow, because the model that made the scene never knew where the bottle
    would land, and the compositor that knew could only paste flat pixels.

    Here the cutout goes to the image model as a reference through the edit endpoint, so the bottle is
    lit by the scene it stands in and the display typography is rendered as a physical object rather
    than stamped on afterwards. The only thing still drawn deterministically is the small legal line,
    which must never be at the mercy of a model's spelling.
    """
    props = ", ".join(_safe_prompt_label(value) for value in direction.props)
    copy = direction.poster_copy
    # Re-sanitised here rather than trusted from the direction. The caller does ground this field,
    # but a price rendered into the artwork is the one compliance failure nobody can edit out
    # afterwards, so the guarantee is made locally instead of depending on a caller three frames up.
    offer_banner = _price_tag_text(copy.tier_3_offer)
    brand_header = _safe_prompt_label(str(request.extra.get("brand") or request.product_name))
    secondary = _safe_prompt_label(request.product_name)
    spec_line = _safe_prompt_label(str(request.extra.get("spec_line") or ""))
    store_plaque = _safe_prompt_label(str(request.extra.get("store_plaque") or ""))

    return (
        "Create ONE finished, editorial-grade luxury beverage advertisement. The supplied image is "
        "the REAL product; keep its label, shape, colour, and proportions EXACTLY as given and build "
        "the entire photograph around it.\n\n"
        "PHYSICAL INTEGRATION — this is the whole brief. The bottle must look like it is genuinely "
        "standing in the scene, not pasted onto it:\n"
        f"- It rests ON {direction.surface}. Ground it there with a tight, dark contact shadow where "
        "the glass meets the surface, softening as it travels outward.\n"
        "- Cast a directional shadow from the bottle across the surface and onto nearby objects, "
        "matching the direction and hardness of the scene's light.\n"
        "- Let the environment's colour bounce back into the glass, and add ambient occlusion where "
        "the bottle meets the surface and where props meet each other.\n"
        "- Reflect the surroundings faintly in the glass. No floating, no halo, no cut-out edge.\n\n"
        f"SCENE. Concept: {direction.concept_title}. Beat: {beat}. Story: {direction.visual_story}. "
        f"Surface: {direction.surface}. Props resting in the set, each casting its own shadow: "
        f"{props}. Background, thrown well out of focus: {direction.environment}. "
        f"Lighting: {direction.lighting}. Mood: {direction.mood}. Camera: {direction.camera}. "
        f"Composition: {direction.composition}. Palette: {', '.join(direction.palette)}. "
        f"Occasion: {direction.holiday_connection}\n\n"
        "TYPOGRAPHY AS PHYSICAL OBJECTS. Every piece of text below is a tangible thing in the scene, "
        f"made of {direction.typography_material}, catching the scene's light and casting its own "
        "shadow. Never render flat 2D vector text or a graphic overlay. Spell every word EXACTLY as "
        "written:\n"
        f'- Brand header, elegant serif, upper area: "{brand_header}"\n'
        + (
            f'- Secondary line beneath it, smaller: "{secondary}"\n'
            if secondary != brand_header
            else ""
        )
        + (f'- Specification line, small caps: "{spec_line}"\n' if spec_line else "")
        + f"- HERO HEADLINE, the largest element, 3D-extruded and standing in the upper negative "
        f'space: "{copy.tier_2_creative_headline}"\n'
        f'- A brass banner near the foot of the frame reading: "{offer_banner}"\n'
        + (
            f"- The store's branding on a PHYSICAL asset in the set — a hand-stitched leather badge "
            f"resting on the surface, a brass plaque mounted to the pedestal, or an etched metal "
            f'plate: "{store_plaque}"\n'
            if store_plaque
            else ""
        )
        + "\nPRODUCT DETAILING. Give the bottle fine condensation droplets appropriate to the "
        "scene's temperature, a small paper neck tag attached with natural twine, and a little brass "
        "plaque integrated into its base. Both the tag and the base plaque must be BLANK, or carry "
        "only a simple embossed pattern. Do NOT write a vintage, a year, a region, a country, an "
        "age, an award, or a tasting note on them: those are product claims, and inventing one for "
        "a bottle whose catalogue entry does not state it is exactly what this brief forbids.\n\n"
        "LEAVE THE BOTTOM 12 PERCENT OF THE FRAME QUIET — an uncluttered, evenly-toned strip. A "
        "legal line is added there afterwards and must stay readable.\n\n"
        "ABSOLUTELY NOT: no second bottle, can, or package; no drinking glass in use; no person, "
        "hand, face, or body part; no price, currency symbol, or discount; no watermark or stock "
        "logo; no misspelled words; no invented vintage, year, medal, award, or origin claim "
        "anywhere in the frame; no flat 2D overlay of any kind.\n\n"
        "Reproduce the supplied bottle's own label exactly as it appears in the reference. Do not "
        "redraw, restyle, translate, or add wording to it."
    )


def _integrated_video_frame_prompt(
    request: RenderRequest, direction: CreativeDirection, beat: str
) -> str:
    """A clean cinematic keyframe built around the exact supplied product.

    Video typography is composited deterministically from the treatment. Asking the image model for
    the poster's headline here produced two competing text systems after assembly, so this prompt
    deliberately requests picture only.
    """
    props = ", ".join(_safe_prompt_label(value) for value in direction.props)
    return (
        "Create ONE clean, editorial-grade vertical cinematic keyframe for a premium beverage film. "
        "The supplied image is the REAL product: preserve its label, bottle shape, colour, and "
        "proportions exactly, and build the photograph around that exact product.\n\n"
        "PHYSICAL INTEGRATION. Rest the bottle on the stated surface with a tight contact shadow, a "
        "directional cast shadow matching the scene light, ambient occlusion at the base, restrained "
        "colour bounce in the glass, and believable reflections. No floating edge, halo, pasted-on "
        "look, duplicate bottle, or redrawn label.\n\n"
        f"STORY KEYFRAME. {beat} Concept: {direction.concept_title}. Story: "
        f"{direction.visual_story}. Surface: {direction.surface}. Props: {props}. Background: "
        f"{direction.environment}. Lighting: {direction.lighting}. Mood: {direction.mood}. Camera: "
        f"{direction.camera}. Composition: {direction.composition}. Palette: "
        f"{', '.join(direction.palette)}. Occasion: {direction.holiday_connection}. Render the "
        "decisive visual state at the culmination of the described event so adjacent beats read as "
        "different shots.\n\n"
        "PICTURE ONLY. Add no headline, caption, subtitle, call to action, store name, badge, plaque, "
        "price, number, graphic, logo, or watermark. The product's existing label is the only readable "
        "text permitted; do not alter or add to it. No person, hand, face, body part, drinking glass in "
        "use, drinking action, bar, party, crowd, vehicle, sport, medical imagery, or second package."
    )


def _background_scene_prompt(
    request: RenderRequest, direction: CreativeDirection, beat: str
) -> str:
    props = ", ".join(_safe_prompt_label(value) for value in direction.props)
    placement = direction.bottle_placement
    if placement == "center":
        placement = "right"
    return (
        "Create an EMPTY, production-ready social advertising set with the bold art direction of a "
        "premium editorial poster. This is the environment layer only; a real product cutout and crisp "
        "typography will be added later. "
        f"Concept: {direction.concept_title}. Slide beat: {beat}. Story: {direction.visual_story}. "
        f"Environment: {direction.environment}. Props: {props}. Lighting: {direction.lighting}. Mood: "
        f"{direction.mood}. Camera: {direction.camera}. Composition: {direction.composition}. Palette: "
        f"{', '.join(direction.palette)}. Occasion: {direction.holiday_connection}. Reserve a clean, "
        f"unoccupied product stage on the {placement} and intentional negative space near the "
        f"{direction.copy_position}. Use depth, atmosphere, framing, graphic shapes, or print-inspired "
        "texture like a sophisticated social poster. Absolutely no bottle, package, can, product, "
        "drinking glass, person, hand, face, readable text, logo, label, price tag, or watermark."
    )


def _compose_clean_video_frame(
    scene_bytes: bytes,
    exact_overlay_bytes: bytes,
    size: tuple[int, int],
) -> bytes:
    """Composite the exact cutout without the still poster's frame or copy hierarchy."""
    from PIL import Image, ImageFilter

    with Image.open(BytesIO(scene_bytes)) as opened:
        canvas = opened.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    with Image.open(BytesIO(exact_overlay_bytes)) as opened:
        overlay = opened.convert("RGBA")
    if overlay.size != size:
        overlay = overlay.resize(size, Image.Resampling.LANCZOS)

    alpha = overlay.getchannel("A")
    if alpha.getbbox() is None:
        raise ValueError("The positioned bottle overlay contains no visible pixels")

    # The fallback background model never saw the bottle, so add a restrained grounding shadow before
    # the exact pixels. This is still flatter than reference editing, but it remains a clean frame and
    # avoids the doubled poster typography the old fallback introduced.
    shadow_alpha = alpha.filter(ImageFilter.GaussianBlur(radius=max(8, size[0] // 70)))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha.point(lambda value: int(value * 0.42)))
    grounded = Image.new("RGBA", size, (0, 0, 0, 0))
    grounded.alpha_composite(shadow, (max(2, size[0] // 140), max(4, size[1] // 180)))
    grounded.alpha_composite(overlay)
    canvas.alpha_composite(grounded)
    return _png_bytes(canvas)


def _compose_directed_social_post(
    scene_bytes: bytes,
    exact_overlay_bytes: bytes,
    request: RenderRequest,
    direction: CreativeDirection,
    slide_index: int,
    slide_count: int,
    size: tuple[int, int],
) -> tuple[bytes, int, int, dict[str, Any]]:
    """Build a framed editorial poster, then place the exact product once at the end."""
    from PIL import Image, ImageDraw

    width, height = size
    with Image.open(BytesIO(scene_bytes)) as opened:
        canvas = opened.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    with Image.open(BytesIO(exact_overlay_bytes)) as opened:
        exact_overlay = opened.convert("RGBA")
    bottle_bounds = exact_overlay.getchannel("A").getbbox()
    if bottle_bounds is None:
        raise ValueError("The positioned bottle overlay contains no visible pixels")

    preferred_position = direction.copy_position
    if slide_count > 1 and slide_index == 2:
        preferred_position = "right" if preferred_position == "left" else "left"
    layout = _resolve_copy_layout(size, preferred_position, bottle_bounds)
    canvas = _apply_copy_contrast_gradient(canvas, layout)
    draw = ImageDraw.Draw(canvas)
    margin = int(width * 0.065)
    accent = _hex_rgba(_best_accent(direction.palette))
    white = (250, 248, 242, 255)
    muted = (222, 224, 226, 255)
    dark = (14, 17, 22, 255)
    shadow = (8, 10, 14, 230)
    frame_bounds = _draw_editorial_frame(draw, size, accent)

    x, y, copy_width = layout.x, layout.y, layout.width
    align = layout.align
    text_anchor = "ma" if align == "center" else None

    store_name = _short_poster_copy(
        request.store_name or "Westford Wines and Spirits",
        max_words=4,
        max_chars=32,
        fallback="Westford Wines and Spirits",
    ).upper()
    store_location = direction.poster_copy.tier_5_store_location.upper()
    kicker = _short_poster_copy(
        direction.poster_kicker,
        max_words=4,
        max_chars=32,
        fallback="BOTTLE SPOTLIGHT",
    ).upper()
    headline = _slide_headline(request, direction, slide_index, slide_count)
    product_name = _short_poster_copy(
        request.product_name,
        max_words=5,
        max_chars=42,
        fallback="Featured Bottle",
    )
    cta = _short_poster_copy(
        direction.poster_cta,
        max_words=5,
        max_chars=40,
        fallback="Find It In Store",
    )
    details_text = " • ".join(direction.poster_copy.tier_4_product_details)

    store_font = _fit_bold_font(
        draw,
        store_name,
        copy_width,
        starting_size=max(28, width // 36),
        minimum_size=24,
    )
    kicker_font = _fit_bold_font(
        draw,
        kicker,
        copy_width,
        starting_size=max(28, width // 34),
        minimum_size=24,
    )
    product_font = _fit_multiline_plain_font(
        draw,
        product_name,
        copy_width,
        starting_size=max(34, width // 26),
        minimum_size=24,
        max_lines=2,
    )
    product_lines = _poster_lines(draw, product_name, product_font, copy_width, max_lines=2)
    detail_font = _fit_multiline_plain_font(
        draw,
        details_text,
        copy_width,
        starting_size=max(26, width // 34),
        minimum_size=22,
        max_lines=3,
    )
    detail_lines = (
        _poster_lines(draw, details_text, detail_font, copy_width, max_lines=3)
        if details_text
        else []
    )
    cta_font = _fit_multiline_plain_font(
        draw,
        cta,
        copy_width,
        starting_size=max(34, width // 28),
        minimum_size=26,
        max_lines=2,
    )
    cta_lines = _poster_lines(draw, cta, cta_font, copy_width, max_lines=2)
    small_font = _load_font(max(20, width // 54), bold=False)

    # Reserve the lower copy column for the mandatory price tag and the compliance line. This keeps
    # the tag present even when a model returns unusually long hook copy.
    disclaimer_x, disclaimer_width = _disclaimer_column(size, bottle_bounds)
    disclaimer_lines = _wrap_all_text(draw, request.disclaimer, small_font, disclaimer_width)
    disclaimer_line_height = _font_line_height(draw, small_font)
    location_font = _fit_bold_font(
        draw,
        store_location,
        disclaimer_width,
        starting_size=max(22, width // 46),
        minimum_size=20,
    )
    location_lines = _poster_lines(
        draw,
        store_location,
        location_font,
        disclaimer_width,
        max_lines=2,
    )
    location_line_height = _font_line_height(draw, location_font)
    disclaimer_y = height - margin - disclaimer_line_height * len(disclaimer_lines)
    footer_gap = int(height * 0.006)
    location_y = disclaimer_y - footer_gap - location_line_height * len(location_lines)
    disclaimer_bounds = (
        disclaimer_x,
        location_y,
        disclaimer_x + disclaimer_width,
        height - margin,
    )
    store_location_bounds = (
        disclaimer_x,
        location_y,
        disclaimer_x + disclaimer_width,
        disclaimer_y - footer_gap,
    )

    price = _price_tag_text(request.price)
    tag_padding_x = max(16, width // 45)
    tag_padding_y = max(10, height // 150)
    tag_notch = max(14, width // 42)
    price_font = _fit_bold_font(
        draw,
        price,
        max(80, copy_width - tag_padding_x * 2 - tag_notch),
        starting_size=max(48, width // 20),
        minimum_size=26,
    )
    price_box = draw.textbbox((0, 0), price, font=price_font)
    # Never "SHOP PRICE" — the badge advertises where to find the bottle, not what it costs.
    label = "COMMENT YOUR GUESS" if price == "GUESS THE PRICE" else "FIND IT AT"
    label_box = draw.textbbox((0, 0), label, font=small_font)
    tag_width = int(
        min(
            copy_width,
            max(price_box[2] - price_box[0], label_box[2] - label_box[0])
            + tag_padding_x * 2
            + tag_notch,
        )
    )
    tag_height = int(
        (label_box[3] - label_box[1]) + (price_box[3] - price_box[1]) + tag_padding_y * 3
    )
    tag_x = int(x if align == "left" else (width - tag_width) // 2)
    tag_bottom_limit = min(layout.bottom, location_y - int(height * 0.018))
    tag_y = int(max(layout.y, tag_bottom_limit - tag_height))
    price_tag_bounds = (tag_x, tag_y, tag_x + tag_width, tag_y + tag_height)
    content_bottom = tag_y - int(height * 0.018)

    draw.text(
        (x, y),
        store_name,
        font=store_font,
        fill=white,
        stroke_width=max(2, width // 430),
        stroke_fill=shadow,
        anchor=text_anchor,
    )
    y += _font_line_height(draw, store_font) + int(height * 0.012)
    rule_width = min(copy_width, int(width * 0.16))
    rule_x = x - rule_width // 2 if align == "center" else x
    draw.line((rule_x, y, rule_x + rule_width, y), fill=accent, width=max(3, width // 260))
    y += int(height * 0.014)
    draw.text(
        (x, y),
        kicker,
        font=kicker_font,
        fill=accent,
        stroke_width=max(2, width // 430),
        stroke_fill=shadow,
        anchor=text_anchor,
    )
    y += _font_line_height(draw, kicker_font) + int(height * 0.022)

    supporting_reserve = int(height * 0.018)
    if slide_count == 1 or slide_index != 1:
        supporting_reserve += _font_line_height(draw, product_font) * len(product_lines)
        supporting_reserve += _font_line_height(draw, detail_font) * len(detail_lines)
        if detail_lines:
            supporting_reserve += int(height * 0.008)
    if slide_count == 1:
        supporting_reserve += _font_line_height(draw, cta_font) * len(cta_lines)
    headline_height = max(int(height * 0.09), content_bottom - y - supporting_reserve)
    headline_font = _fit_display_font(
        draw,
        headline,
        copy_width,
        archetype=direction.archetype,
        starting_size=max(88, width // 10),
        max_lines=3,
        max_height=headline_height,
    )
    lines = _poster_lines(draw, headline, headline_font, copy_width, max_lines=3)
    line_height = _font_line_height(draw, headline_font, spacing=1.06)
    for line in lines:
        text_x = x if align == "left" else width // 2
        draw.text(
            (text_x, y),
            line,
            font=headline_font,
            fill=white,
            stroke_width=max(4, width // 250),
            stroke_fill=shadow,
            anchor=text_anchor,
        )
        y += line_height
    y += int(height * 0.018)

    if slide_count == 1 or slide_index != 1:
        product_height = _font_line_height(draw, product_font) * len(product_lines)
        if y + product_height <= content_bottom:
            for line in product_lines:
                text_x = x if align == "left" else width // 2
                draw.text(
                    (text_x, y),
                    line,
                    font=product_font,
                    fill=muted,
                    stroke_width=max(2, width // 430),
                    stroke_fill=shadow,
                    anchor=text_anchor,
                )
                y += _font_line_height(draw, product_font)
            if detail_lines:
                y += int(height * 0.008)

        detail_height = _font_line_height(draw, detail_font) * len(detail_lines)
        if detail_lines and y + detail_height <= content_bottom:
            for line in detail_lines:
                text_x = x if align == "left" else width // 2
                draw.text(
                    (text_x, y),
                    line,
                    font=detail_font,
                    fill=accent,
                    stroke_width=max(2, width // 430),
                    stroke_fill=shadow,
                    anchor=text_anchor,
                )
                y += _font_line_height(draw, detail_font)

    if slide_count == 1:
        cta_height = _font_line_height(draw, cta_font) * len(cta_lines)
        if y + cta_height <= content_bottom:
            for line in cta_lines:
                text_x = x if align == "left" else width // 2
                draw.text(
                    (text_x, y),
                    line,
                    font=cta_font,
                    fill=white,
                    stroke_width=max(2, width // 430),
                    stroke_fill=shadow,
                    anchor=text_anchor,
                )
                y += _font_line_height(draw, cta_font)

    _draw_price_tag(
        draw,
        price_tag_bounds,
        label=label,
        value=price,
        label_font=small_font,
        value_font=price_font,
        accent=accent,
        dark=dark,
        notch=tag_notch,
        padding_x=tag_padding_x,
        padding_y=tag_padding_y,
    )
    for line in location_lines:
        draw.text(
            (disclaimer_x, location_y),
            line,
            font=location_font,
            fill=white,
            stroke_width=2,
            stroke_fill=shadow,
        )
        location_y += location_line_height
    for line in disclaimer_lines:
        draw.text(
            (disclaimer_x, disclaimer_y),
            line,
            font=small_font,
            fill=white,
            stroke_width=2,
            stroke_fill=shadow,
        )
        disclaimer_y += disclaimer_line_height
    if slide_count > 1:
        marker = f"{slide_index + 1}/{slide_count}"
        marker_width = draw.textbbox((0, 0), marker, font=small_font)[2]
        draw.text(
            (width - margin - marker_width, margin),
            marker,
            font=small_font,
            fill=white,
            stroke_width=1,
            stroke_fill=shadow,
        )

    # The product is composited exactly once. It sits over the frame, like the supplied campaign
    # references, and no background or deterministic text can alter the real label pixels.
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
            "store_name": store_name,
            "store_location_bounds": list(store_location_bounds),
            "store_location_lines": location_lines,
            "frame_bounds": list(frame_bounds),
            "price_tag_bounds": list(price_tag_bounds),
            "price_tag_label": label,
            "price_tag_text": price,
            "poster_headline": headline,
            "poster_copy_tiers": direction.poster_copy.model_dump(),
            "contrast_treatment": "directional_gradient_with_keyline",
            "font_pairing": (
                "Georgia Bold + Segoe UI"
                if archetype_uses_serif(direction.archetype)
                else "Bahnschrift + Segoe UI"
            ),
            "font_sizes": {
                "store": int(getattr(store_font, "size", 0)),
                "kicker": int(getattr(kicker_font, "size", 0)),
                "headline": int(getattr(headline_font, "size", 0)),
                "product": int(getattr(product_font, "size", 0)),
                "details": int(getattr(detail_font, "size", 0)),
                "cta": int(getattr(cta_font, "size", 0)),
                "price": int(getattr(price_font, "size", 0)),
                "disclaimer": int(getattr(small_font, "size", 0)),
                "location": int(getattr(location_font, "size", 0)),
            },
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
        "right": _CopyLayout("right", right_x, margin, right_width, height - margin, "left"),
        "top": _CopyLayout("top", width // 2, margin, width - margin * 2, top_bottom, "center"),
        "bottom": _CopyLayout(
            "bottom", width // 2, bottom_y, width - margin * 2, height - margin, "center"
        ),
    }

    def usable(layout: _CopyLayout) -> bool:
        area_height = layout.bottom - layout.y
        min_width = int(width * (0.3 if layout.position in {"left", "right"} else 0.6))
        min_height = int(height * (0.34 if layout.position in {"left", "right"} else 0.22))
        return layout.width >= min_width and area_height >= min_height

    # The exact compositor always resolves a centred product to one side. Prefer the full-height
    # opposite column so mandatory price, facts, CTA, store location, and compliance are never dropped
    # merely because the director suggested a shallow top or bottom copy zone.
    bottle_center = (bottle_bounds[0] + bottle_bounds[2]) / 2
    opposite_side = candidates["left" if bottle_center >= width / 2 else "right"]
    if usable(opposite_side):
        return opposite_side

    preferred_layout = candidates.get(preferred)
    if preferred_layout is not None and usable(preferred_layout):
        return preferred_layout
    usable_candidates = [layout for layout in candidates.values() if usable(layout)]
    if usable_candidates:
        return max(usable_candidates, key=lambda layout: layout.width * (layout.bottom - layout.y))
    return max(candidates.values(), key=lambda layout: layout.width * (layout.bottom - layout.y))


def _apply_copy_contrast_gradient(canvas: Any, layout: _CopyLayout) -> Any:
    """Shade the copy edge with a smooth fade, never a visible rectangular panel."""
    from PIL import Image

    width, height = canvas.size
    peak_alpha = 168

    def eased_alpha(distance: int, copy_extent: int, fade_extent: int) -> int:
        if distance <= copy_extent:
            progress = distance / max(1, copy_extent)
            return round(peak_alpha - 48 * progress)
        if distance >= fade_extent:
            return 0
        progress = (distance - copy_extent) / max(1, fade_extent - copy_extent)
        fade = 1.0 - progress
        return round((peak_alpha - 48) * fade * fade * (3.0 - 2.0 * fade))

    if layout.position in {"left", "right"}:
        copy_extent = layout.x + layout.width if layout.position == "left" else width - layout.x
        fade_extent = min(width, copy_extent + int(width * 0.18))
        values = [eased_alpha(index, copy_extent, fade_extent) for index in range(width)]
        if layout.position == "right":
            values.reverse()
        strip = Image.new("L", (width, 1))
        strip.putdata(values)
        alpha = strip.resize((width, height), Image.Resampling.BILINEAR)
    else:
        copy_extent = layout.bottom if layout.position == "top" else height - layout.y
        fade_extent = min(height, copy_extent + int(height * 0.14))
        values = [eased_alpha(index, copy_extent, fade_extent) for index in range(height)]
        if layout.position == "bottom":
            values.reverse()
        strip = Image.new("L", (1, height))
        strip.putdata(values)
        alpha = strip.resize((width, height), Image.Resampling.BILINEAR)

    contrast = Image.new("RGBA", (width, height), (5, 8, 13, 0))
    contrast.putalpha(alpha)
    return Image.alpha_composite(canvas, contrast)


def _draw_editorial_frame(
    draw: Any, size: tuple[int, int], accent: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """Crisp, unfilled campaign frame inspired by print and premium-spirit advertising."""
    width, height = size
    inset = int(width * 0.038)
    bounds = (inset, inset, width - inset, height - inset)
    line_width = max(3, width // 240)
    draw.rectangle(
        bounds,
        outline=(250, 248, 242, 245),
        width=line_width,
    )
    accent_length = int(width * 0.18)
    draw.line(
        (inset, inset, inset + accent_length, inset),
        fill=accent,
        width=line_width + 2,
    )
    draw.line(
        (width - inset - accent_length, height - inset, width - inset, height - inset),
        fill=accent,
        width=line_width + 2,
    )
    return bounds


#: The availability badge shown when no other wording is supplied, and when a caller passes something
#: that turns out to be a price.
DEFAULT_AVAILABILITY_TAG = "AVAILABLE IN STORE"


def _price_tag_text(value: str | None) -> str:
    """Resolve the corner badge, refusing to render a shelf price.

    The poster keeps its tag treatment — it is what makes the layout read as retail — but the tag now
    carries availability, not a number. Meta prohibits arranging an alcohol transaction in-channel,
    and a price burned into the image is the part of that a human reviewer cannot edit away later.

    Anything price-shaped is replaced rather than rejected: the caller is a rendering path, and
    failing the whole creative over a badge would trade a compliance problem for an outage.
    """
    normalized = " ".join(str(value or DEFAULT_AVAILABILITY_TAG).split()).strip()
    if not normalized:
        return DEFAULT_AVAILABILITY_TAG

    if normalized.startswith("$") or _looks_numeric(normalized):
        return DEFAULT_AVAILABILITY_TAG
    return normalized.upper()


def _looks_numeric(value: str) -> bool:
    try:
        float(value.replace(",", ""))
    except ValueError:
        return False
    return True


def _draw_price_tag(
    draw: Any,
    bounds: tuple[int, int, int, int],
    *,
    label: str,
    value: str,
    label_font: Any,
    value_font: Any,
    accent: tuple[int, int, int, int],
    dark: tuple[int, int, int, int],
    notch: int,
    padding_x: int,
    padding_y: int,
) -> None:
    """Draw a visible merchandise tag rather than another translucent text panel."""
    left, top, right, bottom = bounds
    points = [
        (left, top),
        (right - notch, top),
        (right, (top + bottom) // 2),
        (right - notch, bottom),
        (left, bottom),
    ]
    draw.polygon(points, fill=accent)
    draw.line([*points, points[0]], fill=(250, 248, 242, 255), width=2, joint="curve")
    hole_radius = max(3, notch // 6)
    hole_x = right - max(hole_radius * 2, notch // 2)
    hole_y = (top + bottom) // 2
    draw.ellipse(
        (
            hole_x - hole_radius,
            hole_y - hole_radius,
            hole_x + hole_radius,
            hole_y + hole_radius,
        ),
        fill=(250, 248, 242, 235),
    )
    label_box = draw.textbbox((0, 0), label, font=label_font)
    label_y = top + padding_y - label_box[1]
    draw.text((left + padding_x, label_y), label, font=label_font, fill=dark)
    value_box = draw.textbbox((0, 0), value, font=value_font)
    value_y = label_y + (label_box[3] - label_box[1]) + padding_y - value_box[1]
    draw.text((left + padding_x, value_y), value, font=value_font, fill=dark)


def _slide_headline(
    request: RenderRequest,
    direction: CreativeDirection,
    slide_index: int,
    slide_count: int,
) -> str:
    if slide_count == 1 or slide_index == 0:
        return _short_poster_copy(
            direction.poster_headline,
            max_words=7,
            max_chars=52,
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
        max_words=5,
        max_chars=40,
        fallback="Find It In Store",
    )


def _short_poster_copy(value: str, *, max_words: int, max_chars: int, fallback: str) -> str:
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


def _poster_lines(draw: Any, text: str, font: Any, max_width: int, *, max_lines: int) -> list[str]:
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
    max_lines: int = 2,
    max_height: int | None = None,
) -> Any:
    minimum_size = 40
    for size in range(starting_size, minimum_size - 1, -3):
        font = _load_display_font(size, archetype)
        lines = _wrap_all_text(draw, text, font, max_width)
        fits_width = len(lines) <= max_lines and all(
            draw.textbbox((0, 0), line, font=font)[2] <= max_width for line in lines
        )
        total_height = _font_line_height(draw, font, spacing=1.06) * len(lines)
        fits_height = max_height is None or total_height <= max_height
        if fits_width and fits_height:
            return font
    return _load_display_font(minimum_size, archetype)


def _fit_multiline_plain_font(
    draw: Any,
    text: str,
    max_width: int,
    *,
    starting_size: int,
    minimum_size: int,
    max_lines: int,
) -> Any:
    for size in range(starting_size, minimum_size - 1, -2):
        font = _load_font(size, bold=False)
        lines = _wrap_all_text(draw, text, font, max_width)
        if len(lines) <= max_lines and all(
            draw.textbbox((0, 0), line, font=font)[2] <= max_width for line in lines
        ):
            return font
    return _load_font(minimum_size, bold=False)


def _fit_bold_font(
    draw: Any,
    text: str,
    max_width: int,
    *,
    starting_size: int,
    minimum_size: int = 17,
) -> Any:
    for size in range(starting_size, minimum_size - 1, -2):
        font = _load_font(size, bold=True)
        if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
            return font
    return _load_font(minimum_size, bold=True)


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


#: Where installed fonts live on the platforms this runs on. The container installs
#: `fonts-liberation2` and `fonts-dejavu-core`; a developer machine supplies the Windows faces the
#: poster design was drawn against.
_FONT_ROOTS = (
    Path("C:/Windows/Fonts"),
    Path("/usr/share/fonts/truetype/liberation2"),
    Path("/usr/share/fonts/truetype/dejavu"),
)


def _first_font(filenames: tuple[str, ...], size: int) -> Any:
    """Resolve the first available face, preferring by *typeface* rather than by directory.

    Iterating filenames on the outside is what makes the preference order mean anything: a design
    tuned for Arial metrics should reach for Liberation (metric-compatible) before DejaVu (wider,
    which forces `_fit_*_font` to shrink type that fit fine on Windows), regardless of which root
    happens to be listed first.
    """
    from PIL import ImageFont

    for filename in filenames:
        for root in _FONT_ROOTS:
            candidate = root / filename
            if candidate.is_file():
                return ImageFont.truetype(str(candidate), size=size)
    # Only reachable on an image with no fonts installed at all. Every archetype collapses to one
    # face here, so the Dockerfile installing fonts is load-bearing, not cosmetic.
    return ImageFont.load_default(size=size)


def _load_font(size: int, *, bold: bool) -> Any:
    filenames = (
        (
            "seguisb.ttf",
            "Segoe UI Semibold.ttf",
            "arialbd.ttf",
            "Arial Bold.ttf",
            "LiberationSans-Bold.ttf",
            "DejaVuSans-Bold.ttf",
        )
        if bold
        else (
            "SegUIVar.ttf",
            "segoeui.ttf",
            "Segoe UI.ttf",
            "arial.ttf",
            "Arial.ttf",
            "LiberationSans-Regular.ttf",
            "DejaVuSans.ttf",
        )
    )
    return _first_font(filenames, size)


def _load_display_font(size: int, archetype: str) -> Any:
    serif = archetype_uses_serif(archetype)
    filenames = (
        (
            "georgiab.ttf",
            "Georgia Bold.ttf",
            # DejaVu Serif before Liberation Serif here: Liberation Serif is Times-metric and reads
            # too narrow where the design expects Georgia.
            "DejaVuSerif-Bold.ttf",
            "LiberationSerif-Bold.ttf",
        )
        if serif
        else (
            "bahnschrift.ttf",
            "Bahnschrift.ttf",
            "seguisb.ttf",
            "arialbd.ttf",
            "Arial Bold.ttf",
            "LiberationSans-Bold.ttf",
            "DejaVuSans-Bold.ttf",
        )
    )
    return _first_font(filenames, size)


def _font_line_height(draw: Any, font: Any, *, spacing: float = 1.2) -> int:
    box = draw.textbbox((0, 0), "Ag", font=font)
    return round((int(box[3]) - int(box[1])) * spacing)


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

    Every keyed provider drives the directed social renderer. The one exception is a Vertex project
    configured with an Imagen image model, which cannot edit a masked reference and therefore falls
    to prompt-only stills. Anything unconfigured keeps the explicit null fallback for local dev.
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
        image_location = settings.vertex_ai_image_location or settings.vertex_ai_location
        if _is_imagen_model(settings.vertex_ai_image_model):
            # Imagen answers on `:predict` and cannot edit a masked reference, so the directed
            # renderer cannot drive it. Routing on the model keeps an Imagen-only project working
            # with prompt-only stills instead of failing every request against `:generateContent`.
            return VertexImageRenderer(
                project=settings.gcp_project,
                location=image_location,
                model=settings.vertex_ai_image_model,
            )
        return OpenAISocialRenderer(
            GoogleMediaClient(
                project=settings.gcp_project,
                location=image_location,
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
    if not settings.creative_renderer_url or not settings.creative_renderer_api_key:
        return NullCreativeRenderer()

    logger.warning(
        "creative_renderer_configured_but_unimplemented",
        extra={"url": settings.creative_renderer_url},
    )
    return NullCreativeRenderer()
