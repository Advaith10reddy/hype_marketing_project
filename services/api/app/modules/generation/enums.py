"""Post shape vocabulary, shared between the theme map (Phase 1) and `post_drafts` (Phase 2).

`EngagementType` exists because of a hard platform constraint: native interactive stickers (Story polls,
quiz sliders) **cannot** be posted through the Instagram or TikTok APIs. So an "interactive" post is
either caption-based engagement on a normal post, or it is generated and queued for the client to post
by hand (`00-PROJECT-OVERVIEW.md` § Interactive posts).
"""

from __future__ import annotations

from enum import StrEnum


class PostType(StrEnum):
    SINGLE_IMAGE = "single_image"
    CAROUSEL = "carousel"
    REEL = "reel"
    VIDEO = "video"
    STORY = "story"


class EngagementType(StrEnum):
    NONE = "none"
    CAPTION_POLL = "caption_poll"
    GUESS_PRICE = "guess_price"
    CHOOSE_THIS = "choose_this"
    QUIZ = "quiz"
