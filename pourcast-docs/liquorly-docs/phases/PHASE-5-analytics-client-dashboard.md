# Phase 5 — Analytics, Sentiment & Client Dashboard

> **Prereq reading:** all context files, especially `00-PROJECT-OVERVIEW.md` (client dashboard section, honest-attribution note) and `04-EXTERNAL-INTEGRATIONS.md` (insights + comments).
> **Depends on:** Phase 4 (need published posts to measure).
> **Goal:** close the loop — collect engagement metrics and comments back from the platforms, run sentiment/intent analysis, attribute sales lift honestly (promo codes + link tracking + correlation), and surface all of it in the **client-facing dashboard**.

## Objective

For every published post, the system periodically collects reach/engagement and comments, classifies comment sentiment + intent, tracks promo-code redemptions and link clicks, and computes correlation between featured products and their sales. The client logs into their dashboard and sees a content calendar, engagement analytics, comment intelligence, and an honestly-framed attribution view.

## Deliverables

1. Insights collector (Meta + TikTok) on a schedule → `post_insights`, `follower_snapshots`.
2. Comment collector → `comments`, with sentiment + intent classification.
3. Attribution: promo codes, redemptions matched from sales data, link-click tracking.
4. Correlation engine: featured product → sales-vs-baseline.
5. Client dashboard UI (analytics, calendar, comments, attribution).

## Tasks

### Insights collection (`modules/analytics`)
1. Scheduled job (Cloud Scheduler → worker) that, for each published post, pulls platform insights (reach, impressions, likes, comments count, shares, saves, video views) into `post_insights` (append-only time series so trends are visible). Collect at intervals (e.g. 1h, 24h, 7d after publish).
2. Daily `follower_snapshots` per platform account for growth tracking.
3. Store raw payloads in `post_insights.raw` for debugging/future metrics.

### Comment collection + NLP (`modules/analytics`)
4. Job to pull comments from published posts into `comments` (minimize PII per platform policy; support deletion when a source comment is deleted).
5. `LLMClient.classify_sentiment` → `sentiment` (positive/neutral/negative) + `intent` (`question_price`, `question_stock`, `praise`, `complaint`, `other`).
6. Flag `needs_reply=true` for questions/complaints; surface these prominently.
7. Treat comment text as **untrusted input** to the LLM (prompt-injection hygiene — see `03`).

### Attribution (`modules/analytics`)
8. **Promo codes:** `promo_codes` tied to a post/campaign; generate/assign per campaign. Match redemptions from ingested sales data (Phase 1) into `promo_redemptions`.
9. **Link tracking:** a link-in-bio / short-link with UTM per post/campaign → `link_clicks`. (Simple redirector endpoint that logs then 302s, or integrate a link service.)
10. **Correlation engine:** for a featured product, compute unit sales in the days after a post vs a 4-week baseline; expose as a correlation figure **clearly labelled as correlation, not proven causation** (per `00`). Never present a hard "sales caused by us" number the data can't support.
11. Roll up engagement by theme / post_type / engagement_type (feeds Phase 6 too).

### Client dashboard UI (`apps/client-dashboard`)
12. **Overview:** headline metrics (reach, engagement rate, follower growth, top posts) for a selectable date range.
13. **Content calendar:** posted + scheduled items with per-post engagement.
14. **Engagement analytics:** charts for reach/likes/comments/shares/saves over time; best-performing themes and post types (is Tequila Tuesday beating Wine Myth Monday?).
15. **Comment intelligence:** sentiment summary + highlighted comments; a clearly-marked "needs reply" list.
16. **Attribution:** promo-code redemptions per campaign, link clicks, and the correlation view with plain-English framing and a "how we measure this" explainer.
17. Respect roles: `client_admin`/`client_viewer` only; org-scoped.

## API endpoints (this phase)
- `GET /analytics/overview`, `GET /analytics/engagement`, `GET /analytics/themes`
- `GET /posts/{id}/insights`
- `GET /comments` (filters: sentiment, intent, needs_reply)
- `GET /attribution/promo`, `GET /attribution/correlation`
- `GET /r/{short_code}` (link redirector that logs a `link_clicks` row then 302s)
- Workers: `POST /workers/collect-insights`, `POST /workers/collect-comments`, `POST /workers/analyze-comments`

## Env vars introduced
- Reuses Meta/TikTok creds. `SHORTLINK_BASE_URL` (or a link-service key) for UTM redirects.

## Acceptance criteria
- [ ] After a post publishes (Phase 4 sandbox), the collector populates `post_insights` at the scheduled intervals.
- [ ] Comments are pulled and each gets a sentiment + intent; questions/complaints are flagged `needs_reply`.
- [ ] A promo code tied to a post matches redemptions from ingested sales data into `promo_redemptions`.
- [ ] The link redirector logs a `link_clicks` row and correctly forwards the user.
- [ ] The correlation view shows featured-product sales vs baseline, labelled as correlation (no overclaiming language).
- [ ] The client dashboard renders overview, calendar, engagement charts, comment intelligence, and attribution for the demo org — and is inaccessible to non-client roles / other orgs.
- [ ] Comment text cannot influence the classifier's instructions (prompt-injection test passes).

## Out of scope
- Auto-replying to comments and feeding performance back into scoring/generation (Phase 6).

## Gotchas
- **Honest attribution is a trust issue.** Overclaiming causal sales lift will burn client trust when it doesn't hold up. Frame correlation as correlation and explain the method.
- Insights are a **time series** — collect at intervals, don't overwrite; early numbers change as a post matures.
- Follow each platform's comment data-retention/deletion rules; store minimal PII.
- Platform insight fields and availability change; keep raw payloads and isolate field mapping.
