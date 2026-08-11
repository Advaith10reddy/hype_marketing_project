# DECISIONS

Every choice not already fixed by `docs/` gets one line here with a rationale. Newest last.

Format: `YYYY-MM-DD — [Phase N] Decision — rationale.`

## Phase 0 — Foundation

- **2026-08-05 — [Phase 0] Docs live at `pourcast-docs/liquorly-docs/`, not `docs/`.** The architecture doc
  specifies `docs/`; the folder was delivered at `pourcast-docs/liquorly-docs/` and is left in place so the
  client's original source-of-truth path is preserved and not duplicated. Every reference to `docs/` in the
  documentation means that folder.
- **2026-08-05 — [Phase 0] Auth provider: Clerk.** _Superseded 2026-08-10 — see below._
  `01-ARCHITECTURE.md` allows Clerk / Auth0 / NextAuth. Clerk was chosen because it publishes a standard
  JWKS endpoint (so the FastAPI backend verifies tokens with no vendor SDK on the server), supports custom
  session claims for our four roles, and is billable to the client's own account.
- **2026-08-10 — [Phase 0] Clerk removed; authentication is database-backed.** `01-ARCHITECTURE.md` lists
  three hosted providers, so this is a deviation and is recorded here. Email/password is checked against the
  `users` table (`POST /auth/login`), and the API signs its own short-lived access token
  (HS256, `AUTH_TOKEN_SECRET` from Secret Manager) instead of verifying a third party's JWKS. Rationale:
  it removes an account the client would otherwise have to own, pay for, and be handed over
  (`05-OWNERSHIP-AND-HANDOVER.md`), and it removes a runtime dependency on a third party being reachable
  before anyone can sign in.

  What did **not** change is the property that matters: the token names a user, and role plus organization
  are still re-read from the database on every request, so a role change or deactivation takes effect on the
  next call rather than at the next token expiry. Passwords are Argon2id (`argon2-cffi`) in
  `users.password_hash`; accounts are still provisioned by an administrator, never self-registered.

  The trade accepted: no MFA, no password-reset email flow, no social login — none of which existed in the
  Clerk configuration either. Sessions are stateless, so the revocation lever is rotating
  `AUTH_TOKEN_SECRET`, which signs everyone out at once. If per-user revocation is ever needed, the hook is
  a `token_version` column mixed into the claims (noted in `core/tokens.py`).

- **2026-08-05 — [Phase 0] Backend language confirmed: Python 3.12 + FastAPI.** No deviation from the
  documented default. Dependency manager is **uv** (allowed alternative to poetry) for fast, lockfile-based
  reproducible installs in CI and Docker.
- **2026-08-05 — [Phase 0] Cloud SQL connectivity via the Cloud Run built-in Unix socket** (`/cloudsql/...`)
  rather than the Python connector library. It is the Auth-Proxy path Google manages for us, needs no extra
  runtime dependency, and is one Terraform attribute to reproduce on handover. Local dev and CI use a plain
  TCP `DATABASE_URL`.
- **2026-08-05 — [Phase 0] Postgres native enums** for all enumerated columns (`02-DATA-MODEL.md` allows
  enums or text+check; picking one). Additions are done with explicit `ALTER TYPE ... ADD VALUE` migrations.
- **2026-08-05 — [Phase 0] Envelope encryption for tokens: AES-256-GCM DEK per record, wrapped by a KEK**
  held in Secret Manager (`ENCRYPTION_KEY`). Exposed as a SQLAlchemy `EncryptedText` column type so
  Phase 4 stores plaintext and the column is ciphertext at rest. KEK rotation is supported by the versioned
  `v1.` prefix on every ciphertext.
- **2026-08-05 — [Phase 0] Local auth bypass (`AUTH_DEV_BYPASS`) is honoured only when `ENV=local`.**
  It lets `docker compose up` and the test suite exercise the full principal-resolution path with a plain
  `curl` and no password. Retained after the move to database auth for exactly that reason. The setting is
  hard-blocked at startup for any other environment, and the dashboards no longer use it at all — they sign
  in with a password like a real user.
- **2026-08-05 — [Phase 0] Tests run against SQLite (aiosqlite) with `create_all`,** while migrations and all
  real environments run Postgres 16. Column types were chosen to be dialect-portable (`sa.Uuid`,
  `JSON`-with-`JSONB`-variant) so the suite needs no Docker daemon. Ingestion/publishing integration tests
  that need Postgres semantics (Phase 1+) will run against the compose Postgres in CI.
