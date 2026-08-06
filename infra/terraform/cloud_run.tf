/**
 * Cloud Run: the API service, plus migration and seed jobs that run the same image.
 *
 * The service is publicly reachable because the two Vercel dashboards call it from the browser.
 * `/workers/*` is protected inside the application by OIDC verification against the worker service
 * account (`app/core/worker_auth.py`) — that is the security boundary, not network reachability.
 */

locals {
  # Lets `terraform apply` succeed on a fresh project before any image exists. CI then deploys the real
  # one; `ignore_changes` below stops Terraform from reverting it.
  image = var.api_image != "" ? var.api_image : "us-docker.pkg.dev/cloudrun/container/hello"

  db_env = {
    CLOUD_SQL_CONNECTION_NAME = google_sql_database_instance.main.connection_name
    DB_USER                   = google_sql_user.app.name
    DB_NAME                   = google_sql_database.app.name
  }

  app_env = merge(local.db_env, {
    ENV                    = var.env
    LOG_LEVEL              = var.env == "production" ? "INFO" : "DEBUG"
    GCP_PROJECT            = var.project_id
    GCP_REGION             = var.region
    MEDIA_BUCKET           = google_storage_bucket.media.name
    AUTH_JWKS_URL          = var.auth_jwks_url
    AUTH_ISSUER            = var.auth_issuer
    AUTH_AUDIENCE          = var.auth_audience
    CORS_ORIGINS           = join(",", var.cors_origins)
    TASKS_LOCATION         = var.region
    TASKS_QUEUE_PUBLISH    = google_cloud_tasks_queue.publish.name
    TASKS_QUEUE_INSIGHTS   = google_cloud_tasks_queue.insights.name
    TASKS_QUEUE_GENERATE   = google_cloud_tasks_queue.generate.name
    WORKER_SERVICE_ACCOUNT = google_service_account.worker.email
    WORKER_OIDC_AUDIENCE   = local.worker_audience
    # Phase 1
    MEDIA_BASE_URL  = var.media_base_url != "" ? var.media_base_url : "https://storage.googleapis.com/${google_storage_bucket.media.name}"
    EVENTS_PROVIDER = var.events_provider
    # Phase 2
    LLM_MODEL = var.llm_model
  })

  # Secrets Terraform created a version for, so a revision can always start.
  secret_env = {
    DB_PASSWORD    = google_secret_manager_secret.app["db-password"].secret_id
    ENCRYPTION_KEY = google_secret_manager_secret.app["encryption-key"].secret_id
  }

  # Wired in only once a human has added the key (see variables.tf).
  optional_secret_env = merge(
    var.events_api_key_available == "true" ? {
      TICKETMASTER_API_KEY = google_secret_manager_secret.app["events-api-key"].secret_id
    } : {},
    var.llm_api_key_available == "true" ? {
      LLM_API_KEY = google_secret_manager_secret.app["llm-api-key"].secret_id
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

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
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

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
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
    # CI deploys images with `gcloud run deploy`; Terraform owns everything except which image is live.
    ignore_changes = [template[0].containers[0].image, client, client_version]
  }

  depends_on = [
    google_project_service.required,
    google_secret_manager_secret_version.db_password,
    google_secret_manager_secret_version.encryption_key,
    google_secret_manager_secret_iam_member.api_secret_access,
  ]
}

# The dashboards call this from the browser; requests are authenticated by JWT inside the application.
resource "google_cloud_run_v2_service_iam_member" "public" {
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- Jobs: same image, different command -------------------------------------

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

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.main.connection_name]
        }
      }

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

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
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

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.main.connection_name]
        }
      }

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

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image, client, client_version]
  }
}
