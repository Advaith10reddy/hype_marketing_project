# 05 — Ownership & Handover

> **Read this alongside the compliance rules — it is equally binding.** The contract states that (a) we use the **client's** business account, not our own, and (b) if our service is no longer required, we must hand over **standalone software** and walk away. Every ownership and infrastructure decision in this project is made to preserve that exit path. When a design choice trades a little short-term convenience for clean handover, choose handover.

## The core principle

**The client owns everything. We operate it during the engagement as revocable collaborators.** Handover should be "remove the agency's access and hand over the repo + runbooks" — never "untangle the agency from the system."

## Ownership matrix

| Asset | Owner | Our access during engagement | On handover |
|-------|-------|------------------------------|-------------|
| Meta Developer App | **Client** (created under client's Facebook account) | Added as developer/admin | Our role removed; app keeps working |
| Meta Business verification | **Client's** Business Manager | — (client handles) | Unaffected |
| Instagram Business acct + FB Page | **Client** | Admin via client's Business Manager | Our admin access removed |
| Meta System User + token | **Client's** Business Manager | We generate/manage the token | Token & System User stay with client |
| TikTok developer account + app | **Client** | Collaborator | Our access removed |
| Verified CDN domain (for `PULL_FROM_URL`) | **Client-owned or transferable** | We configure | Stays valid for client |
| GCP project (Cloud Run, Cloud SQL, GCS/CDN, Tasks, Scheduler, Secret Manager) | **Client** (preferred) | IAM members | Our IAM removed |
| Vercel org + projects | **Client** (preferred) | Members | Our membership removed |
| Source code repo | **Client** (or transferred at exit) | Contributors | Ownership transferred |
| LLM / events / creative-renderer API keys | **Client billing account** (preferred) | Keys in client's Secret Manager | Unaffected |
| Domain names, privacy-policy URL | **Client** | We set up | Stays with client |

If anything above cannot start under the client's ownership for a practical reason, it must be **reproducible via Terraform** and listed in the handover runbook as an item to migrate. Record the exception in `DECISIONS.md`.

## What "standalone software" means (definition of the deliverable)

The handed-over system must:
1. **Run with zero agency dependencies** — no agency personal accounts, no agency-only API keys, no services only we can access.
2. **Be operable by the client** — the internal/operator dashboard (approval queue, prompt-a-campaign, publishing controls, audit) is theirs to run. Roles reassign from our staff to theirs.
3. **Be reproducible** — Terraform (`infra/terraform/`) stands the whole stack up in a fresh GCP project; documented steps deploy the frontends to the client's Vercel org.
4. **Be documented** — this `docs/` folder plus an operations runbook and a handover runbook (below) are part of the deliverable.
5. **Keep publishing under human approval** — the compliance gate and approval workflow remain; the client's designated reviewer takes over the reviewer role.

## Design rules this imposes on every phase

- **No agency-only secrets in code or config.** Every key/token resolves from the **client-owned** Secret Manager. (Phase 0 sets this up; later phases only add entries.)
- **Credentials belong to client-owned accounts.** Meta System User token from the client's Business Manager; TikTok tokens from the client's app. (Phases 0 & 4.)
- **Infrastructure as code.** GCP resources defined in Terraform so they can be recreated/migrated. (Phase 0, extended as phases add resources.)
- **No hidden manual setup.** Anything done by hand in a console must be captured in Terraform or the runbook. If you click it, document it.
- **Third-party services must be swappable and client-billable.** The LLM client, events provider, and creative renderer sit behind interfaces (already required in `04`); their keys live in the client's account.
- **Data is exportable.** The client can take a full Postgres dump + the GCS media bucket at any time. No proprietary lock-in formats.
- **Roles are transferable.** The `dev_admin`/`dev_reviewer` roles can be reassigned to client staff without code changes.

## Handover runbook (build this as `HANDOVER.md` at the repo root, keep it current)

The runbook should let a competent operator take over. Minimum contents:

1. **Account inventory** — every account/app/token with its owner and where it lives (fill in the matrix above with real IDs, stored securely, not in the repo).
2. **Access removal checklist** — exact steps to remove agency IAM/members/collaborators from GCP, Vercel, Meta Developer App, TikTok, and the repo.
3. **Credential rotation** — steps to rotate the Meta System User token, TikTok tokens, and all third-party API keys after our access is removed (rotate everything on exit as a security baseline).
4. **Stand-up-from-scratch** — `terraform apply` in the client's project + frontend deploy steps + DB migrate/seed, producing a working stack.
5. **Operations runbook** — how to run the daily flow, approve posts, handle a failed publish, refresh tokens, read logs, and respond to platform-account errors.
6. **Data export** — how to take a Postgres dump and copy the media bucket.
7. **Support contacts / dependencies** — every external dependency and where its billing/keys live.

## Exit checklist (executed when the engagement ends)

- [ ] Repo ownership transferred to the client; agency contributors removed.
- [ ] Agency IAM removed from the client's GCP project; agency members removed from the client's Vercel org.
- [ ] Agency developer/admin role removed from the client's Meta Developer App and Business Manager.
- [ ] Agency access removed from the client's TikTok developer account.
- [ ] All tokens and third-party API keys rotated to values only the client holds.
- [ ] Reviewer/approver roles reassigned from agency staff to client staff.
- [ ] `HANDOVER.md` verified accurate; client walked through the operations runbook.
- [ ] Client confirms they can stand up, deploy, and operate the system unaided.
- [ ] Final Postgres dump + media bucket copy handed over (or confirmed already in client's account).

## Notes / caveats

- If a shared piece (e.g. a single Meta Developer App used only for this client) was ever set up under agency ownership by mistake, migrating an app's ownership after the fact is painful — **get ownership right at creation time.** This is why the client creates the developer app under their Facebook account from the start.
- Business verification is tied to the client's Business Manager (they're handling it) — nothing about that should route through an agency entity.
- Keep real account IDs, tokens, and secrets **out of the repo and out of these docs** — the runbook references where they live (Secret Manager / the client's password manager), not the values themselves.
