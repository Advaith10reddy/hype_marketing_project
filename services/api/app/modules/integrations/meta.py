"""Meta Graph API client for Instagram and Facebook publishing.

All Instagram publishing is a **container model** (`04-EXTERNAL-INTEGRATIONS.md`):

    create container → (poll until FINISHED, for video) → publish container → live media id

Constraints that shape the code rather than being incidental:

* Media must already sit at a **publicly reachable URL**. The API pulls it; there is no file upload.
* **Containers expire 24 hours after creation**, so they are created at publish time, never in advance.
* `VIDEO` is deprecated for single posts — Reels is the supported path.
* A carousel is one parent plus one child container per item, which is seven to nine round trips and
  therefore the flow most likely to fail halfway. Child ids are returned so the caller can resume.

The API version comes from config so a quarterly Graph bump is one setting.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.core.errors import ExternalServiceError

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.facebook.com"
REQUEST_TIMEOUT_SECONDS = 30.0

#: How long to wait for a video container to finish processing before giving up on this attempt.
CONTAINER_POLL_ATTEMPTS = 30
CONTAINER_POLL_INTERVAL_SECONDS = 4.0

#: Graph error subcodes that mean "your token is bad", not "try again later".
AUTH_ERROR_CODES = frozenset({102, 190, 463, 467})
#: Codes that mean we are being throttled.
RATE_LIMIT_ERROR_CODES = frozenset({4, 17, 32, 613})
#: Codes that mean the content itself was refused — retrying identical content is pointless.
POLICY_ERROR_CODES = frozenset({368, 1609005})


class MetaError(ExternalServiceError):
    code = "meta_api_error"


class MetaAuthError(MetaError):
    """The token is invalid or expired. The account should be flipped to `expired`."""

    code = "meta_auth_error"


class MetaRateLimitError(MetaError):
    """We are being throttled. Back off; do not treat as a content failure."""

    code = "meta_rate_limited"


class MetaPolicyError(MetaError):
    """Meta refused the content. Retrying the same content will not help."""

    code = "meta_policy_error"


@dataclass(slots=True)
class ContainerStatus:
    status_code: str
    error: str | None = None

    @property
    def finished(self) -> bool:
        return self.status_code == "FINISHED"

    @property
    def failed(self) -> bool:
        return self.status_code == "ERROR"


@dataclass(slots=True)
class MetaPublishResult:
    external_post_id: str
    permalink: str | None = None
    container_id: str | None = None
    child_ids: list[str] = field(default_factory=list)


def classify_error(payload: dict[str, Any], status_code: int) -> MetaError:
    """Turn a Graph error into something the worker can act on differently.

    The distinction matters: an auth error should pause the account, a rate limit should back off, and
    a policy rejection should stop retrying and get a human's attention.
    """
    error = payload.get("error") or {}
    code = error.get("code")
    subcode = error.get("error_subcode")
    message = str(error.get("message") or f"Graph API returned {status_code}")
    detail = {"code": code, "subcode": subcode, "status": status_code}

    if code in AUTH_ERROR_CODES:
        return MetaAuthError(message, detail=detail)
    if code in RATE_LIMIT_ERROR_CODES or status_code == 429:
        return MetaRateLimitError(message, detail=detail)
    if code in POLICY_ERROR_CODES:
        return MetaPolicyError(message, detail=detail)
    return MetaError(message, detail=detail)


class MetaClient:
    """Thin, explicit wrapper over the Graph endpoints we use."""

    def __init__(
        self,
        access_token: str,
        *,
        api_version: str = "v21.0",
        client: httpx.AsyncClient | None = None,
        base_url: str = GRAPH_BASE,
    ) -> None:
        self._token = access_token
        self._api_version = api_version
        self._client = client
        self._base_url = base_url.rstrip("/")

    @property
    def root(self) -> str:
        return f"{self._base_url}/{self._api_version}"

    async def _request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = dict(params or {})
        payload["access_token"] = self._token

        async def send(client: httpx.AsyncClient) -> httpx.Response:
            return await self._send(client, method, f"{self.root}{path}", payload)

        try:
            if self._client is not None:
                response = await send(self._client)
            else:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                    response = await send(client)
        except httpx.HTTPError as exc:
            raise MetaError("Could not reach the Meta Graph API") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise MetaError(f"Graph API returned non-JSON ({response.status_code})") from exc

        if response.status_code >= 400 or "error" in body:
            raise classify_error(body, response.status_code)
        return body  # type: ignore[no-any-return]

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=8),
        reraise=True,
    )
    async def _send(
        self, client: httpx.AsyncClient, method: str, url: str, payload: dict[str, Any]
    ) -> httpx.Response:
        if method == "GET":
            return await client.get(url, params=payload)
        return await client.post(url, data=payload)

    # --- Instagram: containers ---------------------------------------------

    async def create_image_container(
        self,
        ig_user_id: str,
        *,
        image_url: str,
        caption: str | None = None,
        is_carousel_item: bool = False,
    ) -> str:
        params: dict[str, Any] = {"image_url": image_url}
        if is_carousel_item:
            # Children must not carry a caption; the parent owns it.
            params["is_carousel_item"] = "true"
        elif caption is not None:
            params["caption"] = caption

        body = await self._request("POST", f"/{ig_user_id}/media", params=params)
        return str(body["id"])

    async def create_reel_container(
        self,
        ig_user_id: str,
        *,
        video_url: str,
        caption: str | None = None,
        cover_url: str | None = None,
        share_to_feed: bool = True,
    ) -> str:
        params: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": video_url,
            "share_to_feed": "true" if share_to_feed else "false",
        }
        if caption is not None:
            params["caption"] = caption
        if cover_url:
            params["cover_url"] = cover_url

        body = await self._request("POST", f"/{ig_user_id}/media", params=params)
        return str(body["id"])

    async def create_story_container(self, ig_user_id: str, *, image_url: str) -> str:
        # Captions are ignored on Stories, so none is sent.
        body = await self._request(
            "POST", f"/{ig_user_id}/media", params={"media_type": "STORIES", "image_url": image_url}
        )
        return str(body["id"])

    async def create_carousel_parent(
        self, ig_user_id: str, *, children: list[str], caption: str | None = None
    ) -> str:
        params: dict[str, Any] = {
            "media_type": "CAROUSEL",
            # The API wants a comma-separated string, not a repeated parameter.
            "children": ",".join(children),
        }
        if caption is not None:
            params["caption"] = caption

        body = await self._request("POST", f"/{ig_user_id}/media", params=params)
        return str(body["id"])

    async def get_container_status(self, container_id: str) -> ContainerStatus:
        body = await self._request(
            "GET", f"/{container_id}", params={"fields": "status_code,status"}
        )
        return ContainerStatus(
            status_code=str(body.get("status_code") or "UNKNOWN"),
            error=body.get("status"),
        )

    async def wait_for_container(
        self,
        container_id: str,
        *,
        attempts: int = CONTAINER_POLL_ATTEMPTS,
        interval: float = CONTAINER_POLL_INTERVAL_SECONDS,
    ) -> None:
        """Poll a video container until the platform has finished transcoding it.

        Publishing before `FINISHED` fails, and how long it takes depends on the video, so this has to
        be a poll rather than a fixed wait.
        """
        for attempt in range(attempts):
            status = await self.get_container_status(container_id)
            if status.finished:
                return
            if status.failed:
                raise MetaError("Meta failed to process the video", detail={"status": status.error})
            logger.debug(
                "meta_container_pending",
                extra={"container_id": container_id, "attempt": attempt + 1},
            )
            await asyncio.sleep(interval)

        raise MetaError(
            "The video container did not finish processing in time",
            detail={"container_id": container_id},
        )

    async def publish_container(self, ig_user_id: str, container_id: str) -> str:
        body = await self._request(
            "POST", f"/{ig_user_id}/media_publish", params={"creation_id": container_id}
        )
        return str(body["id"])

    async def get_permalink(self, media_id: str) -> str | None:
        try:
            body = await self._request("GET", f"/{media_id}", params={"fields": "permalink"})
        except MetaError:
            # A missing permalink is cosmetic; the post is already live and must not be re-published.
            logger.info("meta_permalink_unavailable", extra={"media_id": media_id})
            return None
        return body.get("permalink")

    async def create_comment(self, media_id: str, message: str) -> str | None:
        """Post the first comment, which is where hashtags conventionally go."""
        try:
            body = await self._request("POST", f"/{media_id}/comments", params={"message": message})
        except MetaError as exc:
            # The post is live; a failed first comment is not worth failing the job over.
            logger.warning("meta_first_comment_failed", extra={"error_message": exc.message})
            return None
        return str(body.get("id")) if body.get("id") else None

    # --- Facebook Page ------------------------------------------------------

    async def publish_page_photo(
        self, page_id: str, *, image_url: str, message: str | None = None
    ) -> str:
        params: dict[str, Any] = {"url": image_url, "published": "true"}
        if message is not None:
            params["message"] = message
        body = await self._request("POST", f"/{page_id}/photos", params=params)
        return str(body.get("post_id") or body["id"])

    async def publish_page_video(
        self, page_id: str, *, video_url: str, description: str | None = None
    ) -> str:
        params: dict[str, Any] = {"file_url": video_url}
        if description is not None:
            params["description"] = description
        body = await self._request("POST", f"/{page_id}/videos", params=params)
        return str(body["id"])

    # --- Insights and comments (Phase 5) -----------------------------------

    async def get_media_insights(self, media_id: str, *, metrics: list[str]) -> dict[str, int]:
        """Media insights, flattened to metric → value.

        Available metrics differ by media type and change over time, so an unavailable metric is
        skipped rather than failing the whole collection.
        """
        body = await self._request(
            "GET", f"/{media_id}/insights", params={"metric": ",".join(metrics)}
        )
        values: dict[str, int] = {}
        for entry in body.get("data") or []:
            name = entry.get("name")
            series = entry.get("values") or []
            if name and series:
                raw = series[0].get("value")
                if isinstance(raw, int):
                    values[str(name)] = raw
        return values

    async def get_media_comments(self, media_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        body = await self._request(
            "GET",
            f"/{media_id}/comments",
            params={"fields": "id,text,timestamp,username", "limit": limit},
        )
        return list(body.get("data") or [])

    async def reply_to_comment(self, comment_id: str, message: str) -> str:
        """Reply to a comment (Phase 6).

        Unlike the first comment on our own post, a failure here is *not* swallowed: a human approved
        this specific text expecting it to appear, so a silent failure would leave a customer's question
        looking answered when it is not.
        """
        body = await self._request("POST", f"/{comment_id}/replies", params={"message": message})
        return str(body["id"])

    async def get_follower_count(self, ig_user_id: str) -> int | None:
        body = await self._request("GET", f"/{ig_user_id}", params={"fields": "followers_count"})
        count = body.get("followers_count")
        return int(count) if isinstance(count, int) else None

    # --- Token health -------------------------------------------------------

    async def debug_token(self) -> dict[str, Any]:
        """Ask Meta whether the token is still valid and when it expires."""
        body = await self._request("GET", "/debug_token", params={"input_token": self._token})
        return dict(body.get("data") or {})
