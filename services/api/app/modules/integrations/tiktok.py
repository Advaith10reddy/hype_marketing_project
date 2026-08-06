"""TikTok Content Posting API client.

The two-gate reality that shapes this whole module (`04-EXTERNAL-INTEGRATIONS.md`):

* Base app review unlocks **upload-to-inbox** only — content lands in the creator's drafts and the
  client finishes posting by hand.
* A **second, separate audit** (weeks, often several rounds) unlocks **direct public posting**. Before
  it passes, direct posts are silently forced to `SELF_ONLY`, which looks like success and is not.

So inbox is the shipping default and direct posting sits behind a per-account capability flag. The UI
must not imply direct posting works before the audit — a post nobody can see is worse than a draft the
client knows to finish.

Also: `PULL_FROM_URL` only accepts media on a **verified domain**, and alcohol content gets extra
scrutiny with no paid path at all.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.core.errors import ExternalServiceError

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30.0
STATUS_POLL_ATTEMPTS = 30
STATUS_POLL_INTERVAL_SECONDS = 4.0


class TikTokError(ExternalServiceError):
    code = "tiktok_api_error"


class TikTokAuthError(TikTokError):
    code = "tiktok_auth_error"


class TikTokRateLimitError(TikTokError):
    code = "tiktok_rate_limited"


class TikTokPolicyError(TikTokError):
    """Content refused, or a privacy level the creator does not allow."""

    code = "tiktok_policy_error"


class PrivacyLevel(StrEnum):
    PUBLIC = "PUBLIC_TO_EVERYONE"
    FRIENDS = "MUTUAL_FOLLOW_FRIENDS"
    FOLLOWERS = "FOLLOWER_OF_CREATOR"
    SELF_ONLY = "SELF_ONLY"


@dataclass(slots=True)
class CreatorInfo:
    """What the creator's account actually permits. We are required to respect it."""

    nickname: str | None
    privacy_level_options: list[str] = field(default_factory=list)
    max_video_duration_seconds: int | None = None
    comment_disabled: bool = False
    duet_disabled: bool = False
    stitch_disabled: bool = False

    def allows(self, level: PrivacyLevel) -> bool:
        return level.value in self.privacy_level_options

    def best_public_level(self) -> PrivacyLevel:
        """The most public level this creator allows, falling back to self-only.

        Never assume PUBLIC: if the account does not offer it, sending it is an error.
        """
        for level in (PrivacyLevel.PUBLIC, PrivacyLevel.FOLLOWERS, PrivacyLevel.FRIENDS):
            if self.allows(level):
                return level
        return PrivacyLevel.SELF_ONLY


@dataclass(slots=True)
class PublishStatus:
    status: str
    publicly_available_post_id: str | None = None
    fail_reason: str | None = None

    @property
    def complete(self) -> bool:
        return self.status in {"PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"}

    @property
    def failed(self) -> bool:
        return self.status == "FAILED"


