# 02 — Data Model

> The authoritative schema. Tables are grouped by the phase that introduces them, but define the schema coherently — later phases extend earlier tables via migrations. All IDs are UUIDs. All tables carry `created_at`, `updated_at` (UTC). Every tenant-scoped table carries `organization_id` (FK → `organizations`) and is always queried with an org filter.

Conventions: `snake_case` columns, plural table names, enums stored as Postgres enums or `text` + check constraint (pick one, be consistent).

---

## Phase 0 / Core

### organizations
The tenant (one store).
- `id`
- `name`
- `legal_name`
- `timezone` (e.g. `America/Chicago` — drives posting windows & "day of week")
- `city`, `state`, `country` (for local events + holidays)
- `status` (`active` | `paused`)

### users
People who log in (both our devs and client staff).
- `id`
- `organization_id` (nullable for our internal super-admins who span orgs)
- `email`
- `role` (`dev_admin` | `dev_reviewer` | `client_admin` | `client_viewer`)
- `auth_provider_id` (subject from Clerk/Auth0/NextAuth)

### org_settings
Per-org configuration (one row per org, or key/value).
- `organization_id`
- `posting_windows` (JSON: preferred posting times per platform/day)
- `scoring_weights` (JSON: weights for the decision engine — see Phase 2)
- `compliance_strings` (JSON: age disclaimer text, responsibility line, required hashtags)
- `client_approval_required` (bool — enables the optional second approval step)
- `default_hashtags` (JSON array)

### platform_accounts
A connected social account.
- `id`
- `organization_id`
- `platform` (`instagram` | `facebook` | `tiktok`)
- `external_account_id` (IG user id / FB page id / TikTok open id)
- `handle`
- `status` (`connected` | `expired` | `error`)
- `meta` (JSON: linked page id, etc.)

### platform_credentials
Tokens for a platform account. **Encrypted at rest.**
- `id`
- `platform_account_id`
- `token_type` (`system_user` | `long_lived_user` | `page` | `tiktok_oauth`)
- `access_token_encrypted`
- `refresh_token_encrypted` (nullable)
- `expires_at` (nullable — null for system-user/non-expiring)
- `scopes` (JSON array)

### platform_api_calls
Audit of every external API call (debugging + rate-limit accounting).
- `id`, `organization_id`
- `platform`
- `endpoint`
- `request_summary` (JSON, redacted)
- `response_status`
- `latency_ms`
- `error_code` (nullable)

### audit_log
Human/system actions for the regulated-category paper trail.
- `id`, `organization_id`
- `actor_user_id` (nullable for system)
- `action` (`draft_approved` | `draft_rejected` | `draft_edited` | `post_published` | `campaign_created` | ...)
- `entity_type`, `entity_id`
- `detail` (JSON)

---

## Phase 1 / Data Foundation

### products
A SKU / bottle in inventory.
- `id`, `organization_id`
- `sku`
- `name`
- `category` — canonical marketing family (`wine`, `whiskey`, `brandy`, `tequila`, `mezcal`,
  `vodka`, `beer`, `cider`, `rum`, `gin`, `liqueur`, `sake_and_soju`, `ready_to_drink`,
  `vermouth`, `moonshine`; `non_alcoholic` and `unclassified` are retained but never auto-promoted)
- `subcategory` (nullable — e.g. "Cabernet Sauvignon", "Reposado")
- `brand`
- `region` (nullable — e.g. "Napa Valley")
- `abv` (nullable)
- `size_ml` (nullable)
- `cost` (numeric — what the store pays)
- `price` (numeric — retail)
- `margin` (computed: `price - cost`, and/or margin %)
- `active` (bool)
- `attributes` (JSON — tasting notes, awards, pairings, plus the verbatim POS
  `source_category_name`, `source_category_group_name`, and `marketing_eligible` classification)

### inventory_snapshots
Point-in-time stock levels (append-only; lets us see trends).
- `id`, `organization_id`, `product_id`
- `stock_on_hand`
- `captured_at`
- `source` (`pos_api` | `csv_import`)

