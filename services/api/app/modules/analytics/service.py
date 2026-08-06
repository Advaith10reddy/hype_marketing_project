"""Analytics: collection, classification, attribution, and aggregation.

Everything here is read-back and reporting. The one rule that shapes the design is honesty: numbers are
presented with their limits attached, because a client who later discovers a figure was overstated stops
trusting all of them (`00-PROJECT-OVERVIEW.md` on attribution).
"""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.modules.analytics.correlation import (
    DEFAULT_BASELINE_DAYS,
    DEFAULT_WINDOW_DAYS,
    CorrelationResult,
    SalesPoint,
    compute_correlation,
    summarise,
)
from app.modules.analytics.models import (
    NEEDS_REPLY_INTENTS,
    Comment,
    CommentIntent,
    FollowerSnapshot,
    LinkClick,
    PostInsight,
    PromoCode,
    PromoRedemption,
    Sentiment,
    ShortLink,
)
from app.modules.analytics.prompts import CLASSIFIER_SYSTEM_PROMPT, build_classifier_user_content
from app.modules.analytics.sources import (
    InsightSource,
    MetaInsightSource,
    NullInsightSource,
)
from app.modules.calendars.models import Holiday
from app.modules.catalog.models import Product
from app.modules.generation.models import DraftStatus, PostDraft
from app.modules.ingestion.models import SalesRecord
from app.modules.integrations.llm import LLMClient, LLMError
from app.modules.integrations.meta import MetaClient
from app.modules.integrations.models import Platform, PlatformAccount, PlatformCredential
from app.modules.publishing.models import PublishJob, PublishJobStatus

logger = logging.getLogger(__name__)

#: When to measure a post after publishing. Early numbers are not final, which is exactly why the
#: table is a time series rather than a single row.
COLLECTION_OFFSETS = (timedelta(hours=1), timedelta(days=1), timedelta(days=7))

#: Don't re-measure within this of an existing snapshot for the same offset.
COLLECTION_TOLERANCE = timedelta(hours=6)

#: Comments per LLM call. Batching keeps cost down; too large a batch makes a misalignment expensive.
CLASSIFY_BATCH_SIZE = 20

SHORT_CODE_BYTES = 5


@dataclass(slots=True)
class CollectionSummary:
    posts_considered: int
    snapshots_written: int
    comments_written: int
    followers_written: int
    errors: list[str]


# --- Insight collection -----------------------------------------------------


