# infra/terraform

Every GCP resource PourCast uses. This exists so the whole stack can be recreated in a **fresh
client-owned project** — that reproducibility is the handover deliverable, not a nice-to-have
(`05-OWNERSHIP-AND-HANDOVER.md`).

**Rule: if you click it in the console, add it here.**

## What it creates

| Area     | Resources                                                                                |
| -------- | ---------------------------------------------------------------------------------------- |
| Compute  | Cloud Run service (`api`), Cloud Run jobs (`migrate`, `seed`)                            |
| Data     | Cloud SQL Postgres 16 + database + user, automated backups, PITR                         |
| Media    | GCS bucket (public-read objects), optional Cloud CDN + managed certificate               |
| Async    | Cloud Tasks queues `publish` / `insights` / `generate`, Cloud Scheduler demo job         |
| Secrets  | Secret Manager containers for every credential; versions for the DB password and the KEK |
| Identity | API + worker service accounts, least-privilege IAM, optional GitHub WIF deploy identity  |
| Images   | Artifact Registry Docker repository                                                      |

## Usage

```bash
cp terraform.tfvars.example staging.tfvars    # fill in; never commit
terraform init \
  -backend-config="bucket=<client-tf-state-bucket>" \
  -backend-config="prefix=pourcast/staging"
terraform plan  -var-file=staging.tfvars
terraform apply -var-file=staging.tfvars
```

Production uses the same module with `production.tfvars` and a different state prefix.

First apply works with no image: the service starts on Google's hello container, and CI replaces it on
the first deploy. Terraform ignores image drift afterwards, so `gcloud run deploy` from CI is not
reverted by the next `terraform apply`.

## After apply

1. Add the real secret values (they must never enter Terraform state or the repo):
   ```bash
   printf '%s' "<anthropic-key>" | gcloud secrets versions add pourcast-llm-api-key-staging --data-file=-
   ```
2. Run the migration job, then the seed job:
   ```bash
   gcloud run jobs execute pourcast-migrate-staging --region us-central1 --wait
   gcloud run jobs execute pourcast-seed-staging    --region us-central1 --wait
   ```
3. If `cdn_domain` is set, point that domain's A record at the `media_cdn_ip` output and wait for the
   managed certificate to go ACTIVE.
4. Put the `api_url` output into both Vercel projects as `NEXT_PUBLIC_API_BASE_URL`.

## Notes

- **The database password and the token KEK are generated here**, so Terraform state contains them.
  Keep the state bucket private, versioned, and restricted to the people who already have production
  access. Both are rotatable — see `HANDOVER.md` § 3.
- **The Cloud Run service is publicly invocable** because browsers call it. Every request is
  authenticated in-app by JWT, and `/workers/*` additionally requires a Google OIDC token belonging to
  the worker service account.
- **Cloud SQL has no authorized networks.** Access is through the Google-managed proxy only, which is
  what Cloud Run's `/cloudsql` socket uses.
- `db_deletion_protection` defaults to on. Turning it off to destroy a production database should feel
  deliberate.