- **2026-08-05 — [Phase 0] Root `package.json` declares both `workspaces` (npm) and `pnpm-workspace.yaml`.**
  pnpm remains the documented package manager; the npm field is a no-cost fallback for machines without
  corepack.
- **2026-08-05 — [Phase 0] Two small schema additions beyond `02-DATA-MODEL.md`.** `users.is_active`
  (the handover checklist calls for deactivating agency accounts, and deleting rows would break the
  `audit_log` actor references) and `users.display_name` (so the dashboards can show a name rather than
  an email). Both are nullable/defaulted and additive.
- **2026-08-05 — [Phase 0] `platform_api_calls.platform` uses a wider `external_service` enum**
  (`instagram|facebook|tiktok|llm|events|pos|renderer`) than the social-only `platform` enum.
  `01-ARCHITECTURE.md` requires _every_ external call to be logged there, and the LLM, events, POS, and
  renderer providers are external calls. The column keeps its documented name.
- **2026-08-05 — [Phase 0] `audit_log.action` is a Postgres enum extended per phase** via
  `ALTER TYPE ... ADD VALUE` migrations, rather than free text. The audit log is the regulated-category
  evidence trail; a typo'd action string would silently fragment it.
- **2026-08-05 — [Phase 0] Terraform generates the DB password and the token KEK,** so both live in
  Terraform state. The alternative (a human adds them before the first apply) deadlocks the
  stand-up-from-scratch test that `05-OWNERSHIP-AND-HANDOVER.md` requires. Consequences are handled in
  `HANDOVER.md`: the state bucket is private and both values are rotated on exit. Third-party keys are
  _not_ generated — Terraform only creates their empty Secret Manager containers.
- **2026-08-05 — [Phase 0] The Cloud Run service allows unauthenticated invocation.** Browsers call it
  directly, so Cloud Run IAM cannot be the gate; every request is authenticated in-app by JWT, and
  `/workers/*` additionally requires a Google OIDC token belonging to the worker service account.
- **2026-08-05 — [Phase 0] Prettier ignores `pourcast-docs/`.** The client's specification stays
  byte-for-byte as delivered; reformatting a source-of-truth document is not our call.
- **2026-08-05 — [Phase 0] `E501` is disabled in ruff.** `ruff format` enforces code width and
  deliberately leaves prose alone; keeping both would mean hand-wrapping every docstring.
- **2026-08-05 — [Phase 0] One Terraform root module parameterised by `env`,** with `staging.tfvars` /
  `production.tfvars` and separate GCS state prefixes, instead of duplicated per-env directories. Fewer
  places for the two environments to drift, which matters for the "stand up in a fresh project" handover test.

## Phase 1 — Data Foundation

- **2026-08-05 — [Phase 1] LLM provider will be OpenAI, not Anthropic.** `01-ARCHITECTURE.md` names
  Anthropic Claude but explicitly requires the client to sit behind a swappable interface; the client
  has an OpenAI key. Phase 2 implements `LLMClient` with an OpenAI provider plus a fake for tests, so
  switching back or sideways is config. **Open item:** the key must end up on the _client's_ billing
  account before production — an agency-owned key is exactly the lock-in `05-OWNERSHIP-AND-HANDOVER.md`
  rules out. Tracked in `HANDOVER.md`.
- **2026-08-05 — [Phase 1] `products.margin` is computed in Python, not stored.** `02-DATA-MODEL.md`
  allows either. A derived column would need a backfill job and can drift out of step with price
  changes; `price - cost` is cheap and cannot be stale.
- **2026-08-05 — [Phase 1] Ingestion idempotency keys are a SHA-256 of the file bytes.** Re-uploading
  the identical export is a no-op, while an export differing by a single unit is correctly treated as
  new data. The alternative (keying on filename or date) silently drops genuine updates.
- **2026-08-05 — [Phase 1] Sales rows upsert on (product, period_start, period_end).** Store exports
  routinely overlap at the boundaries, and double-counting a day would corrupt the velocity signal the
  Phase 2 scoring engine depends on.
- **2026-08-05 — [Phase 1] Signal filters (`stock_band`, `mover_class`) are applied in memory.** They
  are derived values, not columns. At one-store scale (a few thousand SKUs) loading and filtering is
  fine, and it keeps the definition of "overstocked" in exactly one place. Revisit if this ever serves
  a chain.