async def _source_for(
    session: AsyncSession, account: PlatformAccount, settings: Settings
) -> InsightSource:
    if account.platform not in {Platform.INSTAGRAM, Platform.FACEBOOK}:
        return NullInsightSource(account.platform)

    credential = (
        await session.execute(
            select(PlatformCredential)
            .where(PlatformCredential.platform_account_id == account.id)
            .order_by(PlatformCredential.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if credential is None:
        return NullInsightSource(account.platform)

    return MetaInsightSource(
        MetaClient(credential.access_token_encrypted, api_version=settings.meta_api_version)
    )


def _due_offsets(published_at: datetime, existing: list[datetime], now: datetime) -> bool:
    """Whether this post is due another measurement.

    Deliberately simple: if any scheduled offset has passed and no snapshot sits near it, collect.
    """
    for offset in COLLECTION_OFFSETS:
        target = published_at + offset
        if target > now:
            continue
        if not any(abs(captured - target) <= COLLECTION_TOLERANCE for captured in existing):
            return True
    return False


async def collect_insights(
    session: AsyncSession,
    organization_id: uuid.UUID,
    settings: Settings,
    *,
    source: InsightSource | None = None,
    now: datetime | None = None,
) -> CollectionSummary:
    """Measure published posts that are due a reading."""
    now = now or datetime.now(tz=UTC)
    summary = CollectionSummary(0, 0, 0, 0, [])

    jobs = (
        (
            await session.execute(
                select(PublishJob).where(
                    PublishJob.organization_id == organization_id,
                    PublishJob.status == PublishJobStatus.PUBLISHED,
                    PublishJob.external_post_id.is_not(None),
                    PublishJob.published_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )

    accounts = {
        account.id: account
        for account in (
            await session.execute(
                select(PlatformAccount).where(PlatformAccount.organization_id == organization_id)
            )
        )
        .scalars()
        .all()
    }

    for job in jobs:
        summary.posts_considered += 1
        published_at = _as_utc(job.published_at) if job.published_at else None
        if published_at is None or job.external_post_id is None:
            continue

        existing = [
            _as_utc(captured)
            for captured in (
                await session.execute(
                    select(PostInsight.captured_at).where(
                        PostInsight.post_draft_id == job.post_draft_id,
                        PostInsight.platform == job.platform,
                    )
                )
            )
            .scalars()
            .all()
        ]
        if not _due_offsets(published_at, existing, now):
            continue

        account = accounts.get(job.platform_account_id) if job.platform_account_id else None
        active = source
        if active is None:
            if account is None:
                continue
            active = await _source_for(session, account, settings)

        try:
            snapshot = await active.fetch_insights(job.external_post_id, now=now)
        except NotImplementedError as exc:
            # Not an error worth alerting on: the platform simply cannot be read back yet.
            logger.info("insights_unavailable", extra={"platform": job.platform.value})
            summary.errors.append(str(exc))
            continue
        except Exception as exc:
            logger.warning("insight_collection_failed", extra={"job_id": str(job.id)})
            summary.errors.append(f"{job.platform.value}: {exc}")
            continue

        session.add(
            PostInsight(
                organization_id=organization_id,
                post_draft_id=job.post_draft_id,
                platform=job.platform,
                external_post_id=job.external_post_id,
                captured_at=snapshot.captured_at,
                reach=snapshot.reach,
                impressions=snapshot.impressions,
                likes=snapshot.likes,
                comments_count=snapshot.comments_count,
                shares=snapshot.shares,
                saves=snapshot.saves,
                video_views=snapshot.video_views,
                raw=snapshot.raw,
            )
        )
        summary.snapshots_written += 1

    # Follower growth, once a day per account.
    for account in accounts.values():
        latest = (
            await session.execute(
                select(func.max(FollowerSnapshot.captured_at)).where(
                    FollowerSnapshot.platform_account_id == account.id
                )
            )
        ).scalar_one_or_none()
        if latest is not None and now - _as_utc(latest) < timedelta(hours=20):
            continue

        active = source or await _source_for(session, account, settings)
        try:
            followers = await active.fetch_followers(account.external_account_id)
        except Exception:
            followers = None
        if followers is None:
            continue

        session.add(
            FollowerSnapshot(
                organization_id=organization_id,
                platform_account_id=account.id,
                followers=followers,
                captured_at=now,
            )
        )
        summary.followers_written += 1

    await session.commit()
    logger.info(
        "insights_collected",
        extra={
            "snapshots": summary.snapshots_written,
            "followers": summary.followers_written,
            "posts": summary.posts_considered,
        },
    )
    return summary


# --- Comment collection -----------------------------------------------------


async def collect_comments(
    session: AsyncSession,
    organization_id: uuid.UUID,
    settings: Settings,
    *,
    source: InsightSource | None = None,
) -> CollectionSummary:
    """Pull comments from published posts, deduped on the platform's own comment id."""
    summary = CollectionSummary(0, 0, 0, 0, [])

    jobs = (
        (
            await session.execute(
                select(PublishJob).where(
                    PublishJob.organization_id == organization_id,
                    PublishJob.status == PublishJobStatus.PUBLISHED,
                    PublishJob.external_post_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )

    existing_ids = set(
        (
            await session.execute(
                select(Comment.external_comment_id).where(
                    Comment.organization_id == organization_id
                )
            )
        )
        .scalars()
        .all()
    )

    for job in jobs:
        summary.posts_considered += 1
        if job.external_post_id is None:
            continue

        active = source
        if active is None:
            account = (
                await session.execute(
                    select(PlatformAccount).where(PlatformAccount.id == job.platform_account_id)
                )
            ).scalar_one_or_none()
            if account is None:
                continue
            active = await _source_for(session, account, settings)

        try:
            collected = await active.fetch_comments(job.external_post_id)
        except NotImplementedError:
            continue
        except Exception as exc:
            summary.errors.append(f"{job.platform.value}: {exc}")
            continue

        for item in collected:
            if item.external_comment_id in existing_ids:
                continue
            session.add(
                Comment(
                    organization_id=organization_id,
                    post_draft_id=job.post_draft_id,
                    platform=job.platform,
                    external_comment_id=item.external_comment_id,
                    author_handle=item.author_handle,
                    text=item.text,
                    posted_at=item.posted_at,
                )
            )
            existing_ids.add(item.external_comment_id)
            summary.comments_written += 1

    await session.commit()
    return summary


async def classify_comments(
    session: AsyncSession,
    organization_id: uuid.UUID,
    llm: LLMClient,
    *,
    limit: int = 100,
) -> int:
    """Classify unclassified comments in batches.

    A failed batch leaves those comments unclassified rather than guessing — a wrong sentiment label on
    real customer feedback is worse than a missing one.
    """
    pending = (
        (
            await session.execute(
                select(Comment)
                .where(
                    Comment.organization_id == organization_id,
                    Comment.sentiment.is_(None),
                )
                .order_by(Comment.posted_at.desc().nullslast())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not pending:
        return 0

    classified = 0
    for start in range(0, len(pending), CLASSIFY_BATCH_SIZE):
        batch = list(pending[start : start + CLASSIFY_BATCH_SIZE])
        try:
            result = await llm.classify_comments(
                CLASSIFIER_SYSTEM_PROMPT,
                build_classifier_user_content([comment.text for comment in batch]),
                len(batch),
            )
        except LLMError as exc:
            logger.warning("comment_classification_failed", extra={"error_message": exc.message})
            continue

        for comment, verdict in zip(batch, result.comments, strict=True):
            comment.sentiment = Sentiment(verdict.sentiment)
            comment.intent = CommentIntent(verdict.intent)
            # A price question or a complaint left unanswered is the costly kind of silence.
            comment.needs_reply = comment.intent in NEEDS_REPLY_INTENTS
            comment.classified_at = datetime.now(tz=UTC)
            classified += 1

    await session.commit()
    logger.info("comments_classified", extra={"classified": classified})
    return classified


# --- Attribution ------------------------------------------------------------


def generate_short_code() -> str:
    return secrets.token_urlsafe(SHORT_CODE_BYTES)[:8]


async def create_short_link(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    target_url: str,
    post_draft_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    utm: dict[str, Any] | None = None,
) -> ShortLink:
    link = ShortLink(
        organization_id=organization_id,
        short_code=generate_short_code(),
        target_url=target_url,
        post_draft_id=post_draft_id,
        campaign_id=campaign_id,
        utm=utm or {},
    )
    session.add(link)
    await session.commit()
    await session.refresh(link)
    return link


async def resolve_and_log_click(session: AsyncSession, short_code: str) -> str:
    """Log the click and return the destination.

    Records no visitor identity — no IP, no user agent, nothing that identifies a person. A click count
    is all the product needs, and storing more would be collecting PII for no reason.
    """
    link = (
        await session.execute(select(ShortLink).where(ShortLink.short_code == short_code))
    ).scalar_one_or_none()
    if link is None:
        raise NotFoundError("Unknown link")

    session.add(
        LinkClick(
            organization_id=link.organization_id,
            post_draft_id=link.post_draft_id,
            campaign_id=link.campaign_id,
            short_code=short_code,
            utm=link.utm,
            clicked_at=datetime.now(tz=UTC),
        )
    )
    await session.commit()
    return link.target_url


async def record_redemption(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    code: str,
    order_ref: str,
    redeemed_at: datetime,
    revenue: Decimal | None = None,
) -> PromoRedemption | None:
    """Match one redemption to its promo code.

    Returns `None` for an unknown code or a duplicate order — matching runs repeatedly over the same
    export, so both are normal rather than errors.
    """
    promo = (
        await session.execute(
            select(PromoCode).where(
                PromoCode.organization_id == organization_id,
                func.lower(PromoCode.code) == code.strip().lower(),
            )
        )
    ).scalar_one_or_none()
    if promo is None:
        return None

    duplicate = (
        await session.execute(
            select(PromoRedemption).where(
                PromoRedemption.promo_code_id == promo.id,
                PromoRedemption.order_ref == order_ref,
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        return None

    redemption = PromoRedemption(
        organization_id=organization_id,
        promo_code_id=promo.id,
        redeemed_at=redeemed_at,
        order_ref=order_ref,
        revenue=revenue,
    )
    session.add(redemption)
    return redemption


async def promo_summary(session: AsyncSession, organization_id: uuid.UUID) -> list[dict[str, Any]]:
    """Redemptions per code. The one attribution signal that is genuinely causal — someone had to see
    the post to know the code."""
    rows = (
        await session.execute(
            select(
                PromoCode.id,
                PromoCode.code,
                PromoCode.post_draft_id,
                PromoCode.campaign_id,
                func.count(PromoRedemption.id),
                func.coalesce(func.sum(PromoRedemption.revenue), 0),
            )
            .outerjoin(PromoRedemption, PromoRedemption.promo_code_id == PromoCode.id)
            .where(PromoCode.organization_id == organization_id)
            .group_by(PromoCode.id, PromoCode.code, PromoCode.post_draft_id, PromoCode.campaign_id)
            .order_by(PromoCode.code)
        )
    ).all()

    return [
        {
            "promo_code_id": str(row[0]),
            "code": row[1],
            "post_draft_id": str(row[2]) if row[2] else None,
            "campaign_id": str(row[3]) if row[3] else None,
            "redemptions": int(row[4]),
            "revenue": str(row[5]),
        }
        for row in rows
    ]


async def correlation_report(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    baseline_days: int = DEFAULT_BASELINE_DAYS,
    limit: int = 20,
) -> list[CorrelationResult]:
    """Correlation for every recently published post that featured a product."""
    drafts = (
        (
            await session.execute(
                select(PostDraft)
                .where(
                    PostDraft.organization_id == organization_id,
                    PostDraft.status == DraftStatus.PUBLISHED,
                    PostDraft.product_id.is_not(None),
                )
                .order_by(PostDraft.target_date.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not drafts:
        return []

    product_ids = {draft.product_id for draft in drafts if draft.product_id}
    products = {
        product.id: product
        for product in (await session.execute(select(Product).where(Product.id.in_(product_ids))))
        .scalars()
        .all()
    }

    earliest = min(draft.target_date for draft in drafts) - timedelta(days=baseline_days)
    sales_rows = (
        (
            await session.execute(
                select(SalesRecord).where(
                    SalesRecord.organization_id == organization_id,
                    SalesRecord.product_id.in_(product_ids),
                    SalesRecord.period_start >= datetime.combine(earliest, datetime.min.time()),
                )
            )
        )
        .scalars()
        .all()
    )

    by_product: dict[uuid.UUID, list[SalesPoint]] = {}
    for record in sales_rows:
        by_product.setdefault(record.product_id, []).append(
            SalesPoint(
                day=_as_utc(record.period_start).date(),
                units=record.units_sold,
                revenue=record.revenue or Decimal(0),
            )
        )

    holiday_rows = (
        (await session.execute(select(Holiday).where(Holiday.observed_on >= earliest)))
        .scalars()
        .all()
    )

    results: list[CorrelationResult] = []
    for draft in drafts:
        if draft.product_id is None:
            continue
        product = products.get(draft.product_id)
        if product is None:
            continue

        window_end = draft.target_date + timedelta(days=window_days)
        overlapping = tuple(
            holiday.name
            for holiday in holiday_rows
            if draft.target_date <= holiday.observed_on < window_end
        )

        results.append(
            compute_correlation(
                product_id=str(product.id),
                product_name=product.name,
                posted_on=draft.target_date,
                sales=by_product.get(draft.product_id, []),
                window_days=window_days,
                baseline_days=baseline_days,
                holidays_in_window=overlapping[:3],
            )
        )
    return results


# --- Aggregation for the client dashboard -----------------------------------


async def latest_insight_per_post(
    session: AsyncSession, organization_id: uuid.UUID, since: datetime
) -> list[PostInsight]:
    """The most recent measurement per post, which is the one worth reporting.

    Public because the Phase 6 rollups aggregate exactly this set — two definitions of "the current
    number for a post" would eventually disagree, and the dashboards would quietly contradict each other.
    """
    rows = (
        (
            await session.execute(
                select(PostInsight)
                .where(
                    PostInsight.organization_id == organization_id,
                    PostInsight.captured_at >= since,
                )
                .order_by(PostInsight.captured_at.desc())
            )
        )
        .scalars()
        .all()
    )

    latest: dict[tuple[uuid.UUID, Platform], PostInsight] = {}
    for insight in rows:
        latest.setdefault((insight.post_draft_id, insight.platform), insight)
    return list(latest.values())


async def overview(
    session: AsyncSession, organization_id: uuid.UUID, *, days: int = 30
) -> dict[str, Any]:
    since = datetime.now(tz=UTC) - timedelta(days=days)
    insights = await latest_insight_per_post(session, organization_id, since)

    total_reach = sum(insight.reach or 0 for insight in insights)
    total_engagements = sum(insight.engagements for insight in insights)

    follower_rows = (
        (
            await session.execute(
                select(FollowerSnapshot)
                .where(FollowerSnapshot.organization_id == organization_id)
                .order_by(FollowerSnapshot.captured_at)
            )
        )
        .scalars()
        .all()
    )
    in_window = [row for row in follower_rows if _as_utc(row.captured_at) >= since]
    follower_growth = (
        in_window[-1].followers - in_window[0].followers if len(in_window) >= 2 else None
    )

    published = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PostDraft)
                .where(
                    PostDraft.organization_id == organization_id,
                    PostDraft.status == DraftStatus.PUBLISHED,
                )
            )
        ).scalar_one()
    )

    needs_reply = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Comment)
                .where(
                    Comment.organization_id == organization_id,
                    Comment.needs_reply.is_(True),
                    Comment.replied.is_(False),
                )
            )
        ).scalar_one()
    )

    return {
        "window_days": days,
        "posts_published": published,
        "posts_measured": len(insights),
        "total_reach": total_reach,
        "total_engagements": total_engagements,
        "engagement_rate": (
            str((Decimal(total_engagements) / Decimal(total_reach) * 100).quantize(Decimal("0.01")))
            if total_reach
            else None
        ),
        "follower_growth": follower_growth,
        "followers_latest": follower_rows[-1].followers if follower_rows else None,
        "comments_needing_reply": needs_reply,
    }


async def engagement_series(
    session: AsyncSession, organization_id: uuid.UUID, *, days: int = 30
) -> list[dict[str, Any]]:
    """Per-post engagement over the window, newest first."""
    since = datetime.now(tz=UTC) - timedelta(days=days)
    insights = await latest_insight_per_post(session, organization_id, since)

    draft_ids = {insight.post_draft_id for insight in insights}
    drafts = {
        draft.id: draft
        for draft in (await session.execute(select(PostDraft).where(PostDraft.id.in_(draft_ids))))
        .scalars()
        .all()
    }

    series: list[dict[str, Any]] = []
    for insight in sorted(insights, key=lambda item: _as_utc(item.captured_at), reverse=True):
        draft = drafts.get(insight.post_draft_id)
        series.append(
            {
                "post_draft_id": str(insight.post_draft_id),
                "platform": insight.platform.value,
                "target_date": draft.target_date.isoformat() if draft else None,
                "post_type": draft.post_type.value if draft else None,
                "engagement_type": draft.engagement_type.value if draft else None,
                "captured_at": _as_utc(insight.captured_at).isoformat(),
                "reach": insight.reach,
                "impressions": insight.impressions,
                "likes": insight.likes,
                "comments": insight.comments_count,
                "shares": insight.shares,
                "saves": insight.saves,
                "engagements": insight.engagements,
                "engagement_rate": (
                    str(insight.engagement_rate) if insight.engagement_rate is not None else None
                ),
            }
        )
    return series


async def theme_performance(
    session: AsyncSession, organization_id: uuid.UUID, *, days: int = 90
) -> list[dict[str, Any]]:
    """Average engagement by theme, post type, and engagement type.

    This is what answers "is Tequila Tuesday beating Wine Myth Monday", and it is the same rollup the
    Phase 6 feedback loop consumes.
    """
    since = datetime.now(tz=UTC) - timedelta(days=days)
    insights = await latest_insight_per_post(session, organization_id, since)
    if not insights:
        return []

    draft_ids = {insight.post_draft_id for insight in insights}
    drafts = {
        draft.id: draft
        for draft in (await session.execute(select(PostDraft).where(PostDraft.id.in_(draft_ids))))
        .scalars()
        .all()
    }

    from app.modules.calendars.models import Theme

    themes = {
        theme.id: theme
        for theme in (
            await session.execute(select(Theme).where(Theme.organization_id == organization_id))
        )
        .scalars()
        .all()
    }

    buckets: dict[tuple[str, str], list[PostInsight]] = {}
    for insight in insights:
        draft = drafts.get(insight.post_draft_id)
        if draft is None:
            continue
        theme = themes.get(draft.theme_id) if draft.theme_id else None
        for dimension, value in (
            ("theme", theme.label if theme else "No theme"),
            ("post_type", draft.post_type.value),
            ("engagement_type", draft.engagement_type.value),
        ):
            buckets.setdefault((dimension, value), []).append(insight)

    results: list[dict[str, Any]] = []
    for (dimension, value), group in buckets.items():
        rates = [
            insight.engagement_rate for insight in group if insight.engagement_rate is not None
        ]
        reaches = [insight.reach for insight in group if insight.reach is not None]
        results.append(
            {
                "dimension": dimension,
                "value": value,
                "sample_size": len(group),
                "avg_engagement_rate": (
                    # Explicit Decimal start so the average never silently becomes a float.
                    str((sum(rates, Decimal(0)) / len(rates)).quantize(Decimal("0.01")))
                    if rates
                    else None
                ),
                "avg_reach": int(sum(reaches) / len(reaches)) if reaches else None,
                # A single post is an anecdote, and the dashboard says so.
                "reliable": len(group) >= 3,
            }
        )

    results.sort(key=lambda item: (item["dimension"], -(float(item["avg_engagement_rate"] or 0))))
    return results


async def comment_summary(
    session: AsyncSession, organization_id: uuid.UUID, *, days: int = 30
) -> dict[str, Any]:
    since = datetime.now(tz=UTC) - timedelta(days=days)
    rows = (
        (
            await session.execute(
                select(Comment).where(
                    Comment.organization_id == organization_id,
                    Comment.created_at >= since,
                )
            )
        )
        .scalars()
        .all()
    )

    by_sentiment: dict[str, int] = {}
    by_intent: dict[str, int] = {}
    for comment in rows:
        if comment.sentiment:
            by_sentiment[comment.sentiment.value] = by_sentiment.get(comment.sentiment.value, 0) + 1
        if comment.intent:
            by_intent[comment.intent.value] = by_intent.get(comment.intent.value, 0) + 1

    return {
        "window_days": days,
        "total": len(rows),
        "unclassified": sum(1 for comment in rows if comment.sentiment is None),
        "by_sentiment": by_sentiment,
        "by_intent": by_intent,
        "needs_reply": sum(1 for comment in rows if comment.needs_reply and not comment.replied),
    }


async def list_comments(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    sentiment: Sentiment | None = None,
    intent: CommentIntent | None = None,
    needs_reply: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Comment], int]:
    conditions = [Comment.organization_id == organization_id]
    if sentiment is not None:
        conditions.append(Comment.sentiment == sentiment)
    if intent is not None:
        conditions.append(Comment.intent == intent)
    if needs_reply is not None:
        conditions.append(Comment.needs_reply.is_(needs_reply))

    total = int(
        (
            await session.execute(select(func.count()).select_from(Comment).where(*conditions))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(Comment)
                .where(*conditions)
                .order_by(Comment.posted_at.desc().nullslast())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def post_insight_history(
    session: AsyncSession, organization_id: uuid.UUID, post_draft_id: uuid.UUID
) -> list[PostInsight]:
    """The full time series for one post — how the numbers matured, not just where they landed."""
    rows = (
        (
            await session.execute(
                select(PostInsight)
                .where(
                    PostInsight.organization_id == organization_id,
                    PostInsight.post_draft_id == post_draft_id,
                )
                .order_by(PostInsight.captured_at)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


def correlation_payload(results: list[CorrelationResult]) -> list[dict[str, Any]]:
    return [{**result.as_dict(), "summary": summarise(result)} for result in results]


def _as_utc(value: datetime) -> datetime:
    """Postgres returns aware datetimes; SQLite returns naive. Normalise before comparing."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def today_utc() -> date:
    return datetime.now(tz=UTC).date()
