# PourCast

AI-driven social-media automation for a US liquor & wine retailer: it plans what to promote, generates
compliant content, routes every post through **mandatory human approval**, publishes to Instagram / Facebook
/ TikTok, and measures what it did.

**Specification:** [`pourcast-docs/liquorly-docs/`](pourcast-docs/liquorly-docs/README.md) is the single
source of truth. Read `00-PROJECT-OVERVIEW.md` → `01-ARCHITECTURE.md` → `02-DATA-MODEL.md` →
`03-COMPLIANCE-AND-GUARDRAILS.md` → `05-OWNERSHIP-AND-HANDOVER.md` → `CONVENTIONS.md` before touching code.

Three rules that outrank convenience: **no post publishes without a human approving it**, **alcohol
compliance is checked twice** (generation + approval gate), and **the client owns everything** — see
[HANDOVER.md](HANDOVER.md).

Current state: **all six phases code-complete** (see [PROGRESS.md](PROGRESS.md)). What remains is
provisioning and live-account verification, tracked in [HANDOVER.md](HANDOVER.md) — not code.

## Layout

```
apps/internal-dashboard   Next.js — approval queue / control room   → Vercel
apps/client-dashboard     Next.js — analytics for the store owner   → Vercel
packages/ui               shared React primitives
packages/api-client       typed API client generated from the backend OpenAPI schema
services/api              FastAPI backend                           → Cloud Run
infra/terraform           all GCP resources, reproducible in a fresh project
pourcast-docs/            the specification
```

## Local development

Requires Docker, Python 3.12+, Node 20+, and [uv](https://docs.astral.sh/uv/). `pnpm` is the documented
package manager (`corepack enable` or `npm i -g pnpm`); npm workspaces also work.

```bash
# Backend + Postgres
cp services/api/.env.example services/api/.env      # defaults work as-is for local
docker compose up --build                            # api on :8080, postgres on :5432

# Migrate + seed a demo org and admin (in another shell)
docker compose exec api alembic upgrade head
docker compose exec api python -m app.seeds.seed

curl localhost:8080/healthz
curl localhost:8080/readyz
curl -H "Authorization: Bearer dev:demo-admin" localhost:8080/me
```

The seed creates two accounts, because the two dashboards admit different roles: `demo-admin`
(`dev_admin`, operator console) and `demo-client` (`client_admin`, client dashboard).

`dev:<auth_provider_id>` tokens are accepted **only** when `ENV=local` and `AUTH_DEV_BYPASS=true`; the app
refuses to start with that flag set in any other environment.

Backend without Docker — install PostgreSQL 16+ natively, then create the role and database the
`.env.example` expects (run as the `postgres` superuser):

```sql
CREATE USER pourcast WITH PASSWORD 'pourcast';
CREATE DATABASE pourcast OWNER pourcast;
```

```bash
cd services/api
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run python -m app.seeds.seed
uv run uvicorn app.main:app --reload --port 8080
uv run pytest && uv run ruff check . && uv run mypy app
```

Frontends:

```bash
pnpm install
cp apps/internal-dashboard/.env.example apps/internal-dashboard/.env.local   # add Clerk keys
cp apps/client-dashboard/.env.example apps/client-dashboard/.env.local
pnpm dev:internal      # :3000
pnpm dev:client        # :3001
```

## Deploying

Full step-by-step (including the client-owned account setup) is in
[HANDOVER.md § 4](HANDOVER.md#4-stand-up-from-scratch-proves-reproducibility). Short version:

1. `cd infra/terraform && terraform apply -var-file=staging.tfvars` — Cloud Run, Cloud SQL, GCS + CDN,
   Cloud Tasks queues, Cloud Scheduler, Secret Manager, Artifact Registry, service accounts.
2. Add the real secret values with `gcloud secrets versions add` (never in the repo).
3. Push to `main` — GitHub Actions builds the image, runs the migration job, deploys Cloud Run staging.
4. Import the two app directories as two separate Vercel projects (separate deployments is a security
   boundary, not a preference — the internal control room must never be reachable from a client session).

## Contributing

Conventional Commits, PR titles reference the phase (`[Phase 1] add CSV inventory ingestion`). CI runs ruff,
mypy, pytest, eslint, and `tsc --noEmit`. Install the hooks once with `pre-commit install`. Anything that
deviates from the docs goes in [DECISIONS.md](DECISIONS.md); anything that adds an account, resource, or
secret goes in [HANDOVER.md](HANDOVER.md).