### sales_records
Sales line items or daily aggregates per product.
- `id`, `organization_id`, `product_id`
- `period_start`, `period_end` (for aggregates) OR `sold_at` (for line items)
- `units_sold`
- `revenue`
- `source`

### ingestion_runs
Tracks each import (for observability + idempotency).
- `id`, `organization_id`
- `kind` (`inventory` | `sales`)
- `source` (`csv` | `pos_api`)
- `status` (`success` | `partial` | `failed`)
- `rows_processed`, `rows_failed`
- `error_detail` (JSON)
- `idempotency_key`

### holidays
Calendar of relevant holidays (seeded; US + drinking-adjacent).
- `id`, `organization_id` (nullable → global defaults, override per org)
- `name`
- `date` (or recurrence rule)
- `relevance` (JSON — categories it boosts, e.g. Cinco de Mayo → tequila)

### local_events
Safety-approved events in Westford (from SerpApi Google Events).
- `id`, `organization_id`
- `title`
- `starts_at`, `ends_at`
- `venue`, `distance_km`
- `category` (raw provider value), `relevance` (approved canonical category affinities)
- `source`, `external_id`, `fingerprint` (cross-query occurrence identity)
- `marketing_eligible`, `safety_status` (`approved` | `rejected` | `manual_review`), `active`
- `first_seen_at`, `last_seen_at`, `raw`

### themes
Day-of-week theme map (seeded, client-editable).
- `id`, `organization_id`
- `day_of_week` (0–6)
- `label` (e.g. "Tequila Tuesday")
- `focus_category` (nullable — biases product selection)
- `default_post_type` (nullable)
- `default_engagement_type` (nullable)

### assets
Image/video usable in posts.
- `id`, `organization_id`
- `product_id` (nullable — some assets are generic/lifestyle)
- `type` (`image` | `video`)
- `storage_url` (public CDN URL — what platforms pull)
- `thumbnail_url` (nullable)
- `source` (`official_brand` | `client_shot` | `scraped` | `ai_generated` | `templated`)
- `rights_status` (`cleared` | `unverified` | `internal_only`)  ← only `cleared` may be published
- `width`, `height`, `duration_s` (nullable)
- `tags` (JSON)

---

## Phase 2 / Decision & Generation

