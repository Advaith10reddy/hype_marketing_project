# Supabase And Vertex Update

Date: 2026-08-06

The implementation plan now treats Supabase as the deployed Postgres provider and Vertex AI as the
generation provider.

- `DATABASE_URL` is required outside local development. Terraform creates
  `pourcast-database-url-<env>` as a Secret Manager container; add the Supabase pooled asyncpg URL as a
  secret version, set `database_url_available = "true"`, then re-apply Terraform.
- Terraform no longer creates Cloud SQL resources or mounts `/cloudsql` into Cloud Run.
- The backend uses Vertex AI Gemini when `GCP_PROJECT` is configured. Without a project, local
  development and tests use the deterministic fake LLM client.
- Default automation cadence is two auto drafts per organization per day and one auto video draft per
  ISO week.
- The internal prompt-a-campaign UI can override the format for a prompted campaign, including video.
