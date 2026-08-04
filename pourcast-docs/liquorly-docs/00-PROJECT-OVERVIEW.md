# 00 — Project Overview

> Read this first. Every other document assumes you understand what is here.

## What we are building

PourCast is an **AI-driven social-media automation platform** for a **US-based liquor & wine retail store**. It automatically plans, generates, and (after human approval) publishes marketing content across the client's social accounts, then measures the impact.

The platform is **built and operated by us (the agency, based in India)** during the engagement, but it is **owned by the client**. All external accounts (Meta Developer App, Meta Business verification, TikTok developer account, tokens) are created under and owned by **the client's** Meta/Facebook and TikTok accounts — never ours. We operate as admins/collaborators whose access can be cleanly revoked.

**This is a handover-first build.** The contract allows for the engagement to end, at which point we must hand over **standalone software** that keeps running without us. Every ownership, credential, and infrastructure decision must preserve that exit path. See `05-OWNERSHIP-AND-HANDOVER.md` — it is as important as the compliance rules.

The code retains a single `organization` abstraction (see `02-DATA-MODEL.md`) — not to scale to many clients, but for clean data scoping and a tidy handover. Do not hard-code the single client, and do not over-engineer for multi-tenant scale we don't need.

## Target platforms

| Platform | Account type required | What we post |
|----------|----------------------|--------------|
| Instagram | Business account, linked to a Facebook Page | Feed photos, carousels, Reels, Stories |
| Facebook | Page (linked to the IG Business account) | Photos, links, videos |
| TikTok | Business account | Short videos, photo carousels |

Publishing mechanics, limits, and quirks per platform live in `04-EXTERNAL-INTEGRATIONS.md`.

## What the system does, end to end

1. **Ingests data** — pulls the store's inventory and sales data (from their POS or CSV exports), plus US holidays and local events near the store.
2. **Decides what to promote** — a scoring engine ranks bottles/products for a given day using signals like profit margin, stock level, sales velocity (fast/slow movers), seasonality, upcoming holidays, and local events. It also respects a **day-of-week theme map** (below).
3. **Generates content** — an LLM writes the caption, hook, hashtags, and call-to-action, all under strict alcohol-advertising compliance rules. An asset picker attaches the right image/video (official brand asset → templated creative → flag "needs manual image").
4. **Routes for approval** — every generated post lands in an **internal approval queue**. A human (us) approves, edits, regenerates, or rejects. Optionally the client can be given a second approval step.
5. **Publishes** — approved posts are scheduled and published to the platforms via their official APIs, with retry/rate-limit handling.
6. **Measures** — collects reach/engagement insights, runs sentiment analysis on comments, and attributes sales lift back to campaigns (via promo codes and link-in-bio UTM tracking).
7. **Learns** — feeds performance back into the scoring/generation so the system improves (which themes and post types perform best, best posting times).

## The two dashboards

### 1. Internal / operator dashboard — the control room
> Operated by us during the engagement; **after handover the client (or their designee) operates it themselves.** It is part of the standalone deliverable, not an agency-only tool. The role model (`dev_admin`/`dev_reviewer` → reassignable to client staff) supports this transfer.
- **Approval queue**: preview each generated post *exactly as it will render per platform* (image + caption + first-comment hashtags), edit inline, approve / reject / regenerate-with-feedback.
- **Compliance checklist**: auto-runs before a post can be approved (21+ disclaimer present, no health/medical claims, no minor-appealing language, no "get drunk" framing). Approval is blocked until it passes.
- **Prompt-a-campaign**: free-text box where we describe a campaign ("5-post series for Super Bowl weekend featuring bourbon"). The AI drafts the posts, we review, approve, and the system schedules and publishes them.
- **Audit log**: who approved/edited/published what and when (important for a regulated category).
- **Scheduling & calendar view**: what is queued, scheduled, published.

### 2. Client dashboard (for the store owner) — the results view
- **Content calendar**: what posted, what is scheduled, per-post engagement.
- **Engagement analytics**: reach, likes, comments, shares, saves, follower growth, best-performing themes and post types.
- **Attribution (framed honestly)**: promo-code redemptions tied to specific posts, link-in-bio click tracking, and a correlation view ("we featured Bottle X on Tuesday → its unit sales that week vs. its 4-week baseline"). We show **correlation, clearly labelled as correlation** — we do not claim hard causal conversion numbers we can't defend.
- **Comment intelligence**: LLM sentiment summary + highlights of what people are saying, with alerts for comments that need a reply (price/stock questions).
- **Optional client approval toggle**: some clients want final say; the approval pipeline is role-based so this can be turned on per client.

