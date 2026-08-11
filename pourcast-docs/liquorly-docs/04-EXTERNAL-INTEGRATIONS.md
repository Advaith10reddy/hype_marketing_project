# 04 — External Integrations Reference

> Reference for every external system. Verify exact endpoints, API versions, and limits against the official docs at build time — Meta ships a new Graph API version quarterly and TikTok changes rules often. Do not hard-code a version string in an evergreen way; centralize it in config.

All integrations live under `services/api/app/modules/integrations/` behind clean interfaces so they can be mocked in tests and swapped.

---

## Meta (Instagram + Facebook)

### Account prerequisites (handled outside code, tracked in setup)
> **Ownership rule:** every Meta asset below is created under and owned by **the client's** Meta/Facebook account. We are added as **admins/collaborators** on the client's Business Manager and Developer App — access we can revoke on exit — never as owners. This is what makes the software standalone-portable. See `05-OWNERSHIP-AND-HANDOVER.md`.

- Instagram **Business** account, linked to a **Facebook Page**, both inside **the client's Business Manager**.
- **The client's Meta Developer App** (Business type) with the Instagram Graph API product, created under the client's Facebook account. We are added as developers/admins on it.
- **Business verification** completed on **the client's** Business Manager (the client is handling this).
- App Review approved for the permissions below (submitted from the client-owned app).
- We access these assets as authorized users; on handover, our access is removed and everything keeps working under the client's ownership.

### Permissions (request all in one App Review submission)
- `instagram_business_basic` — read profile/media
- `instagram_business_content_publish` — publish photos, Reels, carousels, Stories
- `instagram_business_manage_comments` — read/reply comments (Phase 5/6)
- `pages_manage_posts`, `pages_read_engagement` — Facebook Page publishing + insights
- (`instagram_business_manage_messages` only if DMs are ever in scope — not Phase 1–6)

### Auth / tokens
- Prefer a **System User token** created in **the client's Business Manager** for server-to-server publishing — it does not expire, avoiding the 60-day refresh cycle, and it survives our departure (the client owns the System User). This is the recommended handover-friendly approach.
- If using user OAuth instead: short-lived (~1h) → exchange for long-lived (~60 days) → refresh every 50–55 days. Note Instagram uses different hosts for exchange/refresh (`graph.instagram.com`) vs initial auth.
- Store tokens in `platform_credentials`, encrypted. Build a token-health check + refresh worker regardless (Phase 4).

### Publishing model (container → publish)
All IG publishing is a container model:
1. `POST /{ig-user-id}/media` with the media + caption → returns a **container id**.
2. For video/Reels: poll `GET /{container-id}?fields=status_code` until `FINISHED`.
3. `POST /{ig-user-id}/media_publish` with the container id → returns the live media id.

Per type:
- **Single image:** create container (image_url + caption) → publish. (Images process fast; minimal polling.)
- **Reels:** container with `media_type=REELS`, a public `video_url`, optional `cover_url`, `share_to_feed=true` → poll until FINISHED → publish. Reels-tab eligibility ~9:16, 5–90s, H.264/HEVC.
- **Carousel:** create one child container per item (`is_carousel_item=true`) → create parent (`media_type=CAROUSEL`, `children=id1,id2,...` as a comma-separated string) → publish parent. All items are cropped to the first item's aspect ratio.
- **Stories:** `media_type=STORIES`; captions are ignored for Stories.

### Hard constraints (design around these)
- **Media must be at a publicly accessible URL** — the API pulls from your URL; it does not accept file uploads. → Upload assets to the GCS/CDN bucket first, pass the CDN URL.
- **Containers expire if not published within 24h.**
- **~100 API-published posts per 24h rolling window per account.** Carousel = 1 post.
- **Caption ≤ 2,200 chars**; first 125 shown before truncation; ≤ 30 hashtags; no bold/italic via API.
- `VIDEO` media_type is deprecated for single posts — use `REELS`.
- Publishing has no native "publish at future time" for Reels — **we own the scheduler** (Cloud Tasks fires the publish at the scheduled time).

### Facebook Page
- Publish photos/links/videos to the linked Page via the Page node with the Page token. Simpler than IG; reuse the same auth chain.

### Insights (Phase 5)
- Media insights (reach, impressions, likes, comments, shares, saves, video views) via the media insights edge.
- Comments via the comments edge (Phase 5/6).

---

## TikTok (Content Posting API)

### Prerequisites
> **Ownership rule:** same as Meta — the TikTok developer account and app are created under **the client's** ownership; we are collaborators. On exit, our access is removed and posting continues under the client's app.

