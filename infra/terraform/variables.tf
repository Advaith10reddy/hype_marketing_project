variable "project_id" {
  type        = string
  description = "Client-owned GCP project id."
}

variable "region" {
  type        = string
  description = "Region for Cloud Run, Vertex AI, Tasks, and Scheduler."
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
  description = "Fully-qualified backend image, e.g. us-central1-docker.pkg.dev/<project>/pourcast/api:<sha>."
  default     = ""
}

variable "database_url_available" {
  type        = string
  description = "Set to true after adding a version to the pourcast-database-url-<env> secret."
  default     = "false"

  validation {
    condition     = contains(["true", "false"], var.database_url_available)
    error_message = "database_url_available must be true or false."
  }
}

variable "cdn_domain" {
  type        = string
  description = "Domain serving media through Cloud CDN. Empty serves media from the bucket directly."
  default     = ""
}

# Authentication is database-backed: the API signs its own access tokens with a Secret Manager value
# (see secrets.tf). There is no external identity provider to configure here.
variable "auth_access_token_ttl_seconds" {
  type        = number
  description = "Lifetime of an access token issued by /auth/login."
  default     = 86400

  validation {
    condition     = var.auth_access_token_ttl_seconds >= 60 && var.auth_access_token_ttl_seconds <= 2592000
    error_message = "auth_access_token_ttl_seconds must be between 60 and 2592000 (30 days)."
  }
}

variable "events_provider" {
  type        = string
  description = "Automated local-events provider: serpapi or none."
  default     = "serpapi"

  validation {
    condition     = contains(["serpapi", "none"], var.events_provider)
    error_message = "events_provider must be serpapi or none."
  }
}

variable "events_api_key_available" {
  type        = string
  description = "Set to true only after adding a version to the pourcast-events-api-key-<env> secret."
  default     = "false"

  validation {
    condition     = contains(["true", "false"], var.events_api_key_available)
    error_message = "events_api_key_available must be true or false."
  }
}

variable "vertex_ai_location" {
  type        = string
  description = "Vertex AI location for Gemini/Imagen/Veo."
  default     = "us-central1"
}

variable "vertex_ai_gemini_model" {
  type        = string
  description = "Gemini model id for copy generation."
  default     = "gemini-2.5-flash"
}

variable "vertex_ai_image_model" {
  type        = string
  description = "Gemini image or Imagen model id for generated still images."
  default     = "gemini-2.5-flash-image"
}

variable "vertex_ai_image_location" {
  type        = string
  description = "Optional Vertex AI location for image generation. Use global for Gemini image models."
  default     = "global"
}

variable "vertex_ai_video_model" {
  type        = string
  description = "Reserved video model id. Leave empty unless a usable video provider is configured."
  default     = ""
}

variable "daily_draft_count" {
  type        = number
  description = "Auto drafts per organization per day."
  default     = 2
}

variable "weekly_video_count" {
  type        = number
  description = "Auto video drafts per organization per ISO week."
  default     = 1
}

variable "weekly_video_weekday" {
  type        = number
  description = "Weekday to force the weekly auto video slot. Monday=0, Sunday=6."
  default     = 6
}

variable "plan_day_schedule" {
  type        = string
  description = "Cron for the daily plan-day generation run."
  default     = "30 6 * * *"
}

variable "dispatch_schedule" {
  type        = string
  description = "Cron for the publish tick."
  default     = "*/15 * * * *"
}

variable "events_refresh_schedule" {
  type        = string
  description = "Daily trigger for local events; the API's 48-hour success gate controls SerpApi calls."
  default     = "0 5 * * *"
}

variable "token_refresh_schedule" {
  type        = string
  description = "Cron for platform token health checks."
  default     = "0 4 * * *"
}

variable "insights_schedule" {
  type        = string
  description = "Cron for engagement collection."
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
  description = "Cron for the performance rollup job."
  default     = "30 3 * * *"
}

variable "optimization_schedule" {
  type        = string
  description = "Cron for refreshing scoring adjustments and learned prompt guidance."
  default     = "0 4 * * *"
}

variable "reply_draft_schedule" {
  type        = string
  description = "Cron for drafting suggested comment replies."
  default     = "20 */6 * * *"
}

variable "media_base_url" {
  type        = string
  description = "Public base URL media is served from. Empty serves from the bucket."
  default     = ""
}

variable "cors_origins" {
  type        = list(string)
  description = "Vercel origins allowed to call the API."
  default     = []
}

variable "min_instances" {
  type        = number
  description = "Cloud Run minimum instances."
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
