# PROGRESS

Phase status tracker. See `pourcast-docs/liquorly-docs/phases/` for the phase definitions and their
acceptance criteria.

## Phase 0 — Foundation

Status: **CODE COMPLETE — awaiting cloud provisioning**
Notes: Monorepo, FastAPI backend (health / `/me` / OIDC worker), core tables + Alembic migration + seed,
envelope-encryption primitive, two Next.js apps with database-backed sign-in, shared `ui` + `api-client`
packages, Terraform for
the full GCP stack (Cloud Run, Cloud SQL Postgres 16, GCS + Cloud CDN, Cloud Tasks x3, Cloud Scheduler,
Secret Manager, Artifact Registry, service accounts), GitHub Actions CI + Cloud Run deploy.

Acceptance criteria — code items verified locally, cloud items pending a GCP project + Vercel org:

- [x] Backend + Postgres run locally; `GET /healthz` and `/readyz` return 200 — _verified against a
      native PostgreSQL 17 install rather than `docker compose`; the dev machine cannot run Docker
      (virtualization disabled in firmware). The compose file itself is still unexecuted — run it once
      before relying on it._
- [x] Fresh DB migrates cleanly and the seed creates a demo org + admin user — _`alembic upgrade head`
      against Postgres 17 created all 7 core tables; the seed created the org, its settings, a `dev_admin`
      and a `client_admin`, and a second run left the counts unchanged (1 org / 2 users / 1 settings)._
- [x] Unauthenticated `/me` is rejected; authenticated `/me` returns the principal with role + org —
      _no token → 401 `unauthorized`; unknown subject → 403 `user_not_provisioned`; both seeded accounts
      return their own role and organization_
- [ ] Both frontends deploy to Vercel, log a user in, and render the `/me` result — _needs client Vercel org;
      no identity provider needed since auth moved into the database (2026-08-10, see DECISIONS.md)_
- [ ] Backend deploys to Cloud Run (staging) and is reachable by the frontends — _needs client GCP project_
- [ ] Cloud Scheduler → `/workers/demo` succeeds and is visible in logs — _needs `terraform apply`_
- [x] No secret is committed; all secrets resolve from Secret Manager / env
- [ ] `terraform apply` stands up the GCP resources in a fresh project — _needs client GCP project;
      `terraform validate` against the real google provider schema and `terraform fmt -check` both pass_
- [x] `HANDOVER.md` exists with the account inventory + access-removal checklist started
- [x] CI runs lint + type-check + tests and passes — _verified by running every CI step locally: ruff,
      ruff format, mypy (33 files), pytest (39 passed), prettier, eslint, `tsc --noEmit`, both Next
      builds, `terraform fmt -check` and `terraform validate`_

Remaining work is listed in `HANDOVER.md` § "Stand up from scratch" — it is provisioning, not code.

## Phase 1 — Data Foundation

Status: **CODE COMPLETE**
Notes: Catalogue with computed margin and stock/sales signals; `PosAdapter` interface with a working
CSV adapter and stubs for Lightspeed/Square/Korona; idempotent, auditable ingestion with row-level
errors; derived metrics (latest stock, velocity, mover class, stock bands, days of cover) exposed as
the service functions Phase 2 will reuse; day-of-week themes; a rule-generated holiday calendar with
relevance mappings; Ticketmaster events with a daily Cloud Scheduler refresh; media asset library with
the cleared-rights publishing gate. Five new operator screens.

- [x] Uploading a sample inventory CSV creates `inventory_snapshots` and an `ingestion_runs` row;
      re-uploading the same file does not duplicate data
- [x] Uploading a sample sales CSV creates `sales_records`; velocity/fast-slow helpers return sane values
- [x] Product list filters and search work and show margin, latest stock, recent sales
- [x] Themes are seeded and editable; changes persist per org
- [x] Upcoming holidays and local events are queryable for the org's city; the refresh job dedupes —
      _dedupe and org-scoped querying are covered by tests against a fake provider; the live
      Ticketmaster call needs the client's API key_
- [x] An image can be uploaded, lands in storage, gets an `assets` row with a working public URL and a
      rights status — _verified against the local storage backend; GCS needs the bucket from Phase 0_
- [x] The publishable-asset helper rejects `unverified`/`scraped` and accepts `cleared`
- [x] All internal dashboard screens render real data for the demo org

