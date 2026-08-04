# Phase 3 — Internal Dashboard & Approval Queue

> **Prereq reading:** all context files, especially `03-COMPLIANCE-AND-GUARDRAILS.md` (the checker spec) and `00-PROJECT-OVERVIEW.md` (the two dashboards).
> **Depends on:** Phase 2.
> **Goal:** build the human control room. Every generated draft flows through an approval queue with a hard compliance gate, inline editing, regenerate-with-feedback, an audit trail, and the **prompt-a-campaign** feature. This is the safety layer — it must exist *before* publishing (Phase 4).

## Objective

A dev reviewer can see every pending draft rendered as it will appear per platform, run the compliance check (which blocks approval on failure), edit copy inline, regenerate with feedback, and approve/reject. They can also free-type a campaign prompt and have the AI draft a series for review. All actions are audited. Approved drafts become ready for scheduling (Phase 4), but nothing publishes yet.

## Deliverables

1. Compliance checker (deterministic gate + optional LLM advisory reviewer).
2. Approval queue UI with per-platform preview.
3. Inline editing + regenerate-with-feedback.
4. Approve / reject / request-changes actions, role-aware, fully audited.
5. Optional client-approval second stage (config-driven).
6. Prompt-a-campaign: free-text → AI-drafted multi-post campaign → review.
7. Calendar/scheduling view of the pipeline (schedule slots set here; actual publish in Phase 4).

## Tasks

### Compliance checker (`modules/compliance`)
1. Implement the deterministic checker per `03-COMPLIANCE-AND-GUARDRAILS.md`: age/responsibility present, no health claims, no overconsumption framing, no minor appeal, asset rights cleared, platform-specific (TikTok) checks. Keyword/phrase lists from config.
2. Produce `compliance_report` JSON + set `compliance_status` (`passed`/`failed`). Fail closed on uncertainty.
3. Optional advisory LLM reviewer that adds soft flags (never overrides the deterministic gate).
4. Run the checker automatically when a draft enters review and after every edit/regenerate.
5. **Enforce the gate server-side:** the approve endpoint rejects any draft whose `compliance_status != 'passed'` (never trust the frontend to enforce it).

### Approvals (`modules/approvals`)
6. Status transitions: `draft → pending_dev_review → (pending_client_review) → approved / rejected`. Guard illegal transitions.
7. `approve`, `reject`, `request_changes` endpoints — role-checked (`dev_admin`/`dev_reviewer`; client stage requires `client_admin`). Each writes an `approvals` row and an `audit_log` entry.
8. Inline edit endpoint: patch caption/hashtags/CTA/engagement type/assets; snapshot changed fields into `approvals.edited_fields`; re-run compliance after edit.
9. Regenerate-with-feedback: `POST /post-drafts/{id}/regenerate` takes reviewer feedback, feeds it into the generator (Phase 2) as guidance, replaces the draft copy, re-runs compliance. Store the feedback as a `generation_feedback` seed (used in Phase 6).
10. `needs_manual_asset` handling: reviewer can attach/clear an asset from the library; a draft with `needs_manual_asset=true` and no cleared asset cannot be approved.
11. Optional client stage: if `org_settings.client_approval_required`, dev approval moves the draft to `pending_client_review` instead of `approved`.

### Campaigns / prompt-a-campaign (`modules/approvals` + `modules/generation`)
12. `campaigns` CRUD. `POST /campaigns/prompt` accepts free text ("5-post bourbon series for Super Bowl weekend") → the generator produces N linked drafts (reusing Phase 2 generation with product/theme overrides) → all land in the queue linked to the campaign (`origin='prompted'`).
13. Campaign view: see all drafts in a campaign, approve/reject individually or in bulk, set target dates.

### Scheduling slots (prep for Phase 4)
14. On approval, allow setting `target_date` + a posting time (from `org_settings.posting_windows` defaults, editable). Store intent on the draft; **do not publish** — Phase 4 consumes this to create `publish_jobs`.
15. Calendar view of drafts by date/status (draft, pending, approved, scheduled-intent).

### Internal dashboard UI (`apps/internal-dashboard`)
16. **Approval queue**: list of pending drafts; each card shows per-platform preview (image/carousel/reel thumbnail + caption + first-comment hashtags rendered as each platform shows it).
17. **Compliance panel**: shows each check pass/fail with the matched terms; approve button disabled while failing, with a clear reason.
18. **Editor**: inline edit caption/hashtags/CTA/engagement type; swap/reorder assets; "regenerate with feedback" box.
19. **Prompt-a-campaign** screen: prompt box → generated drafts appear for review.
20. **Calendar** + **audit log** views.
21. Bulk actions (approve/reject multiple), keyboard-friendly for fast review.

## API endpoints (this phase)
- `POST /post-drafts/{id}/check-compliance`
- `POST /post-drafts/{id}/approve`, `/reject`, `/request-changes`
- `PATCH /post-drafts/{id}` (inline edit)
- `POST /post-drafts/{id}/regenerate`
- `POST /post-drafts/{id}/schedule-intent` (set target date/time; no publish)
- `GET/POST /campaigns`, `POST /campaigns/prompt`, `GET /campaigns/{id}`
- `GET /audit-log`

## Acceptance criteria
- [ ] A draft with prohibited wording (e.g. "get wasted") is flagged `failed` and **cannot** be approved via the API or UI.
- [ ] Adding the required responsibility line flips the relevant check to pass; approval then succeeds.
- [ ] Editing a caption re-runs compliance automatically.
- [ ] Regenerate-with-feedback returns revised copy influenced by the feedback and re-checks compliance.
- [ ] A `needs_manual_asset` draft cannot be approved until a cleared asset is attached.
- [ ] Every approve/reject/edit/publish-intent writes an `audit_log` row with actor + timestamp.
- [ ] With `client_approval_required=true`, dev approval routes to `pending_client_review`; a client_admin can then approve.
- [ ] Prompt-a-campaign produces multiple linked drafts from one free-text prompt, all appearing in the queue.
- [ ] Per-platform previews render accurately (IG vs TikTok caption/format differences visible).
- [ ] The approve endpoint enforces the compliance gate server-side (verified by a test that bypasses the UI).

## Out of scope
- Actually publishing to platforms (Phase 4). "Schedule intent" here only records intent.
- Analytics/sentiment (Phase 5).

## Gotchas
- **The compliance gate must be enforced on the server**, not just disabled in the UI. Add a test that calls approve directly on a failing draft and expects rejection.
- Keep the audit log complete — it's the evidence trail for a regulated category.
- Reviewer feedback captured here is training signal for Phase 6; persist it as `generation_feedback` now.
- Make review fast (bulk actions, keyboard shortcuts) — this is a daily human workflow, not an occasional one.