## Day-of-week theme map

The client has themed days. These are configurable per organization (stored in DB, not hard-coded), but the seed values are:

| Day | Theme (example) |
|-----|-----------------|
| Monday | Wine Myth Monday |
| Tuesday | Tequila Tuesday |
| Wednesday | Whiskey Wednesday |
| Thursday | Throwback / Thirsty Thursday |
| Friday | Feature Friday (staff pick / new arrival) |
| Saturday | Interactive Saturday (polls, "guess the price", "choose the wine") |
| Sunday | Sunday Sipper (cocktail / pairing) |

> Treat these as seed data the client can edit. Do not bake them into code logic.

## Interactive posts — important constraint

The client wants engagement posts ("guess the price", "choose the wine", polls, quizzes). **Native interactive stickers (Story polls/quiz sliders) cannot be posted through the Instagram or TikTok APIs.** So interactive posts are implemented as:
- **Caption-based engagement** on a feed post/carousel ("Comment A or B 👇", "Guess the price — closest wins a shoutout"), OR
- **Generated-and-queued for one-tap manual posting** by the client when a true native sticker is required.

The content generator and the data model must both understand a post can be `engagement_type = caption_poll | guess_price | choose_this | quiz | none`. See `02-DATA-MODEL.md`.

## Non-negotiable rules (see `03-COMPLIANCE-AND-GUARDRAILS.md` for the full list)

- **Alcohol is a regulated category.** All content must carry age/responsibility messaging and avoid prohibited claims. Compliance rules are injected into every generation prompt AND re-checked before approval.
- **Human approval is mandatory and permanent.** No auto-publish without a human approve step, ever, for this client.
- **We never store platform passwords.** Access is via OAuth tokens / Meta System User tokens / TikTok OAuth, held server-side, encrypted. These credentials belong to accounts **the client owns**.
- **Client owns everything.** Developer apps, business verification, tokens, infrastructure, secrets, and code are all set up so the client can operate the software after we leave. No agency-only lock-in. See `05-OWNERSHIP-AND-HANDOVER.md`.
- **Scraped images are fallback/reference only.** Prefer official distributor/brand media or client-shot photos as published assets.

## Tech stack (summary — full detail in `01-ARCHITECTURE.md`)

- **Frontends:** two Next.js (App Router, TypeScript) apps → deployed on **Vercel**. Internal dashboard and client dashboard are separate Vercel projects sharing a UI package.
- **Backend:** **FastAPI (Python 3.12)** service → containerized → deployed on **Google Cloud Run**. (Python chosen for the data-analysis + LLM-orchestration heavy workload. This is the documented default; if the team prefers Node/NestJS, that decision must be recorded in `DECISIONS.md` and this doc updated.)
- **Database:** PostgreSQL on **Cloud SQL**.
- **Scheduling & async:** **Cloud Scheduler** (cron triggers) + **Cloud Tasks** (delayed/scheduled publish jobs).
- **Media hosting:** **Google Cloud Storage** bucket + CDN, serving publicly-accessible URLs (required by Meta/TikTok, which pull media from URLs).
- **LLM:** Anthropic Claude API for content generation and sentiment. (Swappable behind an interface.)
- **Creative rendering:** templated branded creatives via an HTML-to-image / templating service (e.g. Bannerbear or a self-hosted renderer), preferred over raw AI image generation for consistent retail product posts.

## Glossary

- **Organization / Org** — a tenant (one store). Everything is scoped to an org.
- **Product / Bottle** — a SKU in the store's inventory.
- **Asset** — an image or video usable in a post, with a source and a rights/usage status.
- **Post draft** — an AI-generated (or human-prompted) post awaiting approval.
- **Campaign** — a group of related posts (e.g. a holiday series).
- **Approval queue** — the pipeline a draft moves through before publishing.
- **Publish job** — a scheduled unit of work that pushes an approved post to one platform.
- **Insight** — a metric collected back from a platform after publishing.

## Build order

Follow the phases in `phases/` in numeric order. Each is independently testable and builds on the previous. Publishing does not go live until Phase 4; the client dashboard until Phase 5.
