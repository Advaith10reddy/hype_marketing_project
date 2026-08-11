/**
 * Async plumbing: one Cloud Tasks queue per job type, and the Phase-0 Scheduler job that proves the
 * cron → OIDC → worker path works before anything important depends on it.
 *
 * Retry settings are deliberately patient: Meta and TikTok rate-limit hard, and a publish that retries
 * politely half an hour later is better than one that gives up (`01-ARCHITECTURE.md` § Rate-limit awareness).
 */

resource "google_cloud_tasks_queue" "publish" {
  name     = "${local.name}-publish-${local.suffix}"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 1
    max_concurrent_dispatches = 5
  }

  retry_config {
    max_attempts       = 8
    min_backoff        = "10s"
    max_backoff        = "1800s"
    max_doublings      = 5
    max_retry_duration = "43200s" # 12h — a publish is still useful late; a lost one is not
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_tasks_queue" "insights" {
  name     = "${local.name}-insights-${local.suffix}"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 2
    max_concurrent_dispatches = 10
  }

  retry_config {
    max_attempts  = 5
    min_backoff   = "30s"
    max_backoff   = "600s"
    max_doublings = 4
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_tasks_queue" "generate" {
  name     = "${local.name}-generate-${local.suffix}"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 1
    max_concurrent_dispatches = 3
  }

  retry_config {
    max_attempts  = 3
    min_backoff   = "30s"
    max_backoff   = "300s"
    max_doublings = 2
  }

  depends_on = [google_project_service.required]
}

# Phase 0 wiring check. Phases 2 and 5 add the real "plan the day" and "collect insights" schedules.
resource "google_cloud_scheduler_job" "demo" {
  name        = "${local.name}-demo-${local.suffix}"
  region      = var.region
  description = "Phase 0: proves Cloud Scheduler can reach an OIDC-protected worker endpoint."
  schedule    = "0 * * * *"
  time_zone   = "Etc/UTC"

  attempt_deadline = "60s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/demo"

    headers = {
      "Content-Type"      = "application/json"
      "X-Idempotency-Key" = "scheduler-demo"
    }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 2: the daily "plan the day" run. Scores the catalogue and generates drafts for review.
# Nothing it produces can reach a platform — every draft still needs a human approval.
resource "google_cloud_scheduler_job" "plan_day" {
  name        = "${local.name}-plan-day-${local.suffix}"
  region      = var.region
  description = "Daily draft generation for every active organization."
  schedule    = var.plan_day_schedule
  time_zone   = "Etc/UTC"

  # Generation calls an LLM per draft, so allow room before Scheduler gives up.
  attempt_deadline = "900s"

  retry_config {
    retry_count          = 2
    min_backoff_duration = "60s"
    max_backoff_duration = "600s"
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/plan-day"

    headers = {
      "Content-Type" = "application/json"
    }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 4: the publish tick. Runs often, because a post scheduled for 17:30 should go out at 17:30,
# and every job is individually guarded and idempotent — an empty tick costs nothing.
resource "google_cloud_scheduler_job" "dispatch_due_jobs" {
  name        = "${local.name}-dispatch-jobs-${local.suffix}"
  region      = var.region
  description = "Publishes approved posts whose scheduled time has arrived."
  schedule    = var.dispatch_schedule
  time_zone   = "Etc/UTC"

  # Carousels are seven to nine round trips and Reels need transcoding polls.
  attempt_deadline = "900s"

  retry_config {
    # Publishing is idempotent, but a retry storm is still pointless; the next tick picks it up.
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/dispatch-due-jobs"

    headers = {
      "Content-Type" = "application/json"
    }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 4: token health. A silently expired token means the feed just goes quiet, which is the failure
# mode nobody notices for a week.
resource "google_cloud_scheduler_job" "refresh_tokens" {
  name        = "${local.name}-refresh-tokens-${local.suffix}"
  region      = var.region
  description = "Validates every connected platform account and flips status when a token breaks."
  schedule    = var.token_refresh_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "300s"

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/refresh-tokens"

    headers = {
      "Content-Type" = "application/json"
    }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 5: measure published posts. Runs several times a day because a post's numbers keep changing
# for about a week and the table is a time series — each run appends rather than overwriting.
resource "google_cloud_scheduler_job" "collect_insights" {
  name        = "${local.name}-collect-insights-${local.suffix}"
  region      = var.region
  description = "Collects engagement metrics and follower counts for published posts."
  schedule    = var.insights_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "600s"

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/collect-insights"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 5: pull comments, then classify them. Two jobs rather than one so a slow or failing LLM never
# blocks collection — the comments are safely stored either way.
resource "google_cloud_scheduler_job" "collect_comments" {
  name        = "${local.name}-collect-comments-${local.suffix}"
  region      = var.region
  description = "Pulls comments from published posts."
  schedule    = var.comments_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "600s"

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/collect-comments"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_scheduler_job" "analyze_comments" {
  name        = "${local.name}-analyze-comments-${local.suffix}"
  region      = var.region
  description = "Classifies comment sentiment and intent, flagging those that need a reply."
  schedule    = var.comment_analysis_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "900s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/analyze-comments"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 6: aggregate measured posts into performance signals, then turn them into bounded adjustments.
# Two jobs rather than one, and in that order: the rollups are useful on their own, and if the second
# job fails the client still has its numbers. Both are idempotent — the rollups replace their window and
# the adjustments are recomputed from scratch.
resource "google_cloud_scheduler_job" "compute_rollups" {
  name        = "${local.name}-compute-rollups-${local.suffix}"
  region      = var.region
  description = "Aggregates post insights into performance rollups by theme, format, and posting hour."
  schedule    = var.rollup_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "600s"

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/compute-rollups"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_scheduler_job" "apply_optimization" {
  name        = "${local.name}-apply-optimization-${local.suffix}"
  region      = var.region
  description = "Refreshes the bounded scoring adjustments and the learned generation guidance."
  schedule    = var.optimization_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "600s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/apply-optimization"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Phase 6: draft replies to comments that need one. Suggestions only — a person approves and sends every
# one of them, so this job can never put text in public on its own.
resource "google_cloud_scheduler_job" "draft_replies" {
  name        = "${local.name}-draft-replies-${local.suffix}"
  region      = var.region
  description = "Drafts suggested replies for comments flagged as needing one. Nothing is sent."
  schedule    = var.reply_draft_schedule
  time_zone   = "Etc/UTC"

  # One LLM call per comment, so allow room before Scheduler gives up.
  attempt_deadline = "900s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/draft-replies"
    headers     = { "Content-Type" = "application/json" }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}

# Trigger event discovery before plan-day. The API makes a SerpApi request only when its last successful
# request is at least 48 hours old; a daily trigger gives clean recovery after a failed attempt.
resource "google_cloud_scheduler_job" "refresh_events" {
  name        = "${local.name}-refresh-events-${local.suffix}"
  region      = var.region
  description = "48-hour SerpApi event discovery with hard safety filtering and deduplication."
  schedule    = var.events_refresh_schedule
  time_zone   = "Etc/UTC"

  attempt_deadline = "300s"

  retry_config {
    retry_count          = 3
    min_backoff_duration = "30s"
    max_backoff_duration = "600s"
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/workers/refresh-events"

    headers = {
      "Content-Type" = "application/json"
    }

    oidc_token {
      service_account_email = google_service_account.worker.email
      audience              = local.worker_audience
    }
  }

  depends_on = [google_project_service.required]
}
