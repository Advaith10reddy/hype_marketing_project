"""Sending an approved reply back to the platform.

A separate interface from `analytics.sources` on purpose: that one reads, this one writes. Conflating
them would mean a test that fakes reading also fakes publishing, which is exactly the mistake you do not
want to make in the module that puts text on a public post.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from app.modules.integrations.meta import MetaClient
from app.modules.integrations.models import Platform

logger = logging.getLogger(__name__)


class ReplySender(ABC):
    """Interface for posting a reply to a comment."""

    platform: Platform

    @abstractmethod
    async def send_reply(self, external_comment_id: str, text: str) -> str:
        """Post the reply and return the platform's id for it."""


class MetaReplySender(ReplySender):
    platform = Platform.INSTAGRAM

    def __init__(self, client: MetaClient) -> None:
        self._client = client

    async def send_reply(self, external_comment_id: str, text: str) -> str:
        return await self._client.reply_to_comment(external_comment_id, text)


class NullReplySender(ReplySender):
    """For platforms where we cannot reply through the API.

    TikTok's Content Posting API has no comment-reply endpoint, so a TikTok reply has to be typed in the
    app by a person. Raising says so; returning a fake id would mark the comment answered when nobody
    answered it.
    """

    def __init__(self, platform: Platform) -> None:
        self.platform = platform

    async def send_reply(self, external_comment_id: str, text: str) -> str:
        raise NotImplementedError(
            f"Replying through the {self.platform.value} API is not supported. Copy the approved text "
            "and post it from the app — the reply is saved here either way."
        )


class FakeReplySender(ReplySender):
    """Deterministic sender for tests and dry runs."""

    def __init__(
        self,
        platform: Platform = Platform.INSTAGRAM,
        *,
        reply_id: str = "fake-reply-1",
        raises: Exception | None = None,
    ) -> None:
        self.platform = platform
        self._reply_id = reply_id
        self._raises = raises
        self.sent: list[tuple[str, str]] = []

    async def send_reply(self, external_comment_id: str, text: str) -> str:
        if self._raises is not None:
            raise self._raises
        self.sent.append((external_comment_id, text))
        return self._reply_id
