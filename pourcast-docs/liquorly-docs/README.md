# PourCast — Implementation Documentation

> **PourCast** is a placeholder codename for the AI social-media agent being built for a US liquor & wine retailer. Rename freely.

This folder is the single source of truth for building the application. It is written so that an AI coding agent (Claude Code / Claude IDE) — or a human developer — can pick up any phase and implement it without needing the rest of the conversation history.

## How to use this folder

**Before implementing ANY phase, the agent must read these context files in order:**

1. [`00-PROJECT-OVERVIEW.md`](./00-PROJECT-OVERVIEW.md) — what the product is, who uses it, the core rules.
2. [`01-ARCHITECTURE.md`](./01-ARCHITECTURE.md) — system design, tech stack, repo layout, deployment.
3. [`02-DATA-MODEL.md`](./02-DATA-MODEL.md) — the full database schema (all phases).
4. [`03-COMPLIANCE-AND-GUARDRAILS.md`](./03-COMPLIANCE-AND-GUARDRAILS.md) — alcohol-advertising rules. **Non-negotiable, cross-cutting.**
5. [`04-EXTERNAL-INTEGRATIONS.md`](./04-EXTERNAL-INTEGRATIONS.md) — Meta, TikTok, LLM, POS, events APIs reference.
6. [`05-OWNERSHIP-AND-HANDOVER.md`](./05-OWNERSHIP-AND-HANDOVER.md) — **client owns everything; build for clean handover.** Cross-cutting, binding.
7. [`CONVENTIONS.md`](./CONVENTIONS.md) — coding standards, naming, folder structure, testing.

**Then** open the relevant phase file in [`phases/`](./phases/) and implement it.

## Phase index

| Phase | File | What it delivers | Depends on |
|-------|------|------------------|------------|
| 0 | [`phases/PHASE-0-foundation.md`](./phases/PHASE-0-foundation.md) | Repo, infra, DB, auth skeleton, CI/CD | — |
| 1 | [`phases/PHASE-1-data-foundation.md`](./phases/PHASE-1-data-foundation.md) | Inventory/sales ingestion, catalog, calendars, media library | 0 |
| 2 | [`phases/PHASE-2-decision-and-generation.md`](./phases/PHASE-2-decision-and-generation.md) | Bottle-scoring engine + AI content generation | 1 |
| 3 | [`phases/PHASE-3-internal-dashboard.md`](./phases/PHASE-3-internal-dashboard.md) | Dev approval queue + prompt-a-campaign | 2 |
| 4 | [`phases/PHASE-4-publishing.md`](./phases/PHASE-4-publishing.md) | Meta + TikTok publishing, scheduler, media hosting | 3 |
| 5 | [`phases/PHASE-5-analytics-client-dashboard.md`](./phases/PHASE-5-analytics-client-dashboard.md) | Insights collection, sentiment, attribution, client UI | 4 |
| 6 | [`phases/PHASE-6-engagement-optimization.md`](./phases/PHASE-6-engagement-optimization.md) | Comment handling, A/B learning, feedback loop | 5 |

## Working agreement for the implementing agent

- **Never publish real content in phases 0–3.** Publishing only comes online in Phase 4, and even then it starts in a test/sandbox mode.
- **Human-in-the-loop is permanent, not a training wheel.** No post reaches a platform without passing the approval queue. This is a hard product rule (see `03-COMPLIANCE-AND-GUARDRAILS.md`).
- **Client owns everything; build for handover.** All external accounts, tokens, infra, and secrets live under the client's ownership so the software can be handed over standalone. No agency-only lock-in (see `05-OWNERSHIP-AND-HANDOVER.md`).
- Every phase file ends with **Acceptance Criteria**. A phase is "done" only when all criteria pass.
- If a phase requires a decision not covered here (library choice, minor schema tweak), make a reasonable choice, implement it, and record it in a `DECISIONS.md` at the repo root with a one-line rationale.
- Prefer boring, well-documented libraries over clever ones. This is a regulated-category production app for a paying client.

## Status tracking

Create and maintain a `PROGRESS.md` at the repo root as phases complete. Suggested format:

```
## Phase 0 — Foundation
Status: DONE (2026-08-10)
Notes: Using Cloud SQL Postgres 16, Cloud Run gen2.

## Phase 1 — Data Foundation
Status: IN PROGRESS
```