class TikTokClient:
    def __init__(
        self,
        access_token: str,
        *,
        base_url: str = "https://open.tiktokapis.com",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._token = access_token
        self._base_url = base_url.rstrip("/")
        self._client = client

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}{path}"

        async def send(client: httpx.AsyncClient) -> httpx.Response:
            return await self._send(client, url, payload)

        try:
            if self._client is not None:
                response = await send(self._client)
            else:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                    response = await send(client)
        except httpx.HTTPError as exc:
            raise TikTokError("Could not reach the TikTok API") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise TikTokError(f"TikTok returned non-JSON ({response.status_code})") from exc

        self._raise_for_error(body, response.status_code)
        return dict(body.get("data") or {})

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=8),
        reraise=True,
    )
    async def _send(
        self, client: httpx.AsyncClient, url: str, payload: dict[str, Any]
    ) -> httpx.Response:
        return await client.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
        )

    @staticmethod
    def _raise_for_error(body: dict[str, Any], status_code: int) -> None:
        error = body.get("error") or {}
        code = str(error.get("code") or "")

        if code in {"", "ok"} and status_code < 400:
            return

        message = str(error.get("message") or f"TikTok returned {status_code}")
        detail = {"code": code, "status": status_code, "log_id": error.get("log_id")}

        if code in {"access_token_invalid", "scope_not_authorized", "scope_permission_missed"}:
            raise TikTokAuthError(message, detail=detail)
        if code in {"rate_limit_exceeded", "spam_risk_too_many_posts"} or status_code == 429:
            raise TikTokRateLimitError(message, detail=detail)
        if code in {
            "privacy_level_option_mismatch",
            "url_ownership_unverified",
            "video_pull_failed",
        }:
            raise TikTokPolicyError(message, detail=detail)
        raise TikTokError(message, detail=detail)

    async def query_creator_info(self) -> CreatorInfo:
        """Required before any publish: it tells us which privacy levels are permitted."""
        data = await self._post("/v2/post/publish/creator_info/query/", {})
        return CreatorInfo(
            nickname=data.get("creator_nickname"),
            privacy_level_options=[str(item) for item in data.get("privacy_level_options") or []],
            max_video_duration_seconds=data.get("max_video_post_duration_sec"),
            comment_disabled=bool(data.get("comment_disabled")),
            duet_disabled=bool(data.get("duet_disabled")),
            stitch_disabled=bool(data.get("stitch_disabled")),
        )

    async def init_direct_video_post(
        self,
        *,
        video_url: str,
        title: str,
        privacy_level: PrivacyLevel,
        disable_comment: bool = False,
        is_branded_content: bool = False,
        is_your_brand: bool = True,
    ) -> str:
        """Public post. Only call this once the account is audited — otherwise TikTok forces
        SELF_ONLY and the post is invisible while looking successful."""
        payload: dict[str, Any] = {
            "post_info": {
                "title": title,
                "privacy_level": privacy_level.value,
                "disable_comment": disable_comment,
                # Commercial-content disclosure. Alcohol brand content must declare itself.
                "brand_content_toggle": is_branded_content,
                "brand_organic_toggle": is_your_brand,
            },
            "source_info": {"source": "PULL_FROM_URL", "video_url": video_url},
        }
        data = await self._post("/v2/post/publish/video/init/", payload)
        return str(data["publish_id"])

    async def init_inbox_upload(self, *, video_url: str) -> str:
        """Upload to the creator's inbox. The shipping default: works after base review, and the
        client finishes posting from the TikTok app."""
        payload = {"source_info": {"source": "PULL_FROM_URL", "video_url": video_url}}
        data = await self._post("/v2/post/publish/inbox/video/init/", payload)
        return str(data["publish_id"])

    async def get_status(self, publish_id: str) -> PublishStatus:
        data = await self._post("/v2/post/publish/status/fetch/", {"publish_id": publish_id})
        ids = (
            data.get("publicaly_available_post_id") or data.get("publicly_available_post_id") or []
        )
        return PublishStatus(
            status=str(data.get("status") or "UNKNOWN"),
            publicly_available_post_id=str(ids[0]) if ids else None,
            fail_reason=data.get("fail_reason"),
        )

    async def wait_for_publish(
        self,
        publish_id: str,
        *,
        attempts: int = STATUS_POLL_ATTEMPTS,
        interval: float = STATUS_POLL_INTERVAL_SECONDS,
    ) -> PublishStatus:
        for attempt in range(attempts):
            status = await self.get_status(publish_id)
            if status.complete:
                return status
            if status.failed:
                raise TikTokError(
                    "TikTok failed to publish the video", detail={"reason": status.fail_reason}
                )
            logger.debug(
                "tiktok_publish_pending",
                extra={"publish_id": publish_id, "attempt": attempt + 1},
            )
            await asyncio.sleep(interval)

        raise TikTokError(
            "TikTok did not finish publishing in time", detail={"publish_id": publish_id}
        )