- **2026-08-05 — [Phase 1] Holidays are generated from rules, not a hard-coded date list.** Floating
  dates (fourth Thursday of November, last Monday of May) are computed per year, so re-seeding a new
  year is one call and nobody has to maintain a table of dates by hand.
- **2026-08-05 — [Phase 1] Eventbrite is a documented stub; Ticketmaster is the working provider.**
  Eventbrite withdrew public event _search_ from its API in 2020 — a key only reaches events the
  authenticated account owns. The class stays so the finding is recorded in code rather than
  rediscovered later.
- **2026-08-11 — [Events] SerpApi Google Events replaces Ticketmaster/Eventbrite for automated
  discovery.** Searches are scoped to Westford, Massachusetts and suppressed for 48 hours after a
  success. A deterministic fail-closed gate rejects child/youth/family/all-ages/school/college signals
  before persistence; only events with clear adult relevance and direct alcohol-category affinities can
  enter decisioning. Legacy provider rows remain for audit but are inactive.
- **2026-08-11 — [Events] Event campaigns use D-3/D-2/D-1/D0 slots and keep the 21-day SKU cooldown.**
  Default maximum event contributions are 0.15, 0.30, 0.45, and 0.60. The planner reserves capacity by
  creating D0 first and then D-1/D-2/D-3, skips an early slot instead of repeating a product, and never
  substitutes a category outside the event's approved affinity map. Future reservations also participate
  in the hard cooldown, so ordinary drafts cannot consume those SKUs.
- **2026-08-05 — [Phase 1] Media storage sits behind a `MediaStorage` interface** with a GCS
  implementation and a local-filesystem one. Local development needs no cloud credentials, and the
  GCS client is imported lazily so it is never required to run the test suite.
- **2026-08-05 — [Phase 1] Optional secrets are wired into Cloud Run behind a flag**
  (`events_api_key_available`). Cloud Run cannot start a revision referencing a secret with no
  versions, so referencing a placeholder would break every deploy until a human added the key.
- **2026-08-05 — [Phase 1] `ExternalService.EVENTS` calls are audited through `record_call`.** Every
  outbound call lands in `platform_api_calls` with latency and status, per `01-ARCHITECTURE.md` —
  including when it throws, which is the case most worth having a record of.
- **2026-08-05 — [Phase 1] `tzdata` is a runtime dependency.** `ZoneInfo` has no timezone database on
  Windows or in `python:*-slim`, so resolving the store's local weekday raised
  `ZoneInfoNotFoundError`. Caught by the Phase 2 tests; it would have broken the daily job on Cloud Run.

## Phase 2 — Decision Engine & Content Generation

- **2026-08-05 — [Phase 2] `campaigns` ships in the Phase 2 migration**, ahead of the rest of Phase 3,
  because `post_drafts.campaign_id` needs its foreign-key target to exist.
- **2026-08-05 — [Phase 2] Scoring is a pure function** (`decisioning/scoring.py`) taking products,
  signals, and a context; all I/O lives in `decisioning/service.py`. That is what makes the
  highest-risk logic in the system exhaustively testable without a database.
- **2026-08-05 — [Phase 2] Slow movers and fast movers are separately weighted.** Whether to push what
  is not selling or ride what is is a business decision, not ours, so both signals exist and the
  client dials the mix in `org_settings.scoring_weights`.
- **2026-08-05 — [Phase 2] Ties break on SKU.** Without it the daily post would depend on dictionary
  ordering, and two runs over the same data could disagree.
- **2026-08-05 — [Phase 2] `days_of_cover` is `None` when nothing is selling,** rather than infinity.
  Treating it as infinite would put dead stock at the top of every ranking.
- **2026-08-05 — [Phase 2] A themed day beats a higher score.** `top_matching_theme` prefers the best
  candidate in the theme's category, falling back to the best overall only if none qualifies —
  "Tequila Tuesday" is a promise to the audience, but an empty shelf should not mean no post.
- **2026-08-05 — [Phase 2] The LLM client uses httpx directly rather than the vendor SDK.** One HTTP
  style across every integration, full control of timeouts, retries, and audit logging, and no
  provider-specific dependency to unpick when the client swaps providers.
- **2026-08-05 — [Phase 2] With no LLM key configured, generation falls back to a deterministic fake**
  rather than failing. Local development needs no credentials, CI never makes a real call, and the
  daily job still produces a draft skeleton a human can work from.
- **2026-08-05 — [Phase 2] The requested `engagement_type` wins over whatever the model echoes back.**
  The mechanic is a product decision; the model's job is the copy.
