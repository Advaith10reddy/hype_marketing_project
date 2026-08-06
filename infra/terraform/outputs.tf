output "api_url" {
  description = "Cloud Run service URL. This is NEXT_PUBLIC_API_BASE_URL for both Vercel projects."
  value       = google_cloud_run_v2_service.api.uri
}

output "media_bucket" {
  description = "Media bucket. Published assets must be publicly readable here — platforms pull from URLs."
  value       = google_storage_bucket.media.name
}

output "media_cdn_ip" {
  description = "Point the CDN domain's A record at this address (empty when cdn_domain is unset)."
  value       = var.cdn_domain == "" ? "" : google_compute_global_address.media[0].address
}

output "artifact_registry_repo" {
  description = "Docker repository for the backend image."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.containers.repository_id}"
}

output "api_service_account" {
  value = google_service_account.api.email
}

output "worker_service_account" {
  description = "Only this identity may invoke /workers/*."
  value       = google_service_account.worker.email
}

output "database_url_secret" {
  description = "Add the Supabase DATABASE_URL as a version of this secret before deploying the real API image."
  value       = google_secret_manager_secret.app["database-url"].secret_id
}

output "migrate_job" {
  description = "gcloud run jobs execute <this> --region <region> --wait"
  value       = google_cloud_run_v2_job.migrate.name
}

output "seed_job" {
  value = google_cloud_run_v2_job.seed.name
}

output "deployer_service_account" {
  description = "CI deploy identity (empty when github_repo is unset)."
  value       = var.github_repo == "" ? "" : google_service_account.deployer[0].email
}

output "workload_identity_provider" {
  description = "Value for the GitHub Actions `workload_identity_provider` input."
  value       = var.github_repo == "" ? "" : google_iam_workload_identity_pool_provider.github[0].name
}
