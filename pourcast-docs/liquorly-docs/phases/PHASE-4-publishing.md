# Phase 4 — Publishing

> **Prereq reading:** all context files, especially `04-EXTERNAL-INTEGRATIONS.md` (Meta + TikTok flows, limits) and `03-COMPLIANCE-AND-GUARDRAILS.md`.
> **Depends on:** Phase 3 (only approved drafts publish).
> **Goal:** actually push approved posts to Instagram, Facebook, and TikTok, on schedule, reliably — with media hosting, the multi-step container flows, token management, retries, rate-limit handling, and idempotency. Start in a test/sandbox mode and go live carefully.

## Objective

An approved draft with a schedule intent becomes one or more `publish_jobs` (one per target platform). At the scheduled time, a worker uploads the media to the CDN, runs the platform's publish flow, records the live post id + permalink, and updates status. Failures retry safely and surface in the internal dashboard. No draft publishes without prior human approval (enforced from Phase 3).

## Deliverables

1. Token management: acquire, store (encrypted), refresh; token-health checks.
2. Media hosting pipeline: asset → CDN URL that platforms can pull.
3. Meta publisher: single image, carousel, Reel, Facebook Page post.
4. TikTok publisher: inbox-upload (default/fallback) + direct-post (behind capability flag).
5. Scheduler: approved+scheduled drafts → `publish_jobs` fired at the right time via Cloud Tasks.
6. Retry, rate-limit accounting, idempotency, circuit-breaker on auth/policy errors.
7. Internal dashboard publishing views (queue, status, retry, errors).
8. A **test mode** and a controlled go-live.

## Tasks

### Token management (`modules/integrations/meta`, `.../tiktok`)
1. Meta: prefer a **System User token** created in **the client's Business Manager** (non-expiring, and it survives handover). If using user OAuth instead, implement short→long-lived exchange + a refresh worker (50–55 day cadence). Store in `platform_credentials` (encrypted); the token authenticates against the **client-owned** Developer App.
2. TikTok: OAuth token acquisition + refresh worker before expiry, against **the client's** TikTok app.
3. `token_health` check + a scheduled job that refreshes/validates tokens and flips `platform_account.status` to `expired`/`error` (with an internal alert) when something breaks.

### Media hosting (`modules/publishing` + `modules/assets`)
4. Before publishing, ensure the asset is at a **publicly reachable CDN URL** (platforms pull from URLs; no direct file upload for Meta). Record in `media_uploads`.
5. Validate media meets platform specs (aspect ratio, duration, codec, size) per `04`; transcode/normalize if needed (e.g. Reels 9:16, 5–90s, H.264).
6. For TikTok `PULL_FROM_URL`, ensure the CDN domain is the **verified** domain.

### Meta publisher
7. **Single image:** create container (`image_url` + caption) → publish. Post first-comment hashtags if used.
8. **Reel:** create container (`media_type=REELS`, `video_url`, optional `cover_url`, `share_to_feed`) → poll `status_code` until `FINISHED` → publish.
9. **Carousel:** create child containers (`is_carousel_item=true`) → parent (`media_type=CAROUSEL`, comma-separated `children`) → publish parent. Handle partial-failure recovery (reuse finished children, don't duplicate).
10. **Facebook Page:** publish photo/video/link to the linked Page.
11. Respect the **24h container expiry** and **100 posts/24h** limit; account for both in the rate-limiter.

### TikTok publisher
12. **Query creator info** first (allowed privacy levels) — required.
13. **Inbox mode** (`SEND_TO_USER_INBOX`) as the default/fallback (works after base app review; client finishes posting).
14. **Direct post** (`DIRECT_POST`) behind a per-account `can_direct_post` capability flag, flipped on only once the account/app is audited. Init → poll `status/fetch` until complete.
15. Include commercial/branded-content disclosure flags where applicable.

### Scheduling & jobs (`modules/publishing/workers`)
16. On draft approval+schedule-intent, create `publish_jobs` (one per platform) with `scheduled_for` (UTC, from posting windows) and an `idempotency_key`.
17. A Cloud Scheduler tick (or per-job Cloud Task with a delay) dispatches due jobs to the publish worker.
18. Publish worker: load job → guard (draft still approved & compliant) → host media → run platform flow → persist `external_post_id` + `permalink` → set status. **Idempotent**: re-running never double-posts (check external id / idempotency key first).
19. **Retry** with exponential backoff on transient errors; cap attempts; on terminal failure set `failed` + `last_error` and alert the dashboard.
20. **Rate-limit accounting** per account; back off/queue instead of hammering.
21. **Circuit breaker:** on repeated auth/policy errors, pause the account's jobs, flip `platform_account.status`, alert internally.

### Internal dashboard UI
22. Publishing queue: upcoming/processing/published/failed jobs with per-platform status and permalinks.
23. Manual controls: retry a failed job, cancel a queued job, "publish now" for an approved draft.
24. Token/account health panel (connected/expired/error) with a re-auth prompt.

## API endpoints (this phase)
- `POST /post-drafts/{id}/publish-now` (approved only)
- `GET /publish-jobs`, `GET /publish-jobs/{id}`
- `POST /publish-jobs/{id}/retry`, `POST /publish-jobs/{id}/cancel`
- `GET /platform-accounts` (health), `POST /platform-accounts/{id}/reauth`
- Workers: `POST /workers/dispatch-due-jobs`, `POST /workers/publish-job`, `POST /workers/refresh-tokens`

## Env vars introduced
- `META_APP_ID`, `META_APP_SECRET`, `META_API_VERSION`, `META_SYSTEM_USER_TOKEN` (or OAuth config)
- `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_API_BASE`
- `CDN_BASE_URL`, verified-domain config

## Acceptance criteria
- [ ] An approved draft with a schedule intent produces the correct `publish_jobs` (one per target platform).
- [ ] Against the platform **sandbox/test** accounts: a single image, a carousel, and a Reel each publish successfully and store `external_post_id` + `permalink`.
- [ ] TikTok inbox-upload works end to end (content appears in the creator's inbox/drafts).
- [ ] Direct-post is correctly gated behind the capability flag and only attempted when enabled.
- [ ] Re-running a publish job (same idempotency key) does **not** create a duplicate post.
- [ ] A container that fails/times out is retried; terminal failures show in the dashboard with the error.
- [ ] Token refresh worker keeps tokens valid; an expired/broken token flips account status and alerts.
- [ ] The publish worker refuses to publish a draft that is not `approved` (and compliant) — verified by test.
- [ ] Rate-limit accounting prevents exceeding Meta's 100/24h and hourly limits.

## Out of scope
- Collecting insights/comments back (Phase 5).
- Any auto-publish without approval — not permitted, ever.

## Gotchas
- **Media must be publicly reachable** before you call the platform APIs; a private bucket URL will fail silently-ish. Test the CDN URL from outside your network.
- Containers **expire in 24h** — don't create them far ahead of the publish time.
- Carousel publishing is 7–9 round trips; build partial-failure recovery so a mid-flow failure doesn't orphan containers or duplicate posts.
- TikTok's two-gate model: ship inbox mode first; direct post only after the audit. Don't let the UI imply direct posting works before the account is audited.
- Go live gradually: start with the test account, then the real account at low frequency, verify formats render correctly, then ramp.