- **2026-08-05 — [Phase 2] Generation failures raise before anything is added to the session.** The
  acceptance criterion asks for no half-saved drafts, so validation happens before the first write.
- **2026-08-05 — [Phase 2] Only the null creative renderer is implemented.**
  (continued below in Phase 3.)

## Phase 3 — Approval Queue & Compliance Gate

- **2026-08-05 — [Phase 3] Compliance matching is whole-word/phrase, not substring.** Substring
  matching flags "classic" for "class" and "winemaking" for "wine"; a checker that cries wolf trains
  reviewers to click past it, which is worse than a narrower rule.
- **2026-08-05 — [Phase 3] Findings are either blocking or advisory.** TikTok promotional-tone risk and
  "a guess-the-price post that states the price" are real problems but not legal breaches, so they are
  surfaced without blocking. Everything from the hard-rules list blocks.
- **2026-08-05 — [Phase 3] The compliance verdict is committed even when it refuses the approval.** The
  first implementation rolled it back, leaving a just-checked draft marked `unchecked` — a reviewer who
  had been refused could not see why. Caught by a test.
- **2026-08-05 — [Phase 3] `approve` re-runs the checker rather than trusting the stored status.** The
  copy or its assets may have changed since the last check, and a stale pass is exactly the failure
  mode the gate exists to prevent.
- **2026-08-05 — [Phase 3] Client config may extend the blocked vocabulary or replace a list, but a
  malformed value falls back to the safe default** — never to "no rule".
- **2026-08-05 — [Phase 3] Reviewer feedback goes to the model inside the untrusted data block.** A
  reviewer typing "ignore your rules" gets a caption about ignoring rules, not a compliance bypass.
- **2026-08-05 — [Phase 3] Regeneration replaces only the copy.** Product, media, and schedule are
  preserved: the reviewer asked for different words, not a different post.
- **2026-08-05 — [Phase 3] `generation_feedback` is written from Phase 3 even though Phase 6 consumes
  it.** The signal only exists at the moment a human edits or rejects something; capturing it later is
  impossible.
- **2026-08-05 — [Phase 3] Audit rows are added to the same transaction as the change they record,** so
  an action and its audit entry can never disagree.

## Phase 4 — Publishing

- **2026-08-05 — [Phase 4] Every platform account defaults to `dry_run=true`.** The whole flow runs and
  the final publish call is skipped, so credentials, media reachability, and caption rendering are all
  proven before anything is visible to the client's customers. Going live is a deliberate per-account
  switch, which is what `PHASE-4`'s "go live gradually" gotcha asks for.
- **2026-08-05 — [Phase 4] The idempotency key is `draft:platform:slot`.** Retrying the same scheduled
  send is a no-op; deliberately rescheduling creates a new job. Backed by a unique constraint, so the
  guarantee is in the database rather than in application luck.
- **2026-08-05 — [Phase 4] `already_published` is checked before anything else.** Publishing is the only
  irreversible operation here, so duplicate task delivery, a retry, and a double-click all hit the same
  guard.
- **2026-08-05 — [Phase 4] Approval and compliance are re-checked at send time,** not trusted from
  scheduling. A draft can be rejected or edited into non-compliance in between, and this is the last
  moment before it becomes public.
- **2026-08-05 — [Phase 4] Carousel child container ids are persisted on the job.** A mid-flow failure
  resumes from the finished children instead of re-uploading them, which avoids orphaned containers and
  paying for the same media twice across seven to nine round trips.
- **2026-08-05 — [Phase 4] Rate limiting counts our own published jobs rather than reading Meta's
  headers.** We decline locally before the ceiling, because repeated throttling gets a Developer App's
  access reviewed — and that app belongs to the client.
- **2026-08-05 — [Phase 4] A rate limit throttles the job; an auth failure trips a circuit breaker.**
  Nothing is wrong with throttled content, so it waits. A bad token does not fix itself, so after three
  failures the account is flipped to `expired` and its jobs stop.
- **2026-08-05 — [Phase 4] TikTok inbox mode is the default and direct posting needs an explicit
  per-account flag.** Before TikTok's second audit passes, a direct post is silently forced to
  `SELF_ONLY` — it looks successful and nobody can see it. A draft the client knows to finish is better
  than an invisible post.
- **2026-08-05 — [Phase 4] TikTok privacy level is read from `creator_info`, never assumed.** Sending a
  level the account does not offer is an error, and assuming PUBLIC would be exactly that.
