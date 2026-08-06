from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.integrations.models import Platform, PlatformAccountStatus
from app.modules.publishing.models import PublishJobStatus, PublishMode


class PublishJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    post_draft_id: UUID
    platform: Platform
    platform_account_id: UUID | None
    scheduled_for: datetime
    status: PublishJobStatus
    mode: PublishMode
    external_container_id: str | None
    external_post_id: str | None
    permalink: str | None
    attempts: int
    last_error: dict[str, Any]
    published_at: datetime | None
    # True while the account is still in the controlled go-live phase: everything runs except the
    # final publish call.
    dry_run: bool
    idempotency_key: str
    created_at: datetime


class PublishNowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Omit to publish at the next dispatch tick.
    scheduled_for: datetime | None = None


class PublishNowResponse(BaseModel):
    draft_id: UUID
    job_ids: list[UUID]
    platforms: list[str]


class PlatformAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    platform: Platform
    external_account_id: str
    handle: str | None
    status: PlatformAccountStatus
    status_detail: str | None
    # TikTok direct posting stays off until the account passes TikTok's Content Posting API audit.
    can_direct_post: bool
    dry_run: bool
    last_checked_at: datetime | None


class PlatformAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Flip on only once TikTok's audit has passed for this account.
    can_direct_post: bool | None = None
    #: Turn off to go live for real.
    dry_run: bool | None = None


class DispatchResponse(BaseModel):
    status: str
    considered: int
    published: int
    throttled: int
    failed: int
    received_at: datetime


class TokenHealthEntry(BaseModel):
    account_id: UUID
    platform: Platform
    status: PlatformAccountStatus
    detail: str | None = None
    expires_at: datetime | None = None


class TokenHealthResponse(BaseModel):
    status: str
    accounts: list[TokenHealthEntry]
    received_at: datetime
