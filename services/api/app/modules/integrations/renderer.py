"""Templated creative rendering.

`04-EXTERNAL-INTEGRATIONS.md` prefers branded templates over raw AI image generation for retail
product posts: consistent, on-brand, and repeatable.

The hard rule (`PHASE-2` gotchas): **a templated creative may only be built from cleared inputs.**
Compositing an unverified product photo into a branded frame does not launder its rights — the output
would be just as unpublishable, only harder to notice.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class RenderRequest:
    template_id: str
    #: Only ever populated from an asset whose rights_status is `cleared`.
    product_image_url: str | None
    product_name: str
    price: str | None
    theme_label: str | None
    disclaimer: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RenderedCreative:
    image_bytes: bytes
    content_type: str
    width: int | None = None
    height: int | None = None


class CreativeRenderer(ABC):
    """Interface for the templating service."""

    name: str

    @abstractmethod
    async def render(self, request: RenderRequest) -> RenderedCreative:
        """Produce a branded image from cleared inputs."""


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


def get_creative_renderer(settings: Settings) -> CreativeRenderer:
    """Pick the renderer from config.

    Only the null renderer exists today: the client has not chosen a templating provider, and
    guessing at one API shape would be worse than an explicit gap. The interface is what Phase 2
    needed to fix; swapping in Bannerbear or a self-hosted HTML-to-image service is one class.
    """
    if not settings.creative_renderer_url or not settings.creative_renderer_api_key:
        return NullCreativeRenderer()

    logger.warning(
        "creative_renderer_configured_but_unimplemented",
        extra={"url": settings.creative_renderer_url},
    )
    return NullCreativeRenderer()
