variable "project_id" {
  type        = string
  description = "Client-owned GCP project id (05-OWNERSHIP-AND-HANDOVER.md: the client owns the infrastructure)."
}

variable "region" {
  type        = string
  description = "Region for Cloud Run, Cloud SQL, Tasks, and Scheduler."
  default     = "us-central1"
}

variable "env" {
  type        = string
  description = "Environment name; suffixes every resource."

  validation {
    condition     = contains(["staging", "production"], var.env)
    error_message = "env must be staging or production."
  }
}

variable "api_image" {
  type        = string
  description = "Fully-qualified backend image, e.g. us-central1-docker.pkg.dev/<project>/pourcast/api:<sha>. CI updates this on every deploy."
  default     = ""
}

variable "db_tier" {
  type        = string
  description = "Cloud SQL machine tier. db-f1-micro is fine for staging; size production to the workload."
  default     = "db-f1-micro"
}

variable "db_availability_type" {
  type        = string
  description = "ZONAL or REGIONAL. Use REGIONAL in production."
  default     = "ZONAL"
}

variable "db_deletion_protection" {
  type        = bool
  description = "Block accidental deletion of the database instance."
  default     = true
}

variable "cdn_domain" {
  type        = string
  description = "Domain serving media through Cloud CDN (must be client-owned or transferable — Meta/TikTok pull media from these URLs). Empty disables the load balancer and serves media from the bucket directly."
  default     = ""
}

variable "auth_jwks_url" {
  type        = string
  description = "Auth provider JWKS endpoint. Public information, not a secret."
  default     = ""
}

variable "auth_issuer" {
  type        = string
  description = "Expected `iss` claim."
  default     = ""
}

variable "auth_audience" {
  type        = string
  description = "Expected `aud` claim; must match the Clerk JWT template's audience."
  default     = "pourcast-api"
}

variable "events_provider" {
  type        = string
  description = "Local-events provider: ticketmaster, eventbrite, or none (Phase 1)."
  default     = "none"

  validation {
    condition     = contains(["ticketmaster", "eventbrite", "none"], var.events_provider)
    error_message = "events_provider must be ticketmaster, eventbrite, or none."
  }
}

variable "events_api_key_available" {
  type        = string
  description = <<-EOT
    Set to true only after adding a version to the pourcast-events-api-key-<env> secret. Cloud Run
    cannot start a revision that references a secret with no versions, so the env var stays unwired
    until the key actually exists.
  EOT
  default     = "false"
}

variable "events_refresh_schedule" {
  type        = string
  description = "Cron for the daily local-events refresh, in the schedule's time zone."
  default     = "0 9 * * *"
}

variable "llm_api_key_available" {
  type        = string
  description = <<-EOT
    Set to true only after adding a version to the pourcast-llm-api-key-<env> secret. Cloud Run
    cannot start a revision referencing a secret with no versions. Until then generation falls back
    to the deterministic fake client, which produces drafts but not real copy.
  EOT
  default     = "false"
}

variable "llm_model" {
  type        = string
  description = "Model id for content generation (Phase 2)."
  default     = "gpt-4o-mini"
}

variable "plan_day_schedule" {
  type        = string
  description = "Cron for the daily 'plan the day' generation run, in the schedule's time zone."
  default     = "30 6 * * *"
}

variable "dispatch_schedule" {
  type        = string
  description = "Cron for the publish tick. Every 15 minutes keeps scheduled posts close to their slot."
  default     = "*/15 * * * *"
}

variable "token_refresh_schedule" {
  type        = string
  description = "Cron for platform token health checks."
  default     = "0 4 * * *"
}

variable "insights_schedule" {
  type        = string
  description = "Cron for engagement collection. Every four hours covers the 1h/24h/7d readings."
  default     = "15 */4 * * *"
}

variable "comments_schedule" {
  type        = string
  description = "Cron for comment collection."
  default     = "45 */6 * * *"
}

variable "comment_analysis_schedule" {
  type        = string
  description = "Cron for comment sentiment/intent classification."
  default     = "0 */6 * * *"
}

variable "rollup_schedule" {
  type        = string
  description = "Cron for the performance rollup job (Phase 6). Nightly is plenty — these are 90-day averages."
  default     = "30 3 * * *"
}

variable "optimization_schedule" {
  type        = string
  description = <<-EOT
    Cron for refreshing the scoring adjustments and learned prompt guidance. Runs after the rollups and
    before the morning planning run, so a day's planning uses that morning's figures.
  EOT
  default     = "0 4 * * *"
}

variable "reply_draft_schedule" {
  type        = string
  description = "Cron for drafting suggested comment replies. Suggestions only; a human sends them."
  default     = "20 */6 * * *"
}

variable "media_base_url" {
  type        = string
  description = "Public base URL media is served from (the CDN domain). Empty serves from the bucket."
  default     = ""
}

variable "cors_origins" {
  type        = list(string)
  description = "Vercel origins allowed to call the API (the two dashboards)."
  default     = []
}

variable "min_instances" {
  type        = number
  description = "Cloud Run minimum instances. 1 in production avoids cold starts on scheduled jobs."
  default     = 0
}

variable "max_instances" {
  type    = number
  default = 10
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to deploy via Workload Identity Federation. Empty skips WIF setup."
  default     = ""
}

variable "labels" {
  type        = map(string)
  description = "Labels applied to every resource that supports them."
  default = {
    app     = "pourcast"
    managed = "terraform"
  }
}
