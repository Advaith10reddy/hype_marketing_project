/**
 * Cloud Run: the API service, plus migration and seed jobs that run the same image.
 *
 * The service is publicly reachable because the two Vercel dashboards call it from the browser.
 * Worker endpoints are protected inside the application by Google OIDC verification.
 */

locals {
  image = var.api_image != "" ? var.api_image : "us-docker.pkg.dev/cloudrun/container/hello"

  app_env = {
    ENV                      = var.env
    LOG_LEVEL                = var.env == "production" ? "INFO" : "DEBUG"
    GCP_PROJECT              = var.project_id
    GCP_REGION               = var.region
    MEDIA_BUCKET             = google_storage_bucket.media.name
    CORS_ORIGINS             = join(",", var.cors_origins)

    AUTH_ACCESS_TOKEN_TTL_SECONDS = tostring(var.auth_access_token_ttl_seconds)
    TASKS_LOCATION           = var.region
    TASKS_QUEUE_PUBLISH      = google_cloud_tasks_queue.publish.name
    TASKS_QUEUE_INSIGHTS     = google_cloud_tasks_queue.insights.name
    TASKS_QUEUE_GENERATE     = google_cloud_tasks_queue.generate.name
    WORKER_SERVICE_ACCOUNT   = google_service_account.worker.email
    WORKER_OIDC_AUDIENCE     = local.worker_audience
    MEDIA_BASE_URL           = var.media_base_url != "" ? var.media_base_url : "https://storage.googleapis.com/${google_storage_bucket.media.name}"
    EVENTS_PROVIDER          = var.events_provider
    EVENTS_REFRESH_HOURS     = "48"
    EVENTS_SEARCH_LOCATION   = "Westford, Massachusetts, United States"
    EVENTS_TIMEZONE          = "America/New_York"
    VERTEX_AI_LOCATION       = var.vertex_ai_location
    VERTEX_AI_GEMINI_MODEL   = var.vertex_ai_gemini_model
    VERTEX_AI_IMAGE_LOCATION = var.vertex_ai_image_location
    VERTEX_AI_IMAGE_MODEL    = var.vertex_ai_image_model
    VERTEX_AI_VIDEO_MODEL    = var.vertex_ai_video_model
    VERTEX_OUTPUT_BUCKET     = google_storage_bucket.media.name
    DAILY_DRAFT_COUNT        = tostring(var.daily_draft_count)
    WEEKLY_VIDEO_COUNT       = tostring(var.weekly_video_count)
    WEEKLY_VIDEO_WEEKDAY     = tostring(var.weekly_video_weekday)
  }

  secret_env = {
    ENCRYPTION_KEY    = google_secret_manager_secret.app["encryption-key"].secret_id
    AUTH_TOKEN_SECRET = google_secret_manager_secret.app["auth-token-secret"].secret_id
  }

  optional_secret_env = merge(
    var.database_url_available == "true" ? {
      DATABASE_URL = google_secret_manager_secret.app["database-url"].secret_id
    } : {},
    var.events_api_key_available == "true" ? {
      SERPAPI_API_KEY = google_secret_manager_secret.app["events-api-key"].secret_id
    } : {},
  )

  all_secret_env = merge(local.secret_env, local.optional_secret_env)
}

resource "google_cloud_run_v2_service" "api" {
  name     = "${local.name}-api-${local.suffix}"
  location = var.region
  labels   = local.labels

  deletion_protection = var.env == "production"
  ingress             = "INGRESS_TRAFFIC_ALL"
  custom_audiences    = [local.worker_audience]

  template {
    service_account = google_service_account.api.email

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = local.image

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      dynamic "env" {
        for_each = local.app_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.all_secret_env
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 6
      }

      liveness_probe {
        http_get {
          path = "/healthz"
        }
        period_seconds = 30
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].containers[0].image, client, client_version]
  }

  depends_on = [
    google_project_service.required,
    google_secret_manager_secret_version.encryption_key,
    google_secret_manager_secret_iam_member.api_secret_access,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_job" "migrate" {
  name     = "${local.name}-migrate-${local.suffix}"
  location = var.region
  labels   = local.labels

  deletion_protection = false

  template {
    template {
      service_account = google_service_account.api.email
      max_retries     = 0
      timeout         = "900s"

      containers {
        image   = local.image
        command = ["alembic"]
        args    = ["upgrade", "head"]

        dynamic "env" {
          for_each = local.app_env
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = local.all_secret_env
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
}

resource "google_cloud_run_v2_job" "seed" {
  name     = "${local.name}-seed-${local.suffix}"
  location = var.region
  labels   = local.labels

  deletion_protection = false

  template {
    template {
      service_account = google_service_account.api.email
      max_retries     = 0
      timeout         = "600s"

      containers {
        image   = local.image
        command = ["python"]
        args    = ["-m", "app.seeds.seed"]

        dynamic "env" {
          for_each = local.app_env
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = local.all_secret_env
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
}
