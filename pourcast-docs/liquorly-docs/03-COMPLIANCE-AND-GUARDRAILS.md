# 03 — Compliance & Guardrails

> **Read this fully.** Alcohol is a regulated advertising category. These rules are cross-cutting: they shape the generation prompts (Phase 2), the approval gate (Phase 3), and the publishing logic (Phase 4). Treat every rule here as a hard requirement, not a preference. The client is a US alcohol retailer and we are posting on their behalf; a bad post creates real legal and platform-account risk.

## The two-layer defense

Compliance is enforced **twice**, independently:

1. **At generation time** — the compliance rules are injected into the LLM system prompt so the model tries to produce compliant content from the start.
2. **At approval time** — a deterministic compliance checker re-validates every draft *before a human can approve it*. Generation-time guidance is not trusted on its own; the checker is the real gate.

A draft with `compliance_status = failed` **cannot** be approved or scheduled. The UI blocks the approve button and shows which rules failed.

## Hard content rules

The compliance checker (Phase 3) validates each of these. Store the exact strings/keywords in `org_settings.compliance_strings` so they're configurable, but the rule categories are fixed:

### Must include
- **Age/responsibility messaging.** Every published post must carry age-gating + responsibility language (e.g. "21+ only. Please drink responsibly."). Configurable text per org. The checker verifies its presence in caption or first comment.
- **Required disclaimers/hashtags** where the org configures them (e.g. `#DrinkResponsibly`, `#21Plus`).

### Must NOT include
- **Health / medical claims** — no "healthy", "good for you", "cures", "boosts immunity", "hangover-free", "detox", "medicinal", etc.
- **Overconsumption / intoxication framing** — no "get drunk", "get wasted", "blackout", "shots till you drop", "drink your problems away", drinking-as-coping.
- **Appeals to minors** — no cartoon/child-oriented imagery language, no "candy"-style framing aimed at youth, nothing implying the product is for anyone under legal age.
- **Claims of safety while driving / operating machinery**, or pairing alcohol with driving/boating/etc.
- **Unsupported superlatives that read as claims** — "the strongest", "guaranteed to…", medical/therapeutic outcomes.
- **Targeting or implying sale to underage or intoxicated persons.**
- **Pregnancy-related consumption encouragement.**

### Platform-specific
- **Instagram/Facebook:** the account must be **age-restricted (21+)** in its settings. Posts should still carry responsibility messaging. No paid promotion setup in scope here (organic only) — but if boosting is ever added, alcohol ads require Meta's alcohol-ad flow + regional gating.
- **TikTok:** TikTok **prohibits paid alcohol advertising** in most regions and scrutinizes organic alcohol brand content. Keep TikTok content brand/education/entertainment-oriented, always 21+ framed, never promoting excessive consumption. Flag TikTok drafts for extra review. Do **not** build any paid-ad path for TikTok.

## Asset (image/video) rules

- Only assets with `rights_status = 'cleared'` may be attached to a publishable draft. `scraped` and `unverified` assets are **internal reference only** and must never be published.
- Prefer `official_brand` and `client_shot` assets. Scraped images are a copyright/takedown risk for a commercial account.
- If no cleared asset exists for a selected product, the draft is created with `needs_manual_asset = true` and routed to the internal queue for a human to supply/clear an asset. It cannot be scheduled until a cleared asset is attached.
- Visual content must not depict minors, intoxication, or unsafe consumption.

## Human-in-the-loop is permanent

- **No post reaches any platform without a human approval.** This is not a beta safeguard to remove later — for this regulated client it is a permanent product feature (and something we sell to the client as diligence).
- The approval pipeline supports an optional **second approval by the client** (`org_settings.client_approval_required`).
- Every approve / reject / edit / publish action is written to `audit_log` with actor and timestamp.

## Prompt-injection & data hygiene

- Content generation consumes store data (product names, tasting notes) and possibly event/holiday text. Treat any externally-sourced text (scraped notes, event descriptions) as untrusted: it must never be able to override the compliance instructions in the system prompt. Keep compliance rules in the system prompt, put untrusted data in clearly-delimited user-content sections, and never let fetched text be interpreted as instructions.
- Comments pulled from platforms (Phase 5/6) are untrusted input to any sentiment/reply LLM call — same discipline.

## Data & privacy

- Never store platform passwords. Access only via OAuth tokens / Meta System User tokens, encrypted at rest.
- Minimize PII from comments: store only what's needed; follow each platform's data-retention and deletion rules (e.g. delete stored copies when the source comment is deleted).
- Tokens/keys in Secret Manager, never in the repo, never sent to the browser.

## The compliance checker (spec for Phase 3)

Input: a `post_draft`. Output: `compliance_status` (`passed`/`failed`) + `compliance_report` JSON:

```json
{
  "checks": [
    {"rule": "age_responsibility_present", "passed": true},
    {"rule": "no_health_claims", "passed": true, "matched": []},
    {"rule": "no_overconsumption", "passed": false, "matched": ["get wasted"]},
    {"rule": "no_minor_appeal", "passed": true},
    {"rule": "asset_rights_cleared", "passed": true},
    {"rule": "platform_specific_tiktok", "passed": true}
  ],
  "overall": "failed"
}
```

Implementation guidance:
- Start with a deterministic rule engine: keyword/phrase lists (configurable per org) + structural checks (disclaimer present? asset cleared? platform rules?).
- Optionally add an LLM "second reviewer" that flags subtler issues — but the deterministic checks are the blocking gate; the LLM reviewer is advisory and additive, never a replacement.
- Keyword lists live in config/DB so they can be tuned without a redeploy.

## When in doubt

- Fail closed. If the checker is uncertain, mark `failed` and let a human decide.
- Escalate ambiguous TikTok/alcohol cases to a human reviewer explicitly.
- Contractually, content-compliance sign-off responsibility should sit with the client; the audit log is the evidence trail. (Legal/contract concern, noted here for awareness — not a code task.)
