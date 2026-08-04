# Phase 6 — Engagement Loop & Optimization

> **Prereq reading:** all context files, especially `02-DATA-MODEL.md` (Phase 6 tables) and `03-COMPLIANCE-AND-GUARDRAILS.md`.
> **Depends on:** Phase 5 (need insights + comments flowing).
> **Goal:** make the system get better over time — assist/handle comment replies, learn which themes/types/times perform best, and feed that learning back into the decision engine (Phase 2) and generation prompts. Close the flywheel.

## Objective

The platform now (a) helps us respond to comments quickly and appropriately, (b) aggregates performance into signals, and (c) uses those signals to bias future product selection, post-type choice, posting times, and copy — all still under human approval and compliance.

## Deliverables

1. Comment reply assistance (suggested replies; human-approved sending; compliance-checked).
2. Performance rollups by theme / post_type / engagement_type / posting_hour / category.
3. Feedback loop into the decision engine's scoring weights.
4. Feedback loop into generation prompts (from human edits/rejections captured since Phase 3).
5. Posting-time and theme optimization surfaced to reviewers/clients.

## Tasks

### Comment reply assistance (`modules/analytics` + `modules/generation`)
1. For `needs_reply` comments, `LLMClient.suggest_reply` drafts a reply (brand voice, compliant, no health/overconsumption claims, age-aware). Comment text stays **untrusted input**.
2. Route suggested replies through a lightweight approval step (reuse the approval/audit pattern) — a human approves before anything is sent. Sending uses the platform comment-reply API (Meta comments; TikTok where supported).
3. Run replies through the compliance checker too (they're public content).
4. Track `replied=true` and audit who sent what.

### Performance rollups (`modules/analytics`)
5. Scheduled job computes `performance_rollups`: average engagement rate / reach by theme, post_type, engagement_type, posting_hour, product_category over rolling windows, with sample sizes.
6. Expose rollups to both dashboards ("Tequila Tuesday outperforms Wine Myth Monday by X%", "carousels beat single images", "best posting time ≈ 7pm local").

### Feedback into decisioning (`modules/decisioning`)
7. Use rollups to **adjust scoring weights / add signals**: bias toward higher-performing themes, post types, and categories; incorporate best-time-of-day into posting-window suggestions.
8. Keep it explainable and bounded — adjustments are transparent factors, not a black box; a human can see and override them. Never let optimization override compliance or the cooldown/variety rules.

### Feedback into generation (`modules/generation`)
9. Aggregate `generation_feedback` (human edits/rejections from Phase 3): recurring edits (tone, length, phrasing) become prompt refinements or few-shot examples; recurring compliance rejections tighten generation guidance.
10. Version prompt changes (`prompt_version`) and track whether approval-without-edits rate improves over time (the quality flywheel metric).

### A/B experimentation (optional, if volume allows)
11. Lightweight experiments: vary hook/caption style or post type for similar products and compare engagement via rollups. Only meaningful once post volume is sufficient; keep it simple.

### Dashboard surfacing
12. Internal: an "insights & learning" view — what's working, current scoring adjustments, approval-without-edit rate trend.
13. Client: a digestible "what's working" summary (best themes/types/times) in plain language.

## API endpoints (this phase)
- `GET /comments/{id}/suggest-reply`, `POST /comments/{id}/reply` (approved send)
- `GET /performance/rollups` (filter by dimension)
- `GET /optimization/scoring-adjustments`
- Workers: `POST /workers/compute-rollups`, `POST /workers/apply-optimization`

## Acceptance criteria
- [ ] For a `needs_reply` comment, a compliant suggested reply is generated and can only be sent after human approval; the send is audited and marks `replied=true`.
- [ ] Suggested replies pass through the compliance checker.
- [ ] `performance_rollups` populate and correctly rank themes/post types/times with sample sizes.
- [ ] Scoring adjustments derived from rollups are visible, explainable, and overridable — and never bypass compliance or the product cooldown.
- [ ] Generation prompt refinements are versioned; the approval-without-edits rate is tracked over time.
- [ ] Both dashboards surface a clear "what's working" summary.
- [ ] Comment text cannot inject instructions into reply generation (prompt-injection test passes).

## Out of scope
- Paid ads / boosting (explicitly excluded for alcohol; not in this project).
- Fully autonomous replying or posting — human approval remains mandatory.

## Gotchas
- Optimization must **never override compliance, variety/cooldown, or human approval**. It only nudges within safe bounds.
- Small sample sizes mislead — require a minimum sample before acting on a rollup signal.
- Keep the learning explainable; the client and reviewers should understand *why* the system is favoring something.
- Public replies are public content — treat them with the same compliance rigor as posts.