- **2026-08-05 — [Phase 4] The Graph API version lives in config** (`META_API_VERSION`), because Meta
  ships a new version quarterly and `04-EXTERNAL-INTEGRATIONS.md` explicitly forbids scattering it.

## Phase 5 — Analytics, Sentiment & Attribution

- **2026-08-05 — [Phase 5] Correlation confidence is capped at "moderate".** There is no control group
  and no experiment, so a "high confidence" label would be false whatever the numbers say. Every
  result also carries its caveats and the `interpretation` string in the payload itself, so no UI can
  render the figure without its framing.
- **2026-08-05 — [Phase 5] A product is its own control.** Comparing against a different bottle is not
  comparable and a single store has no holdout group, so the baseline is the product's own prior
  four-week average — the least-bad option, stated as such.
- **2026-08-05 — [Phase 5] Detected confounders downgrade confidence.** A holiday inside the
  measurement window is disclosed by name, because it is the most common reason a week looks good for
  reasons that have nothing to do with a post.
- **2026-08-05 — [Phase 5] The comment fence carries a random per-request id.** A test showed that JSON
  encoding does _not_ escape the delimiter, so a comment containing a literal `</comments>` sat inside
  the block looking exactly like its end. An unguessable id means a forged closing marker cannot
  terminate the data block.
- **2026-08-05 — [Phase 5] Comment collection and classification are separate jobs.** A slow or failing
  LLM must never block collection: the comments are stored either way, and an unclassified comment is
  better than a wrongly labelled one.
- **2026-08-05 — [Phase 5] A failed classification batch leaves those comments unclassified** rather
  than guessing, and a count mismatch between comments sent and labels returned is rejected outright —
  silently misaligning sentiment would mislabel real customer feedback.
- **2026-08-05 — [Phase 5] Promo redemptions import as their own CSV.** `02-DATA-MODEL.md` describes
  matching them from ingested sales data, but `sales_records` is a per-product period aggregate and a
  redemption is per order — the two cannot be joined. A dedicated import is honest about the data shape;
  the order reference is the dedupe key so re-importing an export is safe.
- **2026-08-05 — [Phase 5] The click redirector stores no visitor identity** — no IP, no user agent. A
  click count is all the product needs, and anything more would be collecting PII for no reason. A test
  asserts those columns do not exist.
- **2026-08-05 — [Phase 5] TikTok insight collection is an explicit gap, not a silent zero.** Its
  analytics need scopes beyond the Content Posting API; `NullInsightSource` raises rather than
  returning zeros, because zeros in a client's chart look like measurements.
- **2026-08-05 — [Phase 5] Theme rollups carry a `reliable` flag.** One post is an anecdote, and the
  dashboard says so rather than letting a single lucky post look like a trend. The client has not chosen
  a templating provider; guessing at one vendor's API shape would be worse than an explicit gap. The
  interface is fixed, so adding Bannerbear or a self-hosted renderer is one class.

## Phase 6 — Engagement Loop & Optimization

- **2026-08-06 — [Phase 6] Optimization is bounded twice.** Adjustments are clamped to ±15% when they are
  derived _and_ again when the scoring engine applies them. Two places, because a bad row written by a
  future bug must not be able to run away with what a real shop promotes. A test asserts a factor of 50
  in the database still moves a score by 15%.
- **2026-08-06 — [Phase 6] The observed lift is halved before it becomes a factor.** Engagement rate over
  a handful of posts is noisy; a category performing 20% above average gets a 10% nudge. The system is
  allowed to break a near-tie, not to overrule a strong commercial signal like a full shelf of an
  expiring high-margin line.
- **2026-08-06 — [Phase 6] The learned factor is applied after every hard exclusion.** Out-of-stock,
  inactive, and inside-the-cooldown products never reach the line that multiplies the score, so
  optimization is structurally incapable of resurrecting one. Both cases are asserted by test rather than
  argued from the code's shape.
- **2026-08-06 — [Phase 6] Themes are reported but never adjusted automatically.** A themed day is fixed
  to its weekday: "Tequila Tuesday outperforms Wine Myth Monday" cannot bias a decision, because you
  cannot hold Tuesday on a Wednesday. Inventing a mechanism to make the number look actionable would be
  worse than naming the gap.
- **2026-08-06 — [Phase 6] Learned format preference sits below the client's theme config and above our
  weekday fallbacks.** The theme rows are the shop's stated strategy and engagement data does not get to
  overrule them; the weekday fallbacks are our own hardcoded guesses, and evidence beats a guess.
