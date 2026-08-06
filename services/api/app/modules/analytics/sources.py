"""Where insights and comments come from.

Behind an interface for the same reason as everything else that talks to a platform: the field names
change, the availability changes, and tests must never depend on a live account. Raw payloads are
carried through so a metric we do not map today can be backfilled from history later.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.modules.integrations.meta import MetaClient, MetaError
from app.modules.integrations.models import Platform

logger = logging.getLogger(__name__)

#: Instagram media insight metrics. Availability varies by media type, so misses are tolerated.
IG_METRICS = ["reach", "impressions", "likes", "comments", "shares", "saved", "video_views"]

#: Our field name ← the platform's field name.
IG_FIELD_MAP = {
    "reach": "reach",
    "impressions": "impressions",
    "likes": "likes",
    "comments_count": "comments",
    "shares": "shares",
    "saves": "saved",
    "video_views": "video_views",
}


@dataclass(slots=True)
class InsightSnapshot:
    captured_at: datetime
    reach: int | None = None
    impressions: int | None = None
    likes: int | None = None
    comments_count: int | None = None
    shares: int | None = None
    saves: int | None = None
    video_views: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CollectedComment:
    external_comment_id: str
    text: str
    author_handle: str | None
    posted_at: datetime | None


class InsightSource(ABC):
    """Interface for reading engagement data back from a platform."""

    platform: Platform

    @abstractmethod
    async def fetch_insights(self, external_post_id: str, *, now: datetime) -> InsightSnapshot:
        """Current metrics for one post."""

    @abstractmethod
    async def fetch_comments(self, external_post_id: str) -> list[CollectedComment]:
        """Comments on one post."""

    @abstractmethod
    async def fetch_followers(self, external_account_id: str) -> int | None:
        """Current follower count, or None when the platform will not say."""


class MetaInsightSource(InsightSource):
    platform = Platform.INSTAGRAM

    def __init__(self, client: MetaClient) -> None:
        self._client = client

    async def fetch_insights(self, external_post_id: str, *, now: datetime) -> InsightSnapshot:
        values = await self._client.get_media_insights(external_post_id, metrics=IG_METRICS)
        return InsightSnapshot(
            captured_at=now,
            **{our_name: values.get(their_name) for our_name, their_name in IG_FIELD_MAP.items()},
            raw=dict(values),
        )

    async def fetch_comments(self, external_post_id: str) -> list[CollectedComment]:
        collected: list[CollectedComment] = []
        for item in await self._client.get_media_comments(external_post_id):
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            collected.append(
                CollectedComment(
                    external_comment_id=str(item["id"]),
                    text=text,
                    author_handle=item.get("username"),
                    posted_at=_parse_timestamp(item.get("timestamp")),
                )
            )
        return collected

    async def fetch_followers(self, external_account_id: str) -> int | None:
        try:
            return await self._client.get_follower_count(external_account_id)
        except MetaError as exc:
            logger.info("follower_count_unavailable", extra={"error_message": exc.message})
            return None


class NullInsightSource(InsightSource):
    """What runs for a platform we cannot read back from.

    TikTok's analytics require scopes beyond the Content Posting API, so until the client's app has
    them there is nothing to collect — and pretending otherwise would put zeros in the client's charts
    as though they were measurements.
    """

    def __init__(self, platform: Platform) -> None:
        self.platform = platform

    async def fetch_insights(self, external_post_id: str, *, now: datetime) -> InsightSnapshot:
        raise NotImplementedError(
            f"Reading insights back from {self.platform.value} is not configured. It needs the "
            "client's app to hold the analytics scopes."
        )

    async def fetch_comments(self, external_post_id: str) -> list[CollectedComment]:
        raise NotImplementedError(
            f"Comment collection for {self.platform.value} is not configured."
        )

    async def fetch_followers(self, external_account_id: str) -> int | None:
        return None


class FakeInsightSource(InsightSource):
    """Deterministic source for tests and local development."""

    def __init__(
        self,
        platform: Platform = Platform.INSTAGRAM,
        *,
        snapshot: InsightSnapshot | None = None,
        comments: list[CollectedComment] | None = None,
        followers: int | None = 1234,
    ) -> None:
        self.platform = platform
        self._snapshot = snapshot
        self._comments = comments or []
        self._followers = followers

    async def fetch_insights(self, external_post_id: str, *, now: datetime) -> InsightSnapshot:
        if self._snapshot is not None:
            return self._snapshot
        return InsightSnapshot(
            captured_at=now,
            reach=1000,
            impressions=1400,
            likes=80,
            comments_count=len(self._comments),
            shares=6,
            saves=12,
            raw={"source": "fake"},
        )

    async def fetch_comments(self, external_post_id: str) -> list[CollectedComment]:
        return list(self._comments)

    async def fetch_followers(self, external_account_id: str) -> int | None:
        return self._followers


def _parse_timestamp(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
