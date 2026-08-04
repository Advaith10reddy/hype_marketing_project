# CONVENTIONS

Standards every phase follows. Keep it boring and consistent.

## General
- **Language of truth:** backend Python 3.12, frontend TypeScript (strict).
- **Timezones:** store everything in UTC. Convert to the org's timezone only at the presentation edge (using `organizations.timezone`).
- **Money:** `numeric`/`Decimal`, never floats. Store currency explicitly if multi-currency ever appears (single USD for now).
- **IDs:** UUID v4 everywhere.
- **Multi-tenancy:** every tenant table has `organization_id`; every query filters by it; every endpoint resolves org from the authenticated principal, never from a client-supplied value.

## Backend (FastAPI)
- Module structure under `app/modules/<domain>/`: `router.py`, `service.py`, `models.py` (SQLAlchemy), `schemas.py` (Pydantic), `repository.py` (optional), `tasks.py` (workers).
- **Routers are thin.** Business logic in `service.py`. DB access isolated so it's testable.
- **Pydantic v2** for all request/response schemas → drives the OpenAPI spec that generates the frontend client.
- **Migrations:** Alembic, one per change, never edit an applied migration.
- **Config:** `pydantic-settings`, all from env; no secrets in code. `core/config.py` is the single config surface.
- **Errors:** typed exceptions mapped to consistent JSON error responses `{ "error": { "code", "message", "detail" } }`.
- **Logging:** structured JSON, include `request_id` and `organization_id`. No secrets/tokens in logs.
- **External calls:** only through the integration interfaces; always logged to `platform_api_calls`; always have timeout + retry.
- **Jobs are idempotent.** Accept an idempotency key; safe to re-run.
- **Async** for I/O-bound work (httpx, DB via async SQLAlchemy).

## Frontend (Next.js)
- App Router, Server Components where possible; client components only when interactive.
- Data via TanStack Query against the generated typed API client (`packages/api-client`). No hand-written fetch calls to the backend.
- Tailwind + shadcn/ui. Shared components in `packages/ui`.
- Auth-gated routes by role; internal and client apps are separate deployments.
- No secrets in the browser. Only the backend holds tokens/keys.
- Environment via Vercel project env vars; the only backend-facing value the browser needs is the API base URL + the auth provider's public config.

## API design
- REST, resource-oriented, plural nouns: `/organizations/{id}/post-drafts`, `/post-drafts/{id}/approve`.
- Actions that aren't CRUD are sub-resources or verbs: `POST /post-drafts/{id}/regenerate`.
- Pagination: cursor or `limit`/`offset` consistently; return `total` where cheap.
- Every list endpoint is org-scoped server-side.

## Testing
- Backend: pytest. Unit tests for services (scoring, compliance checker, generation orchestration with a mocked LLM). Integration tests for ingestion and publishing with **mocked platform APIs** (never hit real Meta/TikTok in tests).
- The **compliance checker** and the **scoring engine** get the most thorough unit coverage — they're the highest-risk logic.
- Frontend: component tests for the approval queue interactions; e2e (Playwright) for the approve→schedule happy path (against a mocked backend) is nice-to-have.
- CI runs lint + type-check + tests on every PR.

## Tooling
- Python: `ruff` (lint+format), `mypy` (types), `poetry` or `uv` for deps.
- TS: `eslint`, `prettier`, `tsc --noEmit`.
- Pre-commit hooks for both.
- Conventional Commits for messages; PRs reference the phase (e.g. `[Phase 2] add scoring engine`).

## Definition of Done (every phase)
1. All tasks in the phase file implemented.
2. All **Acceptance Criteria** in the phase file pass.
3. Tests written and green; CI passing.
4. Migrations + seeds applied cleanly on a fresh DB.
5. Any deviation from these docs recorded in `DECISIONS.md`.
6. `PROGRESS.md` updated.