- TikTok **Business** account (client's).
- **The client's app** on **developers.tiktok.com** with the **Content Posting API** product added.
- **Domain verification** in the developer portal for any domain used in `PULL_FROM_URL` — see the CDN-domain ownership note in `05-OWNERSHIP-AND-HANDOVER.md` (the verified domain should be client-owned or transferable so it survives handover).

### The two-gate reality (critical for planning)
- **Base app review** → only unlocks **upload-to-inbox** (`SEND_TO_USER_INBOX`): content lands in the creator's TikTok inbox/drafts and the client finishes posting manually.
- **Content Posting API audit** (a second, separate review, 2–4 weeks, often multiple rounds) → unlocks **Direct Post** (public). Before the audit passes, direct posts are forced to `SELF_ONLY` (only the creator sees them).
- **Design for both:** implement `SEND_TO_USER_INBOX` as the shipping default/fallback and `DIRECT_POST` behind a per-account capability flag that we flip on once audited. The publishing module chooses the mode from a config flag on the `platform_account`.

### Scopes
- `video.upload` (inbox), `video.publish` (direct post). Photo mode has its own flow/scope.

### Auth / tokens
- OAuth 2.0; refresh tokens before expiry via a worker.

### Publishing flow (video)
1. **Query creator info** (`.../creator_info/query/`) — returns allowed privacy levels; you must respect these.
2. **Init** `POST /v2/post/publish/video/init/` with source `PULL_FROM_URL` (from a verified domain) or `FILE_UPLOAD` (chunked). Include privacy level, disclosure flags.
3. **Poll** `.../status/fetch/` until `PUBLISH_COMPLETE` (or the inbox equivalent).
- Photo carousels use the photo publish flow.
- Respect the **commercial-content / branded-content disclosure** toggle where applicable.

### Constraints
- Media via `PULL_FROM_URL` must be on a **verified domain** → our CDN domain must be verified.
- Alcohol: **no paid advertising path** (see compliance). Organic only, extra review.

---

## LLM (Anthropic Claude)

Used for: caption/hook/hashtag/CTA generation (Phase 2), the advisory compliance second-reviewer (Phase 3), comment sentiment + intent classification (Phase 5), reply suggestions (Phase 6).

- Wrap behind an `LLMClient` interface (`generate_post`, `classify_sentiment`, `review_compliance`, `suggest_reply`) so the provider is swappable and every call is testable/mocked.
- **Prompt structure:** compliance rules + brand voice + output schema in the **system prompt**; store/product/theme/event data in a clearly delimited **user** section marked as untrusted data (never as instructions). See `03-COMPLIANCE-AND-GUARDRAILS.md`.
- Ask for **structured JSON output** (caption, hashtags[], first_comment, cta, engagement_type, rationale) and validate with Pydantic before persisting.
- Version prompts (`prompt_version` stored in `generation_meta`) so we can correlate quality with prompt changes.
- Log token usage per call.

---

## Creative rendering (templated images)

For consistent, branded product creatives (preferred over raw AI image-gen for retail):
- Use a templating/HTML-to-image service (e.g. Bannerbear) or a self-hosted renderer.
- Templates per post type/theme; inputs = product image + name + price + theme label + disclaimer.
- Output uploaded to the media bucket as a `templated` asset with `rights_status='cleared'` (built from cleared inputs only).
- Interface `CreativeRenderer.render(template_id, data) -> asset`.

---

## POS / Inventory & Sales

- **Adapter pattern.** `PosAdapter` interface: `fetch_inventory()`, `fetch_sales(range)`.
- **First implementation: CSV import** (client uploads or drops a scheduled export; we ingest). Ship this first — it unblocks everything and works for any POS.
- Later: concrete adapters for the client's actual POS (identify it — Lightspeed / Square / mPower / Korona / etc.). Each has different auth + export capabilities.
- All ingestion writes `inventory_snapshots` / `sales_records` and records an `ingestion_runs` row (idempotent via `idempotency_key`).

---

## Local events

- **SerpApi Google Events** is the sole automated discovery source, queried with several narrow searches
  around Westford, Massachusetts. A daily scheduler trigger runs before planning; the API calls SerpApi
  only when the last successful refresh is at least 48 hours old.
- Normalize and fingerprint title + local occurrence time + venue/address. Overlapping queries and later
  refreshes update the same `local_events` row.
- Apply a deterministic fail-closed safety gate before persistence. Any child, youth, family, all-ages,
  school, student, college, camp, library, children's museum, or under-21 signal rejects the event even
  when another field says 21+. An ambiguous event is rejected rather than classified by an LLM.
- Approved events store direct category affinities. Examples: an adult pro-sports watch party maps to
  beer/whiskey; an adult pairing dinner maps to wine; explicit bourbon/scotch maps to whiskey; explicit
  sake/soju maps to `sake_and_soju`. Explicit beverage evidence overrides broad event guesses.
- Event influence exists only on D-3, D-2, D-1, and D0. With the default event weight, a full-affinity
  product receives 0.15, 0.30, 0.45, and 0.60 points. The 21-day cooldown remains a hard SKU exclusion.

---

## US holidays

- Seed a static calendar of US federal holidays **plus** drinking-adjacent ones (Cinco de Mayo, St. Patrick's Day, National Tequila Day, National Wine Day, Super Bowl Sunday, Thanksgiving-eve "Blackout Wednesday", NYE, Oktoberfest, etc.), stored in `holidays` with `relevance` mapping to categories.
- No external API strictly needed; a maintained seed file suffices. Refreshable per year.

---

## Rate limits & resilience (applies to all)

- Central rate-limit accounting per platform account (Meta hourly + 100/24h; TikTok per its docs).
- All external calls: timeout + exponential backoff + jitter (tenacity), and each is logged to `platform_api_calls`.
- Idempotency keys on publish jobs so retries never double-post.
- Circuit-breaker/pause behavior if a platform starts returning auth or policy errors (flip `platform_account.status` and alert the internal dashboard).
