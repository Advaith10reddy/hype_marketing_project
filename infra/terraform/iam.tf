/**
 * Service accounts. Least privilege: the API can read its own secrets, reach its own database, and
 * write to its own bucket — nothing else. The worker identity exists only to call `/workers/*`.
 */

resource "google_service_account" "api" {
  account_id   = "${local.name}-api-${local.suffix}"
  display_name = "PourCast API (Cloud Run) — ${var.env}"

  depends_on = [google_project_service.required]
}

resource "google_service_account" "worker" {
  account_id   = "${local.name}-worker-${local.suffix}"
  display_name = "PourCast worker caller (Tasks + Scheduler) — ${var.env}"
  description  = "Identity Cloud Tasks and Cloud Scheduler use to invoke /workers/* with an OIDC token."

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "api_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "api_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "api_error_reporter" {
  project = var.project_id
  role    = "roles/errorreporting.writer"
  member  = "serviceAccount:${google_service_account.api.email}"
}

# Phase 4 enqueues publish jobs from request handlers.
resource "google_project_iam_member" "api_tasks_enqueuer" {
  project = var.project_id
  role    = "roles/cloudtasks.enqueuer"
  member  = "serviceAccount:${google_service_account.api.email}"
}

# Needed so the API can mint OIDC tokens for the tasks it creates.
resource "google_service_account_iam_member" "api_impersonates_worker" {
  service_account_id = google_service_account.worker.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${google_service_account.api.email}"
}

resource "google_storage_bucket_iam_member" "api_media_admin" {
  bucket = google_storage_bucket.media.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "api_secret_access" {
  for_each = google_secret_manager_secret.app

  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

# --- Deploy identity (GitHub Actions via Workload Identity Federation) --------
# No service-account keys anywhere: CI authenticates with a short-lived federated token.

resource "google_service_account" "deployer" {
  count = var.github_repo == "" ? 0 : 1

  account_id   = "${local.name}-deployer-${local.suffix}"
  display_name = "PourCast CI deployer — ${var.env}"

  depends_on = [google_project_service.required]
}

resource "google_iam_workload_identity_pool" "github" {
  count = var.github_repo == "" ? 0 : 1

  workload_identity_pool_id = "${local.name}-github-${local.suffix}"
  display_name              = "GitHub Actions"

  depends_on = [google_project_service.required]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  count = var.github_repo == "" ? 0 : 1

  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }
  # Only this repository may assume the deploy identity.
  attribute_condition = "assertion.repository == \"${var.github_repo}\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "deployer_wif" {
  count = var.github_repo == "" ? 0 : 1

  service_account_id = google_service_account.deployer[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repository/${var.github_repo}"
}

resource "google_project_iam_member" "deployer_roles" {
  for_each = var.github_repo == "" ? toset([]) : toset([
    "roles/run.developer",
    "roles/artifactregistry.writer",
    "roles/iam.serviceAccountUser",
  ])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.deployer[0].email}"
}