### post_drafts
The central object. An AI-generated (or human-prompted) post awaiting approval.
- `id`, `organization_id`
- `campaign_id` (nullable FK → campaigns)
- `origin` (`auto` | `prompted`)  ← auto = daily engine; prompted = prompt-a-campaign
- `theme_id` (nullable)
- `target_date` (the day it's meant for)
- `product_id` (nullable — primary product featured)
- `post_type` (`single_image` | `carousel` | `reel` | `video` | `story`)
- `engagement_type` (`none` | `caption_poll` | `guess_price` | `choose_this` | `quiz`)
- `caption`
- `hashtags` (JSON array)
- `first_comment` (nullable — where hashtags often go)
- `cta` (nullable — promo code / link)
- `target_platforms` (JSON array: any of instagram/facebook/tiktok)
- `asset_ids` (JSON array → assets; ordered for carousels)
- `needs_manual_asset` (bool — true if no cleared asset was found)
- `generation_meta` (JSON — model, prompt version, scoring rationale, tokens)
- `status` (`draft` | `pending_dev_review` | `pending_client_review` | `approved` | `rejected` | `scheduled` | `published` | `failed`)
- `compliance_status` (`unchecked` | `passed` | `failed`)
- `compliance_report` (JSON — per-rule results; see Phase 3)

### decision_runs
A record of the daily "plan the day" engine run.
- `id`, `organization_id`
- `run_date`
- `candidates` (JSON — scored product shortlist + signals used)
- `selected_product_id`
- `rationale` (human-readable why-this-bottle explanation)
- `status`

---

## Phase 3 / Approvals

### approvals
Approval actions on a draft (append-only; supports multi-step dev→client).
- `id`, `organization_id`, `post_draft_id`
- `stage` (`dev` | `client`)
- `actor_user_id`
- `decision` (`approved` | `rejected` | `changes_requested`)
- `feedback` (nullable — free text; when the user asks for regeneration, this feeds the prompt)
- `edited_fields` (JSON — snapshot of what the human changed)

### campaigns
A group of related drafts (holiday series, prompt-a-campaign output).
- `id`, `organization_id`
- `name`
- `origin` (`prompted` | `holiday_auto` | `event_auto`)
- `prompt_text` (nullable — the original free-text prompt)
- `starts_on`, `ends_on`
- `status` (`draft` | `active` | `completed` | `cancelled`)

---

## Phase 4 / Publishing

### publish_jobs
One unit of publishing work: one approved draft → one platform.
- `id`, `organization_id`, `post_draft_id`
- `platform`
- `platform_account_id`
- `scheduled_for` (UTC)
- `status` (`queued` | `processing` | `container_created` | `published` | `failed` | `cancelled`)
- `external_container_id` (nullable — IG/TikTok container id during the multi-step flow)
- `external_post_id` (nullable — the live post/media id once published)
- `permalink` (nullable)
- `attempts`
- `last_error` (JSON)
- `idempotency_key`

### media_uploads
Tracks assets pushed to CDN for a specific publish (URL that platforms pull).
- `id`, `organization_id`, `asset_id`, `publish_job_id`
- `cdn_url`
- `expires_at` (nullable)

---

## Phase 5 / Analytics & Attribution

### post_insights
Metrics collected back per published post per platform.
- `id`, `organization_id`, `post_draft_id`, `platform`
- `external_post_id`
- `captured_at`
- `reach`, `impressions`, `likes`, `comments_count`, `shares`, `saves`, `video_views`
- `raw` (JSON — full platform payload)

### comments
Comments pulled from published posts.
- `id`, `organization_id`, `post_draft_id`, `platform`
- `external_comment_id`
- `author_handle` (store hashed/limited PII per platform policy)
- `text`
- `posted_at`
- `sentiment` (`positive` | `neutral` | `negative` | nullable until analyzed)
- `intent` (`question_price` | `question_stock` | `praise` | `complaint` | `other` | nullable)
- `needs_reply` (bool)
- `replied` (bool)

### promo_codes
Codes tied to posts/campaigns for attribution.
- `id`, `organization_id`
- `code`
- `post_draft_id` (nullable) / `campaign_id` (nullable)
- `discount` (JSON)
- `valid_from`, `valid_to`

### promo_redemptions
Redemptions (from POS/sales data matched to a code).
- `id`, `organization_id`, `promo_code_id`
- `redeemed_at`
- `order_ref`
- `revenue`

### link_clicks
Link-in-bio / UTM click tracking.
- `id`, `organization_id`
- `post_draft_id` (nullable), `campaign_id` (nullable)
- `utm` (JSON)
- `clicked_at`

### follower_snapshots
Follower counts over time per account.
- `id`, `organization_id`, `platform_account_id`
- `followers`
- `captured_at`

---

## Phase 6 / Optimization

### performance_rollups
Aggregated performance by theme / post_type / posting_time (feeds the scoring engine).
- `id`, `organization_id`
- `dimension` (`theme` | `post_type` | `engagement_type` | `posting_hour` | `product_category`)
- `dimension_value`
- `window_start`, `window_end`
- `avg_engagement_rate`, `avg_reach`, `sample_size`

### generation_feedback
Structured learning signal from human edits/rejections (improves prompts).
- `id`, `organization_id`, `post_draft_id`
- `signal` (`edited_caption` | `rejected_tone` | `rejected_compliance` | `approved_asis` | ...)
- `before`, `after` (nullable)
- `notes`

---

## Relationship summary

```
organizations 1─┬─* users
                ├─* platform_accounts 1─* platform_credentials
                ├─* products 1─┬─* inventory_snapshots
                │              ├─* sales_records
                │              └─* assets
                ├─* themes / holidays / local_events
                ├─* campaigns 1─* post_drafts
                └─* post_drafts 1─┬─* approvals
                                  ├─* publish_jobs 1─* media_uploads
                                  ├─* post_insights
                                  └─* comments
```

## Migration discipline

- One Alembic migration per schema change; never edit an applied migration.
- Seed data (themes, holidays, compliance strings) shipped as idempotent seed scripts, not migrations.
- Backfill scripts for `margin` and any computed columns run as separate, logged jobs.