Tests: 99 passing. The Phase 2 scoring engine consumes `app/modules/ingestion/metrics.py` and
`app/modules/assets/service.publishable_assets`.

## Phase 2 — Decision & Generation

Status: **CODE COMPLETE**
Notes: Pure-function scoring engine with client-tunable weights, cooldown, and per-signal explanations;
`decision_runs` recording the shortlist and a plain-English rationale; `LLMClient` behind an interface
(OpenAI + deterministic fake) with strict schema validation; prompt construction with the untrusted
data fenced away from the system prompt; asset selection preferring official brand media and flagging
`needs_manual_asset` when nothing is cleared; `POST /post-drafts/generate` and the daily
`/workers/plan-day` job.

- [x] `score_products` returns a deterministic ranked list; changing weights changes ranking predictably
- [x] The daily job produces a `post_draft` + a `decision_runs` row with a readable rationale
- [x] Drafts have caption, hashtags, engagement type, and a cleared asset **or** `needs_manual_asset`
- [x] Generated copy contains the age/responsibility line and required hashtags
- [x] LLM output is validated; malformed responses are handled with no half-saved draft
- [x] Saturday drafts default to an interactive engagement type; theme focus-category biases selection
- [x] The product cooldown prevents the same product being featured on consecutive runs
- [x] Generation is fully mockable — no test makes a real LLM call

Tests: 144 passing. Migration 0003 applied, reversed, and re-applied on Postgres 17.

## Phase 3 — Internal Dashboard & Approval Queue

Status: **CODE COMPLETE**
Notes: Deterministic compliance checker with client-tunable term lists, whole-word matching, and
advisory-vs-blocking findings; the gate enforced server-side in `approvals/service.approve`; append-only
`approvals` rows plus a complete `audit_log`; inline edit and regenerate-with-feedback, both re-running
compliance; the optional client-approval second stage; prompt-a-campaign; schedule _intent_ that
publishes nothing. UI: approval queue with per-platform previews (Instagram/Facebook/TikTok truncation
shown as the audience sees it), compliance panel naming the exact matched terms, caption editor,
regenerate box, campaigns screen, audit log.

- [x] A draft with prohibited wording is flagged `failed` and cannot be approved via the API or UI
- [x] Adding the required responsibility line flips the check to pass; approval then succeeds
- [x] Editing a caption re-runs compliance automatically
- [x] Regenerate-with-feedback returns revised copy influenced by the feedback and re-checks
- [x] A `needs_manual_asset` draft cannot be approved until a cleared asset is attached
- [x] Every approve/reject/edit/schedule writes an `audit_log` row with actor and timestamp
- [x] `client_approval_required=true` routes dev approval to `pending_client_review`; a `client_admin`
      can then approve, and a dev cannot
- [x] Prompt-a-campaign produces multiple linked drafts from one free-text prompt
- [x] Per-platform previews render IG vs TikTok caption truncation accurately
- [x] The approve endpoint enforces the gate server-side — verified by a test that calls it over HTTP

Tests: 195 passing. Migration 0004 applied, reversed, and re-applied on Postgres 17.

## Phase 4 — Publishing

Status: **CODE COMPLETE — needs the client's platform accounts to go live**
Notes: `publish_jobs` (one per platform, unique on the idempotency key) and `media_uploads`; Meta client
covering the full container model for single image, carousel (with child reuse on retry), Reels with
transcode polling, Stories, and Facebook Page posts; TikTok client with creator-info query, inbox upload
as the default and direct post behind a per-account capability flag; local rate-limit accounting; a
circuit breaker that pauses an account after repeated auth failures; token health checks; dispatch and
token-refresh workers with Cloud Scheduler jobs; publishing UI with the per-account go-live switch.

Every account defaults to **dry run**: the entire flow executes and the final publish call is skipped.
Going live is a deliberate per-account switch.

- [x] An approved draft with a schedule intent produces the correct `publish_jobs`, one per platform
- [ ] Against platform sandbox accounts: image, carousel, and Reel each publish and store
      `external_post_id` + `permalink` — _needs the client's Meta app and test accounts_
