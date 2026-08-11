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
docker compose exec -e SEED_ADMIN_PASSWORD='choose-a-local-password' \
  -e SEED_CLIENT_PASSWORD='choose-another-one' api python -m app.seeds.seed

curl localhost:8080/healthz
curl localhost:8080/readyz
curl -X POST localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"admin@example.com","password":"choose-a-local-password"}'
curl -H "Authorization: Bearer <access_token from above>" localhost:8080/me
```

The seed creates two accounts, because the two dashboards admit different roles: `admin@example.com`
(`dev_admin`, operator console) and `owner@example.com` (`client_admin`, client dashboard).

## Authentication

Email and password, checked against the `users` table. `POST /auth/login` returns an access token the
backend signed itself; the dashboards send it as `Authorization: Bearer <token>` and `GET /me` resolves
it back to a user. There is no third-party identity provider.

Passwords are Argon2id hashes in `users.password_hash`. **Never** set one in source or on a command
line — the seed reads `SEED_ADMIN_PASSWORD` / `SEED_CLIENT_PASSWORD` from the environment, and for an
existing account (including every row created before this change) use:

```bash
cd services/api
uv run python -m app.seeds.set_password --email admin@example.com          # prompts
NEW_PASSWORD='...' uv run python -m app.seeds.set_password --email admin@example.com --from-env
```

An account with no password hash exists and is administrable but cannot sign in. That is deliberate:
accounts are provisioned by an administrator, never self-registered, and a seeded default password
would be a backdoor in a repository that gets handed to a client.

Tokens are signed with `AUTH_TOKEN_SECRET` and live for `AUTH_ACCESS_TOKEN_TTL_SECONDS` (default 24h).
The app refuses to start outside `ENV=local` with the public development secret. Because sessions are
stateless, rotating that secret is the "sign everybody out" lever.

`dev:<auth_provider_id>` tokens are still accepted for local `curl` work, **only** when `ENV=local` and
`AUTH_DEV_BYPASS=true`; the app refuses to start with that flag set in any other environment. The
dashboards do not use it — they sign in with a password like a real user.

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
cp apps/internal-dashboard/.env.example apps/internal-dashboard/.env.local   # API base URL only
cp apps/client-dashboard/.env.example apps/client-dashboard/.env.local
pnpm dev:internal      # :3000
pnpm dev:client        # :3001
```

### AI provider configuration

After running the latest migration, organization administrators can open **AI configuration** in
the internal dashboard and select OpenAI, the Gemini API, Google Vertex AI, an OpenAI-compatible
provider, or the server's environment configuration. API keys and optional Vertex service-account
JSON are encrypted at rest and never returned to the browser. Leaving a secret field blank keeps
the existing value.

The selected provider is used for both post copy and artwork. OpenAI, Gemini, and Vertex all run the
same bottle-aware creative-direction, bottle-free scene generation, exact-product-compositing,
editorial framing, five-tier poster-copy hierarchy, mandatory price-tag, and format-layout pipeline.
Event badges come from the active calendar, prices and guess-the-price mechanics are fixed by code,
and product details are limited to verified catalog fields such as category, region, ABV, size, and
supplied tasting notes. Keeping the bottle out of scene generation prevents a model-created duplicate;
the real SKU cutout is placed exactly once by the local compositor. The custom option expects an
endpoint that implements the OpenAI Responses and Images API request shapes.

Every generated frame also carries the organization name as its header and the full store location in
the Tier 5 footer. The seeded production identity is **Westford Wines and Spirits**, **Westford,
Massachusetts**.

Environment variables remain available as a deployment fallback. For example, to select OpenAI
without using the dashboard (never commit the key):

```dotenv
ENV=local
AI_PROVIDER=openai
OPENAI_API_KEY=your-key-here
LOCAL_BOTTLE_CUTOUT_DIR=C:\Users\Admin\Desktop\proj\images\final_images\cutout_images
```

Import inventory first, then sales, and seed the holiday calendar from the internal dashboard. In the
approval queue, **Run the engine** selects a product from those signals, resolves its bottle by SKU or
Stock Code, writes the copy, and creates the selected social format. The generated image is
saved as `unverified`; inspect it and click **Clear artwork for use** before the normal compliance and
approval steps. Provider calls may incur charges. `AI_PROVIDER=auto` restores the existing
Vertex/fake-provider environment behaviour.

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
