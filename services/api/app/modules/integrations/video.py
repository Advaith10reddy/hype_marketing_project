"""Short-form social video, behind the same audited boundary and the same approval gate as stills.

Reels and vertical video were the one post type the engine could plan but never produce: the shape
selector would choose `reel` for a Sunday, and the render path skipped it, so the draft arrived with
no media and stalled at the compliance gate's asset check. This module closes that gap.

Three things are deliberate:

* **The video is generated from the art direction, not from the caption.** The director has already
  chosen a concept, a palette, a light source, and a surface for this bottle and this occasion; a
  clip that ignores all of that would look like a different campaign to the still it ships beside.
* **The prompt carries the compliance rules itself.** A generated video cannot be edited afterwards.
  There is no equivalent of rewriting a caption, so anything prohibited has to be excluded before the
  model runs — no people drinking, no consumption at all, no price, no purchase prompt.
* **The result is `unverified`, like every other generated asset.** Producing a video does not
  approve one. A human clears it or it never publishes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AIProvider, Settings
from app.modules.integrations.openai_media import GeneratedMedia, get_openai_media_client

logger = logging.getLogger(__name__)

#: Vertical. Reels, Stories, and TikTok are all 9:16, and a landscape clip letterboxed into a Reel
#: wastes two thirds of the frame — which is the whole of the format's advantage.
PORTRAIT_SIZE = "720x1280"

#: What the video must never show. Rendered into the prompt verbatim rather than summarised, because
#: an unenforceable rule stated vaguely is how a bottle ends up being poured into someone's mouth.
VIDEO_PROHIBITIONS = (
    "no people, no faces, no hands, no body parts",
    "nobody drinking, sipping, toasting, or raising a glass",
    "no liquid entering a mouth or a person",
    "no bar, club, party, or crowd scene",
    "no text, captions, subtitles, logos, watermarks, or price tags rendered in the video",
    "no depiction of anyone who could appear under 25",
    "no driving, boating, swimming, machinery, or sport",
    "no medical, health, or wellness imagery",
)


@dataclass(slots=True)
class VideoRequest:
    """Everything the clip needs. Mirrors `RenderRequest` so the two paths stay comparable."""

    product_name: str
    category: str
    #: The still's art direction, so the clip and the poster read as one campaign.
    concept_title: str | None = None
    visual_story: str | None = None
    mood: str | None = None
    lighting: str | None = None
    environment: str | None = None
    palette: list[str] = field(default_factory=list)
    theme_label: str | None = None
    holiday_names: list[str] = field(default_factory=list)
    store_name: str | None = None
    seconds: int = 8
    size: str = PORTRAIT_SIZE
    #: Present only for one treatment beat. The directed keyframe becomes frame zero of I2V.
    first_frame_data: bytes | None = None
    first_frame_content_type: str | None = None
    motion_event: str | None = None
    camera: str | None = None
    prompt_override: str | None = None
    negative_prompt: str = (
        "warped bottle, changed label, changed logo, changed packaging text, duplicate product, "
        "morphing, scene cut, generated text, caption, watermark, price, person, face, hand"
    )
    person_generation: str = "dont_allow"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RenderedVideo:
    data: bytes
    content_type: str
    model: str
    prompt: str
    seconds: int
    size: str
    external_id: str | None = None


class SocialVideoRenderer(Protocol):
    name: str

    async def render(self, request: VideoRequest) -> RenderedVideo: ...


@runtime_checkable
class ImageToVideoRenderer(SocialVideoRenderer, Protocol):
    """A renderer that can animate a directed keyframe instead of replacing it."""

    async def render_from_image(self, request: VideoRequest) -> RenderedVideo: ...


def build_video_prompt(request: VideoRequest) -> str:
    """Turn the art direction into a single shot description the video model can execute.

    One shot, not a storyboard. An eight-second clip cut into three beats gives each beat under three
    seconds, which is not enough for any of them to land — and multi-shot prompts are where video
    models produce the continuity errors that make a clip unmistakably generated.
    """
    occasion = ", ".join(request.holiday_names[:2]) or request.theme_label or ""
    palette = ", ".join(request.palette[:3])

    lines: list[str] = [
        "A single continuous product-film shot for a neighbourhood wine and spirits shop.",
        f"Hero product: a bottle of {request.product_name} ({request.category}), "
        "held perfectly still and in sharp focus in the centre third of a vertical 9:16 frame.",
    ]

    if request.concept_title or request.visual_story:
        lines.append(
            f"Concept: {request.concept_title or ''}. {request.visual_story or ''}".strip()
        )
    if request.environment:
        lines.append(f"Setting: {request.environment}")
    if request.lighting:
        lines.append(f"Lighting: {request.lighting}")
    if request.mood:
        lines.append(f"Mood: {request.mood}")
    if palette:
        lines.append(f"Colour palette, held throughout: {palette}.")
    if occasion:
        lines.append(
            f"Occasion: {occasion}, expressed through materials, colour, and light rather than props "
            "or seasonal clip art."
        )

    lines.append(
        "Camera: one slow move only — a gentle push in, or a slow orbit of no more than 20 degrees. "
        "No cuts, no speed ramps, no whip pans, no transitions."
    )
    lines.append(
        "Finish: shot on a full-frame cinema camera with a prime lens, shallow but believable depth "
        "of field, real surface texture, natural motion. It should look photographed, not rendered."
    )
    lines.append("Absolutely do NOT include: " + "; ".join(VIDEO_PROHIBITIONS) + ".")

    return " ".join(line.strip() for line in lines if line.strip())


class OpenAISocialVideoRenderer:
    """Drives the OpenAI Videos API (`sora-2` and friends)."""

    def __init__(self, client: Any, *, name: str = "openai-video") -> None:
        self.name = name
        self._client = client

    async def render(self, request: VideoRequest) -> RenderedVideo:
        prompt = build_video_prompt(request)
        media: GeneratedMedia = await self._client.generate_video(prompt)
        return RenderedVideo(
            data=media.data,
            content_type=media.content_type,
            model=media.model,
            prompt=prompt,
            seconds=request.seconds,
            size=request.size,
            external_id=media.external_id,
        )


class NullSocialVideoRenderer:
    """Explicit "not configured". Returning this rather than `None` keeps the caller branch-free."""

    name = "null-video"

    async def render(self, request: VideoRequest) -> RenderedVideo:
        raise NotImplementedError("No video renderer is configured")


def get_video_renderer(
    settings: Settings,
    *,
    session: AsyncSession | None = None,
    organization_id: uuid.UUID | None = None,
) -> SocialVideoRenderer:
    """Pick the video renderer from config, or the null one when video is not set up.

    Video is opt-in on purpose. It is the most expensive and slowest call the product makes, so an
    org that has not named a model gets no video rather than a surprise bill.
    """
    if settings.video_i2v_enabled:
        if settings.vertex_ai_api_key and settings.vertex_ai_video_model:
            from app.modules.integrations.google_video import GoogleVeoApiKeyRenderer

            return GoogleVeoApiKeyRenderer(
                api_key=settings.vertex_ai_api_key.get_secret_value(),
                api_base=settings.vertex_ai_video_api_base,
                model=settings.vertex_ai_video_model,
                resolution=settings.vertex_ai_video_resolution,
                poll_interval_seconds=settings.vertex_ai_video_poll_interval_seconds,
                poll_timeout_seconds=settings.vertex_ai_video_poll_timeout_seconds,
                fidelity_threshold=settings.video_label_fidelity_threshold,
                max_attempts=settings.video_i2v_max_attempts,
            )
        output_bucket = settings.vertex_output_bucket or settings.media_bucket
        if settings.gcp_project and settings.vertex_ai_video_model and output_bucket:
            from app.modules.integrations.vertex_video import VertexVeoVideoRenderer

            return VertexVeoVideoRenderer(
                project=settings.gcp_project,
                location=settings.vertex_ai_location,
                model=settings.vertex_ai_video_model,
                output_bucket=output_bucket,
                resolution=settings.vertex_ai_video_resolution,
                poll_interval_seconds=settings.vertex_ai_video_poll_interval_seconds,
                poll_timeout_seconds=settings.vertex_ai_video_poll_timeout_seconds,
                fidelity_threshold=settings.video_label_fidelity_threshold,
                max_attempts=settings.video_i2v_max_attempts,
                service_account_json=(
                    settings.vertex_service_account_json.get_secret_value()
                    if settings.vertex_service_account_json
                    else None
                ),
            )
        logger.warning(
            "vertex_video_enabled_but_incomplete",
            extra={
                "has_project": bool(settings.gcp_project),
                "has_api_key": bool(settings.vertex_ai_api_key),
                "has_model": bool(settings.vertex_ai_video_model),
                "has_output_bucket": bool(output_bucket),
            },
        )

    if settings.ai_provider not in {AIProvider.OPENAI, AIProvider.CUSTOM, AIProvider.AUTO}:
        return NullSocialVideoRenderer()
    if not settings.openai_video_model:
        return NullSocialVideoRenderer()

    client = get_openai_media_client(settings, session=session, organization_id=organization_id)
    if client is None:
        return NullSocialVideoRenderer()
    return OpenAISocialVideoRenderer(client)
