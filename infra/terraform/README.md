# infra/terraform

Every GCP resource PourCast uses outside Supabase. The Postgres database is supplied by Supabase via
a `DATABASE_URL` Secret Manager value; Terraform owns Cloud Run, media storage, tasks, schedulers,
Vertex access, and service accounts.

## What It Creates

| Area     | Resources                                                                       |
| -------- | ------------------------------------------------------------------------------- |
| Compute  | Cloud Run service (`api`), Cloud Run jobs (`migrate`, `seed`)                   |
| AI       | Vertex AI API enablement and IAM for Gemini/Imagen/Veo                         |
| Media    | GCS bucket (public-read objects), optional Cloud CDN + managed certificate      |
| Async    | Cloud Tasks queues `publish` / `insights` / `generate`, Cloud Scheduler jobs    |
| Secrets  | Secret Manager containers; generated version only for the encryption KEK        |
| Identity | API + worker service accounts, least-privilege IAM, optional GitHub WIF deploy  |
| Images   | Artifact Registry Docker repository                                             |

## Usage

```bash
cp terraform.tfvars.example staging.tfvars
terraform init \
  -backend-config="bucket=<client-tf-state-bucket>" \
  -backend-config="prefix=pourcast/staging"
terraform plan  -var-file=staging.tfvars
terraform apply -var-file=staging.tfvars
```

First apply works with no image: the service starts on Google's hello container, and CI replaces it on
the first deploy. Terraform ignores image drift afterwards.

## After Apply

1. Add the Supabase pooled asyncpg URL:
   ```bash
   printf '%s' "<supabase-database-url>" | gcloud secrets versions add pourcast-database-url-staging --data-file=-
   ```
2. Set `database_url_available = "true"` in the environment tfvars and apply again.

3. For Westford event discovery, add the client-owned SerpApi key to the
   `pourcast-events-api-key-<env>` secret, set `events_api_key_available = "true"`, and apply again. The
   API's success gate limits SerpApi searches to once per 48 hours.
4. Run the migration job, then the seed job:
   ```bash
   gcloud run jobs execute pourcast-migrate-staging --region us-central1 --wait
   gcloud run jobs execute pourcast-seed-staging    --region us-central1 --wait
   ```
5. If `cdn_domain` is set, point that domain's A record at the `media_cdn_ip` output and wait for the
   managed certificate to go ACTIVE.
6. Put the `api_url` output into both Vercel projects as `NEXT_PUBLIC_API_BASE_URL`.

## Notes

- Terraform state contains the generated token encryption KEK. Keep the state bucket private,
  versioned, and restricted to production operators.
- The Cloud Run service is publicly invocable because browsers call it. Every request is authenticated
  in-app by JWT, and `/workers/*` additionally requires a Google OIDC token belonging to the worker
  service account.
- Vertex model ids are variables so model changes do not require code edits.
