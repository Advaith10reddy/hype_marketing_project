# 01 — Architecture

## Guiding principles

- **Modular monolith, not microservices.** One backend service with clean internal modules. We have one client; distributed systems would be premature complexity.
- **Everything is a job or a request.** Synchronous API for the dashboards; asynchronous jobs (via Cloud Tasks) for anything that talks to a slow/rate-limited external API (publishing, insight collection, LLM batches).
- **The database is the source of truth.** All state — drafts, approvals, schedules, tokens, metrics — lives in Postgres. Services are stateless and horizontally scalable on Cloud Run.
- **Secrets never touch the client browser.** Tokens and API keys live in Secret Manager / server env, never shipped to the frontend.
- **Handover-first / portable.** The whole system must be transferable to the client so it runs without us (see `05-OWNERSHIP-AND-HANDOVER.md`). Consequences that bind the architecture: infrastructure lives in **client-owned accounts** (or is fully reproducible via Terraform), there is **no agency-only lock-in** (no personal API keys, no agency-only services), and everything needed to run it is in the repo + runbooks. Prefer managed, standard GCP/Vercel services a new operator can pick up.

## System diagram (logical)

```
┌───────────────────────────┐     ┌───────────────────────────┐
│  Internal Dashboard (Web) │     │   Client Dashboard (Web)  │
│  Next.js @ Vercel         │     │   Next.js @ Vercel        │
│  - approval queue         │     │   - analytics             │
│  - prompt-a-campaign      │     │   - sentiment / comments  │
│  - audit log / calendar   │     │   - attribution           │
└─────────────┬─────────────┘     └─────────────┬─────────────┘
              │  HTTPS (JWT auth)                │
              └───────────────┬──────────────────┘
                              ▼
              ┌───────────────────────────────────┐
              │   Backend API (FastAPI @ Cloud Run)│
              │   modules:                         │
              │   - ingestion   - generation       │
              │   - decisioning - approvals        │
              │   - publishing  - analytics        │
              │   - auth        - integrations     │
              └───┬───────────────┬────────────┬───┘
                  │               │            │
        ┌─────────▼──┐   ┌────────▼─────┐  ┌───▼────────────┐
        │ Cloud SQL  │   │ Cloud Tasks  │  │ Cloud Storage  │
        │ Postgres   │   │ (job queue)  │  │ (media/CDN)    │
        └────────────┘   └──────┬───────┘  └────────────────┘
                                │ triggers
        ┌───────────────────────▼───────────────────────────┐
        │ Worker endpoints on the same Cloud Run service     │
        │ (publish job, insight-collect job, generate job)   │
        └───────────────────────┬────────────────────────────┘
                                ▼
        ┌───────────────────────────────────────────────────┐
        │  External APIs                                     │
        │  Meta Graph API · TikTok Content Posting API ·     │
        │  Anthropic (LLM) · POS/CSV · Events API · Holidays │
        └───────────────────────────────────────────────────┘

        Cloud Scheduler ── cron ──► daily "plan the day" + "collect insights" endpoints
```

## Tech stack (authoritative)

### Frontend
- **Framework:** Next.js (App Router) + TypeScript + React.
- **Styling:** Tailwind CSS. Component primitives via shadcn/ui.
- **Data fetching:** TanStack Query against the backend REST API.
- **Auth:** Clerk **or** Auth0 **or** NextAuth — pick one, record in `DECISIONS.md`. Role-based: `dev_admin`, `dev_reviewer`, `client_admin`, `client_viewer`.
- **Charts:** Recharts.
- **Deployment:** Vercel. Two projects:
  - `apps/internal-dashboard`
  - `apps/client-dashboard`
  - shared `packages/ui` and `packages/api-client` (typed client generated from the backend OpenAPI schema).

### Backend
- **Framework:** FastAPI (Python 3.12), served by Uvicorn/Gunicorn.
- **ORM:** SQLAlchemy 2.x + Alembic migrations.
- **Validation:** Pydantic v2 (also powers request/response schemas + OpenAPI generation).
- **Auth:** verify JWTs issued by the frontend auth provider (JWKS); enforce role + org scoping on every endpoint.
- **Async jobs:** Cloud Tasks pushes to authenticated worker endpoints on the same service. Idempotency keys on every job.
- **Scheduled jobs:** Cloud Scheduler hits cron endpoints (secured with OIDC).
- **HTTP client:** httpx (async) for all external API calls, with tenacity for retry/backoff.
- **Deployment:** Docker image → Cloud Run (gen2), min instances 0–1, concurrency tuned per endpoint.

