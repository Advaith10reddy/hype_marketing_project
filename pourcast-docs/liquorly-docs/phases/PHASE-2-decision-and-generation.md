# Phase 2 — Decision Engine & Content Generation

> **Prereq reading:** all context files, especially `03-COMPLIANCE-AND-GUARDRAILS.md` and `04-EXTERNAL-INTEGRATIONS.md` (LLM, creative rendering).
> **Depends on:** Phase 1.
> **Goal:** turn the raw data into **draft posts**. Two engines: (a) a **decision engine** that picks what to promote on a given day, and (b) a **content generator** that writes the caption/hashtags/CTA and attaches an asset — all compliance-aware. Output is `post_drafts`; nothing is approved or published yet.

## Objective

Given a target date and org, the system should: score the catalog, pick a product (respecting the day's theme, holidays, events), decide a post type + engagement type, generate compliant copy, select a cleared asset (or flag `needs_manual_asset`), and persist a `post_draft` with a human-readable rationale. This runs both on a **daily cron** (auto drafts) and on demand.

## Deliverables

1. Bottle/product scoring engine with configurable weights.
2. Daily "plan the day" job that produces one (or a few) auto draft(s).
3. LLM content generator producing structured, compliant post copy.
4. Asset selection with the "needs manual image" fallback.
5. Templated creative rendering hook (optional path for branded images).
6. `post_drafts` + `decision_runs` populated with rationale and generation metadata.
7. A "generate a draft now" endpoint for testing (used heavily before Phase 3 UI exists).

## Tasks

### Decision engine (`modules/decisioning`)
1. Define scoring inputs per product for a target date: margin, stock level (favor overstock/high-stock), sales velocity (configurable — surface both slow-movers to push and fast-movers to ride), seasonality/holiday relevance, local-event relevance, theme focus-category match, recency (avoid featuring the same product too often).
2. `score_products(org, date) -> ranked candidates` using weights from `org_settings.scoring_weights` (sensible defaults; fully configurable). Pure, unit-testable function.
3. Selection strategy: pick the top candidate that fits the day's theme; apply a **cooldown** so the same product isn't featured repeatedly; support producing N drafts/day if configured.
4. Persist a `decision_runs` row with the candidate list, chosen product, and a plain-English rationale ("High margin (42%), overstocked (120 units), matches Tequila Tuesday, Cinco de Mayo in 5 days").
5. Decide `post_type` and `engagement_type` from theme defaults + rules (e.g. Saturday → `carousel` + `guess_price`). Keep this rule set config-driven.

### Content generator (`modules/generation`)
6. `LLMClient.generate_post(context) -> structured draft` behind the interface from `04`. Context = product, theme, holiday/event, brand voice, desired post/engagement type.
7. **Prompt construction (critical):** compliance rules + brand voice + strict output JSON schema in the **system prompt**; product/theme/event data in a delimited, clearly-untrusted **user** section (never as instructions). Version the prompt (`prompt_version`).
8. Structured output: `{ caption, hook, hashtags[], first_comment, cta, engagement_type, rationale }`. Validate with Pydantic; reject/repair malformed output.
9. Engagement variants: implement copy patterns for `caption_poll`, `guess_price`, `choose_this`, `quiz` (all caption-based, per the interactive-post constraint in `00`).
10. Per-platform adaptation: same core message, platform-appropriate length/format (IG caption vs TikTok caption). Produce platform-tailored variants where needed.
11. Insert required compliance strings (age/responsibility line, required hashtags) from `org_settings` if the model omits them — but still run them through the Phase-3 checker (belt and suspenders).
12. Log tokens + model + prompt_version to `generation_meta`.

### Asset selection (`modules/generation` + `modules/assets`)
13. Given the selected product + post type, pick the best **cleared** asset(s): official brand > client shot > templated. Order assets for carousels.
14. If no cleared asset exists → set `needs_manual_asset=true` and still create the draft (so a human can supply an image in Phase 3).
15. **Templated creative path (optional but recommended):** call `CreativeRenderer.render(template, {product image, name, price, theme, disclaimer})` → produce a `templated` asset (`rights_status='cleared'`, built only from cleared inputs) → attach it.

### Orchestration
16. `create_auto_draft(org, date)`: decision → post/engagement type → generation → asset selection → persist `post_draft` (`origin='auto'`, `status='draft'`, `compliance_status='unchecked'`).
17. Daily Cloud Scheduler job → enqueue a `generate` task per org that runs `create_auto_draft` for the upcoming target date(s).
18. On-demand endpoint `POST /post-drafts/generate` for manual/testing generation.

## API endpoints (this phase)
- `POST /post-drafts/generate` (body: target_date, optional product_id/theme override)
- `GET /post-drafts` (list, filter by status/date)
- `GET /post-drafts/{id}`
- `GET /decision-runs`, `GET /decision-runs/{id}`
- Worker: `POST /workers/plan-day`

## Env vars introduced
- `LLM_API_KEY` (now real), `LLM_MODEL`, `CREATIVE_RENDERER_API_KEY` (if using Bannerbear-style service).

## Acceptance criteria
- [ ] `score_products` returns a deterministic ranked list for a fixed dataset+weights (covered by unit tests); changing weights changes ranking predictably.
- [ ] The daily job produces a `post_draft` + a `decision_runs` row with a readable rationale for the demo org.
- [ ] Generated drafts have a caption, hashtags, engagement type, and a cleared asset **or** `needs_manual_asset=true`.
- [ ] Generated copy contains the age/responsibility line and required hashtags (verified before Phase 3 exists).
- [ ] LLM output is validated against the schema; malformed responses are handled gracefully (no crash, no half-saved draft).
- [ ] Saturday drafts default to an interactive engagement type; theme focus-category biases product selection.
- [ ] The product cooldown prevents the same product being auto-featured on consecutive runs.
- [ ] Generation is fully mockable in tests (no real LLM calls in CI).

## Out of scope
- The approval UI + compliance blocking gate (Phase 3 — here `compliance_status` stays `unchecked`).
- Publishing (Phase 4).

## Gotchas
- **Never let fetched/untrusted text act as instructions** to the LLM (prompt injection) — see `03`. Compliance rules live in the system prompt only.
- The scoring engine is high-value, high-risk logic — write thorough unit tests with fixed fixtures.
- Keep decision + generation **separable**: a human should be able to override the product/theme and just run generation (needed for prompt-a-campaign in Phase 3).
- Don't publish templated assets built from `unverified` inputs — the whole creative must be `cleared`.
