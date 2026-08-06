"""Rate-limit accounting.

Meta allows roughly 100 API-published posts per rolling 24 hours per account, plus hourly limits.
Hitting them does not just fail the request — repeated throttling gets an app's access reviewed, which
for a client-owned Developer App is a serious problem.

So we count our own posts and decline locally rather than discovering the ceiling by hitting it
(`01-ARCHITECTURE.md` § Rate-limit awareness).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.publishing.models import PublishJob, PublishJobStatus


@dataclass(slots=True)
class RateLimitVerdict:
    allowed: bool
    reason: str | None = None
    retry_after_seconds: int | None = None


async def _count_published(
    session: AsyncSession,
    platform_account_id: uuid.UUID,
    since: datetime,
) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(PublishJob)
                .where(
                    PublishJob.platform_account_id == platform_account_id,
                    PublishJob.status == PublishJobStatus.PUBLISHED,
                    PublishJob.published_at.is_not(None),
                    PublishJob.published_at >= since,
                )
            )
        ).scalar_one()
    )


async def check(
    session: AsyncSession,
    platform_account_id: uuid.UUID | None,
    *,
    daily_limit: int,
    hourly_limit: int,
    now: datetime | None = None,
) -> RateLimitVerdict:
    """Whether one more post may go out on this account right now.

    A carousel counts as one post, which is why this counts jobs rather than media items.
    """
    if platform_account_id is None:
        return RateLimitVerdict(allowed=True)

    now = now or datetime.now(tz=UTC)

    daily = await _count_published(session, platform_account_id, now - timedelta(hours=24))
    if daily >= daily_limit:
        return RateLimitVerdict(
            allowed=False,
            reason=f"{daily} posts published in the last 24h (limit {daily_limit})",
            # Nothing frees up until the oldest post ages out, so wait an hour and re-check.
            retry_after_seconds=3600,
        )

    hourly = await _count_published(session, platform_account_id, now - timedelta(hours=1))
    if hourly >= hourly_limit:
        return RateLimitVerdict(
            allowed=False,
            reason=f"{hourly} posts published in the last hour (limit {hourly_limit})",
            retry_after_seconds=900,
        )

    return RateLimitVerdict(allowed=True)