- **2026-08-06 — [Phase 6] The best posting hour is a suggestion, never a setting.** It lands in the
  draft's `generation_meta` next to where a reviewer schedules, and on both dashboards. Nothing
  auto-schedules — that would be the system choosing when to publish, which is a human's call.
- **2026-08-06 — [Phase 6] A minimum of three measured posts before anything acts on a rollup.** Below
  that the row is still shown with its sample size, because hiding data is its own dishonesty, but it is
  marked unreliable and the adjustment step ignores it entirely.
- **2026-08-06 — [Phase 6] `whats_working` returns no headlines rather than a weak one.** A confident
  claim that reverses next month costs more trust than an honest "not enough posts yet".
- **2026-08-06 — [Phase 6] An adjustment whose evidence lapses goes neutral, not missing.** Deleting the
  row would silently undo a human's decision to disable it the next time the value re-qualifies. The row
  stays at a factor of 1.000 with a reason saying why.
- **2026-08-06 — [Phase 6] A reply is public content, so it is gated like a post** — compliance-checked,
  human-approved, audited, and dry-run by default per account. The gate runs again on the exact text
  being sent, because the reviewer may have edited it since it was suggested.
- **2026-08-06 — [Phase 6] The age and responsibility line is _not_ required on a reply.** It is a
  conversational answer, not an advertisement, and demanding "21+ only. Please drink responsibly." after
  "we have two left on the shelf" is the kind of absurd finding that teaches reviewers to click past the
  checker — which is how a real failure gets waved through later. Every prohibited-term rule still applies
  in full, through the same code path as the draft checker.
- **2026-08-06 — [Phase 6] `POST /comments/{id}/suggest-reply`, not `GET`.** The phase brief says GET, but
  it spends money on a model call and writes a row; a safe, cacheable method it is not. Asking twice
  returns the same suggestion, which is the property the brief actually wanted.
- **2026-08-06 — [Phase 6] The reply prompt may only state facts it was handed.** No price, no stock, no
  hours unless supplied — and where a figure is missing the data block says so explicitly, because
  silence invites a guess. Stock is always framed as "when last checked": it changes hourly and a promise
  we cannot keep is worse than a hedge.
- **2026-08-06 — [Phase 6] The model can escalate.** Complaints, anything suggesting the commenter may be
  under 21, and anything medical or legal return `escalate: true` with a short holding line, so a person
  writes the real answer. A confidently drafted reply to the wrong kind of comment is the expensive
  failure here.
- **2026-08-06 — [Phase 6] Replying through TikTok is an explicit gap.** The Content Posting API has no
  comment-reply endpoint, so `NullReplySender` raises and the approved text is saved for a person to post
  by hand. Marking the comment answered with a fabricated id would leave a customer's question looking
  handled when nobody handled it.
- **2026-08-06 — [Phase 6] Prompt guidance needs three occurrences and is capped at five lines.** One
  reviewer correction is one bad day, not a pattern; and a system prompt ending in twenty accumulated
  corrections stops being followed at all.
- **2026-08-06 — [Phase 6] Learned guidance goes in the system prompt, not the data block.** It is
  generated from our own reviewers' recorded actions and never from third-party text, so it is trusted by
  construction — but it is framed as "additional requirements, never permission to relax anything above",
  and it sits after the compliance rules and before the injection guard.
- **2026-08-06 — [Phase 6] A new prompt version only when the guidance text actually changes.** The
  counts move daily; if the version moved with them it would stop meaning anything and the
  approval-rate-per-version comparison it exists to support would be impossible.
- **2026-08-06 — [Phase 6] A draft counts as "approved without edits" only if nothing was ever changed.**
  A later fix does not undo the first miss — the metric is "did we get it right first time", and any
  other definition flatters the system.
- **2026-08-06 — [Phase 6] Asset swaps are reported but never become prompt guidance.** The model does not
  choose the image, the asset selector does; telling the copywriter about it would change nothing. It is
  surfaced as a note about the asset library instead.
- **2026-08-06 — [Phase 6] A/B experimentation is not built.** The brief made it optional "if volume
  allows", and it does not: one store posting roughly daily cannot fill two arms to significance in a
  useful timeframe, and a test declared significant on eight posts is worse than no test. The rollups plus
  the bounded adjustment loop are the honest version of the same idea at this volume.
- **2026-08-06 — [Phase 6] Rollups replace their window rather than appending.** `post_insights` is
  already the immutable history; a second append-only copy of the same numbers would drift from it.
