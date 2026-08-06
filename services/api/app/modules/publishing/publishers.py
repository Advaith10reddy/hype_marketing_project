"""Per-platform publish orchestration.

Each publisher turns "this draft, this media, this account" into a live post, hiding the platform's
particular sequence of round trips behind one call. The worker stays platform-agnostic.

`FakePublisher` exists because the docs are explicit that tests never hit real Meta or TikTok — and
because a bug here posts to a real business's real audience.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.modules.generation.enums import PostType
from app.modules.integrations.meta import MetaClient
from app.modules.integrations.tiktok import PrivacyLevel, TikTokClient, TikTokPolicyError
from app.modules.publishing.models import PublishMode

logger = logging.getLogger(__name__)

#: TikTok titles are short; long captions are truncated by the platform anyway.
TIKTOK_TITLE_LIMIT = 150


@dataclass(slots=True)
class PublishRequest:
    """Everything a publisher needs, resolved before the platform is called."""

    external_account_id: str
    caption: str
    media_urls: list[str]
    post_type: PostType
    first_comment: str | None = None
    #: Child container ids from a previous attempt, so a half-finished carousel resumes.
    existing_child_ids: list[str] = field(default_factory=list)
    existing_container_id: str | None = None
    mode: PublishMode = PublishMode.DIRECT
    dry_run: bool = False


@dataclass(slots=True)
class PublishOutcome:
    external_post_id: str | None
    permalink: str | None = None
    container_id: str | None = None
    child_ids: list[str] = field(default_factory=list)
    #: Set when the flow deliberately stopped short of a live post (dry run, or TikTok inbox).
    note: str | None = None

    @property
    def is_live(self) -> bool:
        return bool(self.external_post_id)


class Publisher(ABC):
    platform: str

    @abstractmethod
    async def publish(self, request: PublishRequest) -> PublishOutcome:
        """Push the post and return whatever identifies it afterwards."""


class InstagramPublisher(Publisher):
    platform = "instagram"

    def __init__(self, client: MetaClient) -> None:
        self._client = client

    async def publish(self, request: PublishRequest) -> PublishOutcome:
        if not request.media_urls:
            raise ValueError("Instagram requires at least one media URL")

        if request.post_type is PostType.CAROUSEL:
            return await self._publish_carousel(request)
        if request.post_type in {PostType.REEL, PostType.VIDEO}:
            # `VIDEO` is deprecated for single posts, so both go down the Reels path.
            return await self._publish_reel(request)
        if request.post_type is PostType.STORY:
            return await self._publish_story(request)
        return await self._publish_single_image(request)

    async def _finish(self, request: PublishRequest, container_id: str) -> PublishOutcome:
        """Publish a ready container, then attach the first comment."""
        if request.dry_run:
            # The container proves the media, caption, and credentials all work. Stop before it is
            # visible to anyone.
            return PublishOutcome(
                external_post_id=None,
                container_id=container_id,
                note="Dry run: container created and validated, publish call skipped.",
            )

        media_id = await self._client.publish_container(request.external_account_id, container_id)
        permalink = await self._client.get_permalink(media_id)

        if request.first_comment:
            await self._client.create_comment(media_id, request.first_comment)

        return PublishOutcome(
            external_post_id=media_id, permalink=permalink, container_id=container_id
        )

    async def _publish_single_image(self, request: PublishRequest) -> PublishOutcome:
        container_id = request.existing_container_id or await self._client.create_image_container(
            request.external_account_id,
            image_url=request.media_urls[0],
            caption=request.caption,
        )
        return await self._finish(request, container_id)

    async def _publish_reel(self, request: PublishRequest) -> PublishOutcome:
        container_id = request.existing_container_id or await self._client.create_reel_container(
            request.external_account_id,
            video_url=request.media_urls[0],
            caption=request.caption,
        )
        # Video needs transcoding; publishing early just fails.
        await self._client.wait_for_container(container_id)
        return await self._finish(request, container_id)

    async def _publish_story(self, request: PublishRequest) -> PublishOutcome:
        container_id = request.existing_container_id or await self._client.create_story_container(
            request.external_account_id, image_url=request.media_urls[0]
        )
        outcome = await self._finish(request, container_id)
        # Stories ignore captions, so a first comment would be meaningless.
        return outcome

    async def _publish_carousel(self, request: PublishRequest) -> PublishOutcome:
        """The longest flow, and the one most likely to fail halfway.

        Children already created on a previous attempt are reused rather than re-uploaded — otherwise
        a retry orphans containers and pays for the same media twice.
        """
        child_ids = list(request.existing_child_ids)
        remaining = request.media_urls[len(child_ids) :]

        for url in remaining:
            child_ids.append(
                await self._client.create_image_container(
                    request.external_account_id, image_url=url, is_carousel_item=True
                )
            )

        parent_id = request.existing_container_id or await self._client.create_carousel_parent(
            request.external_account_id, children=child_ids, caption=request.caption
        )

        outcome = await self._finish(request, parent_id)
        return PublishOutcome(
            external_post_id=outcome.external_post_id,
            permalink=outcome.permalink,
            container_id=parent_id,
            child_ids=child_ids,
            note=outcome.note,
        )


class FacebookPublisher(Publisher):
    platform = "facebook"

    def __init__(self, client: MetaClient) -> None:
        self._client = client

    async def publish(self, request: PublishRequest) -> PublishOutcome:
        if not request.media_urls:
            raise ValueError("A Facebook Page post requires media")

        if request.dry_run:
            return PublishOutcome(
                external_post_id=None, note="Dry run: Facebook publish call skipped."
            )

        if request.post_type in {PostType.REEL, PostType.VIDEO}:
            post_id = await self._client.publish_page_video(
                request.external_account_id,
                video_url=request.media_urls[0],
                description=request.caption,
            )
        else:
            post_id = await self._client.publish_page_photo(
                request.external_account_id,
                image_url=request.media_urls[0],
                message=request.caption,
            )
        return PublishOutcome(external_post_id=post_id)


class TikTokPublisher(Publisher):
    platform = "tiktok"

    def __init__(self, client: TikTokClient, *, can_direct_post: bool = False) -> None:
        self._client = client
        self._can_direct_post = can_direct_post

    async def publish(self, request: PublishRequest) -> PublishOutcome:
        if not request.media_urls:
            raise ValueError("TikTok requires a video URL")

        # Required before any publish, and it tells us which privacy levels are actually allowed.
        creator = await self._client.query_creator_info()

        wants_direct = request.mode is PublishMode.DIRECT and self._can_direct_post
        if request.mode is PublishMode.DIRECT and not self._can_direct_post:
            # Not an error: this is the documented default until the account passes TikTok's audit.
            logger.info("tiktok_direct_post_not_enabled_falling_back_to_inbox")

        if request.dry_run:
            return PublishOutcome(
                external_post_id=None,
                note=(
                    "Dry run: creator info fetched and validated, "
                    f"{'direct post' if wants_direct else 'inbox upload'} skipped."
                ),
            )

        if wants_direct:
            privacy = creator.best_public_level()
            if privacy is PrivacyLevel.SELF_ONLY:
                raise TikTokPolicyError(
                    "This TikTok account does not permit a public privacy level, so a direct post "
                    "would only be visible to the creator. Use inbox mode instead.",
                )
            publish_id = await self._client.init_direct_video_post(
                video_url=request.media_urls[0],
                title=request.caption[:TIKTOK_TITLE_LIMIT],
                privacy_level=privacy,
                disable_comment=creator.comment_disabled,
                # Alcohol brand content must declare itself.
                is_branded_content=False,
                is_your_brand=True,
            )
        else:
            publish_id = await self._client.init_inbox_upload(video_url=request.media_urls[0])

        status = await self._client.wait_for_publish(publish_id)

        if not wants_direct:
            # Inbox uploads are not live posts; the client finishes them in the TikTok app.
            return PublishOutcome(
                external_post_id=None,
                container_id=publish_id,
                note=(
                    "Uploaded to the creator's TikTok inbox. Someone must finish posting it from the "
                    "TikTok app — direct posting needs TikTok's Content Posting API audit."
                ),
            )

        return PublishOutcome(
            external_post_id=status.publicly_available_post_id or publish_id,
            container_id=publish_id,
        )


class FakePublisher(Publisher):
    """Deterministic publisher for tests and the local pipeline. Never touches a network."""

    def __init__(
        self,
        platform: str = "instagram",
        *,
        raises: Exception | None = None,
        post_id: str = "fake-post-1",
    ) -> None:
        self.platform = platform
        self._raises = raises
        self._post_id = post_id
        self.requests: list[PublishRequest] = []

    async def publish(self, request: PublishRequest) -> PublishOutcome:
        self.requests.append(request)
        if self._raises is not None:
            raise self._raises
        if request.dry_run:
            return PublishOutcome(external_post_id=None, note="Dry run (fake publisher).")
        return PublishOutcome(
            external_post_id=self._post_id,
            permalink=f"https://example.test/p/{self._post_id}",
            container_id="fake-container-1",
        )
