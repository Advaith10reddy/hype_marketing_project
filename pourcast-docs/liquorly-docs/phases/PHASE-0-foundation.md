# Phase 0 — Foundation & Scaffolding

> **Prereq reading:** `00-PROJECT-OVERVIEW.md`, `01-ARCHITECTURE.md`, `02-DATA-MODEL.md` (core tables), `05-OWNERSHIP-AND-HANDOVER.md`, `CONVENTIONS.md`.
> **Depends on:** nothing.
> **Goal:** stand up the empty-but-wired skeleton — repo, infra, database, auth, CI/CD — so every later phase drops into a working structure. No product features yet.

> **Ownership note (read `05` first):** provision infra in the **client-owned** GCP project and Vercel org where possible (agency added as members). Define GCP resources in **Terraform** (`infra/terraform/`) so the whole stack is reproducible in a fresh client project on handover. Anything set up by hand in a console must be captured in Terraform or the handover runbook. Secrets live in the **client's** Secret Manager. Start `HANDOVER.md` at the repo root in this phase and keep it current.

## Objective

Produce a running end-to-end skeleton: a deployed backend that answers a health check and a protected `/me` endpoint, two deployed frontends that log a user in and call that endpoint, a migrated database with the core tables, and CI/CD. This phase is "boring plumbing done right."

## Deliverables

1. Monorepo initialized per the layout in `01-ARCHITECTURE.md`.
2. FastAPI backend containerized and deployable to Cloud Run.
3. Cloud SQL Postgres provisioned; Alembic set up; **core + Phase-0 tables** migrated.
4. Auth wired end to end (chosen provider) with role-based access.
5. Two Next.js apps (internal + client) deploying to Vercel, each able to authenticate and hit the backend.
6. Cloud Tasks queues + Cloud Scheduler placeholders created; a demo worker endpoint that a scheduled job can hit.
7. Secret Manager holding config; nothing sensitive in the repo.
8. CI/CD pipelines (lint, type-check, test, deploy).
9. `DECISIONS.md` and `PROGRESS.md` created.

## Tasks

### Repo & tooling
1. Initialize monorepo: `apps/`, `packages/`, `services/`, `infra/`, `docs/` (drop this docs folder in).
2. pnpm workspaces for the JS side; poetry/uv for the Python service.
3. Configure ruff + mypy (Python), eslint + prettier + strict tsc (TS), pre-commit hooks, Conventional Commits.
4. Root `DECISIONS.md` (record: auth provider choice, backend language confirmation, any infra choices) and `PROGRESS.md`.

### Backend skeleton (`services/api`)
5. FastAPI app with `core/`: `config.py` (pydantic-settings), `db.py` (async SQLAlchemy engine/session, Cloud SQL connector), `auth.py` (JWT/JWKS verification), `logging.py` (structured JSON + request IDs), `errors.py` (typed exceptions → JSON).
6. Health endpoints: `GET /healthz` (liveness), `GET /readyz` (DB check).
7. Auth middleware: verify the frontend-issued JWT, resolve the `users` row, attach `principal` (user_id, organization_id, role) to the request. Reject unauthenticated/misscoped requests.
8. `GET /me` — returns the authenticated principal. First protected endpoint.
9. Alembic configured; migration for **core tables**: `organizations`, `users`, `org_settings`, `platform_accounts`, `platform_credentials`, `platform_api_calls`, `audit_log` (schemas in `02-DATA-MODEL.md`).
10. Seed script: create one demo `organization`, one `dev_admin` user, default `org_settings`.
11. Envelope-encryption helper for `platform_credentials` token columns (even though unused until Phase 4, build the primitive now).
12. Dockerfile; runs under Gunicorn/Uvicorn workers on Cloud Run.

### Workers/queue plumbing
13. A generic authenticated worker entrypoint (`/workers/demo`) that only accepts OIDC-authenticated calls from Cloud Tasks/Scheduler.
14. Terraform (or documented manual setup) for: Cloud Tasks queues (`publish`, `insights`, `generate`), one Cloud Scheduler job hitting `/workers/demo` to prove the wiring.

### Frontends (`apps/internal-dashboard`, `apps/client-dashboard`)
15. Two Next.js (App Router, TS, Tailwind, shadcn/ui) apps.
16. `packages/api-client`: generate a typed client from the backend OpenAPI schema; wire TanStack Query.
17. `packages/ui`: shared button/card/layout primitives + a shared auth wrapper.
18. Auth integration (provider from step in DECISIONS): login, session, role gating. Internal app allows `dev_*` roles; client app allows `client_*` roles.
19. Each app has a `/` dashboard shell that calls `GET /me` and renders the principal — proving the full loop.

### Infra & CI/CD
20. Cloud SQL Postgres 16 instance; DB + user; connection via connector/proxy. **In the client-owned GCP project; defined in Terraform.**
21. GCS bucket `pourcast-media-<env>` + Cloud CDN (created now, used in Phase 4). **Client-owned; Terraform-defined.**
22. Secret Manager entries (in the **client's** project) for DB URL, auth provider secrets, (placeholder) LLM + platform keys. No secret values in the repo; the handover runbook references where they live, not the values.
22a. `infra/terraform/` covers all GCP resources so the stack is reproducible in a fresh project. Create `HANDOVER.md` (account inventory, access-removal checklist, stand-up steps) and keep it updated as later phases add resources.
23. Backend CI/CD: on merge → build image → deploy to Cloud Run (staging).
24. Frontend CI/CD: Vercel projects connected to the two app directories; preview deploys on PRs.
25. `.env.example` files for backend and both frontends.

## API endpoints (this phase)
- `GET /healthz`, `GET /readyz`
- `GET /me`
- `POST /workers/demo` (OIDC-protected)

## Env vars introduced
- Backend: `DATABASE_URL`, `AUTH_JWKS_URL`, `AUTH_ISSUER`, `AUTH_AUDIENCE`, `ENCRYPTION_KEY`, `GCP_PROJECT`, `MEDIA_BUCKET`, `TASKS_*`, `LLM_API_KEY` (placeholder), `ENV`.
- Frontends: `NEXT_PUBLIC_API_BASE_URL`, auth provider public keys.

## Acceptance criteria
- [ ] `docker compose up` runs backend + Postgres locally; `GET /healthz` and `/readyz` return 200.
- [ ] Fresh DB migrates cleanly and the seed creates a demo org + admin user.
- [ ] An unauthenticated call to `/me` is rejected; an authenticated call returns the correct principal with role + org.
- [ ] Both frontends deploy to Vercel, log a user in, and render the `/me` result.
- [ ] Backend deploys to Cloud Run (staging) and is reachable by the frontends.
- [ ] The Cloud Scheduler → `/workers/demo` call succeeds and is visible in logs (queue/cron wiring proven).
- [ ] No secret is committed; all secrets resolve from the client-owned Secret Manager/env.
- [ ] `terraform apply` stands up the GCP resources in a fresh project (proves reproducibility for handover).
- [ ] `HANDOVER.md` exists with the account inventory + access-removal checklist started.
- [ ] CI runs lint + type-check + tests and passes.

## Out of scope (later phases)
- Any product data (products/sales), generation, publishing, analytics. This phase is skeleton only.

## Gotchas
- Get **org-scoping and role enforcement right now** — retrofitting tenant isolation later is painful and risky.
- Build the token-encryption primitive and the `platform_api_calls` audit table now even though they're unused; later phases assume they exist.
- Keep internal and client dashboards as **separate Vercel projects** from day one (security boundary).