### Data & infra
- **DB:** Cloud SQL for PostgreSQL 16. Connect via Cloud SQL connector / Auth Proxy.
- **Object storage:** Cloud Storage bucket `pourcast-media-<env>`, public-read for published assets (or signed CDN URLs). Media must be reachable by Meta/TikTok crawlers.
- **CDN:** Cloud CDN in front of the bucket (stable URLs; platform APIs pull media from these).
- **Secrets:** Secret Manager for all tokens/keys. Injected as env at deploy.
- **Queue:** Cloud Tasks (one queue per job type: `publish`, `insights`, `generate`).
- **Cron:** Cloud Scheduler.

### External services
- Anthropic API (LLM) — content generation + sentiment.
- Meta Graph API — IG + FB publishing and insights.
- TikTok Content Posting API + TikTok analytics.
- Holidays: static seeded calendar (US + drinking-adjacent holidays), refreshable.
- Local events: SerpApi Google Events, scoped to Westford and hard-filtered for adult-safe alcohol relevance.
- POS: adapter pattern — first implementation is CSV import; POS-specific adapters (Lightspeed/Square/etc.) added later.
- Creative rendering: Bannerbear (or self-hosted HTML-to-image) for branded templated creatives.

## Repository layout (monorepo)

```
pourcast/
├─ DECISIONS.md
├─ PROGRESS.md
├─ docs/                      ← this documentation folder
├─ apps/
│  ├─ internal-dashboard/     ← Next.js (Vercel)
│  └─ client-dashboard/       ← Next.js (Vercel)
├─ packages/
│  ├─ ui/                     ← shared React components
│  └─ api-client/             ← typed client generated from backend OpenAPI
├─ services/
│  └─ api/                    ← FastAPI backend (Cloud Run)
│     ├─ app/
│     │  ├─ main.py
│     │  ├─ core/             ← config, auth, db, logging, errors
│     │  ├─ modules/
│     │  │  ├─ ingestion/
│     │  │  ├─ catalog/
│     │  │  ├─ calendars/
│     │  │  ├─ decisioning/
│     │  │  ├─ generation/
│     │  │  ├─ assets/
│     │  │  ├─ approvals/
│     │  │  ├─ publishing/
│     │  │  ├─ analytics/
│     │  │  ├─ integrations/  ← meta/, tiktok/, llm/, events/, pos/
│     │  │  └─ compliance/
│     │  ├─ workers/          ← Cloud Tasks + Scheduler handlers
│     │  └─ migrations/       ← Alembic
│     ├─ tests/
│     ├─ Dockerfile
│     └─ pyproject.toml
└─ infra/
   └─ terraform/              ← GCP resources (optional but recommended)
```

Frontends use **pnpm workspaces**; the Python service is independent (its own venv/poetry). Turborepo optional for the JS side.

## Environments

- `local` — Docker Compose (Postgres + backend), frontends via `pnpm dev`. LLM/platform calls hit sandboxes or are mocked.
- `staging` — full GCP stack, platform APIs in test/dev mode, no real publishing.
- `production` — live, but publishing still gated by human approval.

**Ownership of infra:** the `staging`/`production` GCP project, the Cloud SQL instance, the GCS/CDN bucket, and the Vercel org should be **client-owned** (agency added as members) so handover is "remove our access," not "migrate everything." If, for practical reasons, any infra starts under agency accounts, it must be defined in Terraform (`infra/terraform/`) so it is reproducible in the client's project on exit. Record the chosen approach in `DECISIONS.md`. Full detail in `05-OWNERSHIP-AND-HANDOVER.md`.

## Cross-cutting requirements

- **Multi-tenant scoping:** every table with tenant data has `organization_id`; every query filters by it; every endpoint derives the org from the authenticated principal.
- **Idempotency:** all publish/generate/insight jobs accept an idempotency key; re-running a job never double-posts.
- **Observability:** structured JSON logging, request IDs, Cloud Logging + Error Reporting. A `platform_api_call` audit table logs every external call (endpoint, status, latency) — invaluable for debugging Meta/TikTok issues.
- **Rate-limit awareness:** central rate-limit accounting for Meta (per-account hourly + 100 posts/24h) and TikTok, so jobs back off instead of getting throttled.
- **Config over code:** themes, scoring weights, compliance strings, posting windows — all DB/config driven per org.

## Security notes

- Internal and client dashboards are **separate deployments** so the internal control room is never reachable from a client session.
- Tokens encrypted at rest (app-level envelope encryption or Secret Manager per-org secrets).
- All worker endpoints require OIDC auth from Cloud Tasks/Scheduler; never publicly callable.
- Principle of least privilege on GCP service accounts.