- [ ] TikTok inbox-upload works end to end — _needs the client's TikTok app_
- [x] Direct post is gated behind the capability flag and only attempted when enabled
- [x] Re-running a publish job does **not** create a duplicate post
- [x] Failures retry; terminal failures show in the dashboard with the error
- [x] Token refresh flips account status when a token breaks
- [x] The publish worker refuses a draft that is not approved and compliant — re-checked at send time
- [x] Rate-limit accounting declines locally before Meta's ceiling is reached

Tests: 222 passing, all against fakes — no test contacts a real platform. Migration 0005 applied,
reversed, and re-applied on Postgres 17.

The two unchecked items are live-account verification, not code: they need the client's Meta Developer
App, Business verification, and TikTok app, which `HANDOVER.md` tracks.

## Phase 5 — Analytics, Sentiment & Client Dashboard

Status: **CODE COMPLETE — live figures need published posts**
Notes: `post_insights` as an append-only time series collected at 1h/24h/7d offsets; daily
`follower_snapshots`; comment collection deduped on the platform's own id; LLM sentiment and intent
classification with a randomised fence around untrusted comment text; promo codes with an idempotent
redemption import; a short-link redirector that stores no visitor identity; a correlation engine that
carries its own caveats and caps confidence at "moderate"; overview, engagement, and theme rollups.
Client dashboard: overview, engagement table, comment intelligence with a needs-reply filter, and a
sales-impact page that leads with how the measurement works.

- [ ] After a post publishes, the collector populates `post_insights` at the scheduled intervals —
      _the offset logic and append-only behaviour are tested against a fake source; live collection
      needs the client's Meta app_
- [x] Comments get a sentiment and intent; questions and complaints are flagged `needs_reply`
- [x] A promo code matches redemptions from an import into `promo_redemptions`, idempotently
- [x] The link redirector logs a `link_clicks` row and forwards correctly
- [x] The correlation view shows sales versus baseline, labelled as correlation, with no overclaiming
- [x] The client dashboard renders overview, engagement, comment intelligence, and attribution, and is
      role-gated to `client_*`
- [x] Comment text cannot influence the classifier's instructions — including a forged closing marker

Tests: 252 passing. Migration 0006 applied, reversed, and re-applied on Postgres 17.

## Phase 6 — Engagement Loop & Optimization

Status: **CODE COMPLETE — the loop needs measured posts to learn from**
Notes: `performance_rollups` aggregated by theme, post type, engagement type, posting hour, and product
category, each row carrying its sample size; `scoring_adjustments` derived from those rollups — bounded
to ±15%, damped to half the observed lift, each carrying the sentence that justifies it and an off
switch; the product-category factor applied in the scoring engine _after_ every hard exclusion; learned
post-type and mechanic preference slotted below the client's theme config and above our own weekday
guesses; `prompt_refinements` versioned from what reviewers actually edit, with the
approval-without-edits rate tracked per week; comment reply assistance — suggested, compliance-checked,
human-approved, audited, and dry-run by default like publishing. Internal "Insights & learning" and
"Replies" screens; client "What's working" screen.

- [x] For a `needs_reply` comment, a compliant suggested reply is generated and can only be sent after
      human approval; the send is audited and marks `replied=true`
- [x] Suggested replies pass through the compliance checker — at suggestion time _and_ again on the
      exact text being sent
- [x] `performance_rollups` populate and correctly rank themes, post types, and times with sample sizes
- [x] Scoring adjustments derived from rollups are visible, explainable, and overridable — and never
      bypass compliance or the product cooldown (asserted directly by test)
- [x] Generation prompt refinements are versioned; the approval-without-edits rate is tracked over time
- [x] Both dashboards surface a clear "what's working" summary, and say nothing rather than inventing a
      trend from too few posts
- [x] Comment text cannot inject instructions into reply generation — including a forged closing marker

A/B experimentation (task 11) is deliberately **not** built. It was optional in the brief "if volume
allows", and one store posting roughly daily cannot fill two arms of an experiment to significance in any
useful time — the rollups plus the ±15% adjustment loop is the honest version of the same idea at this
volume. See DECISIONS.md.

Tests: 327 passing. Migration 0007 applied, reversed, and re-applied on Postgres 17.

The learning loop starts empty and says so: with no measured posts there are no rollups, no adjustments,
and no guidance, and the scoring engine runs on its configured weights alone. That is the correct
behaviour on day one, not a gap.
