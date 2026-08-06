/**
 * PourCast infrastructure.
 *
 * Everything the backend needs, in one root module parameterised by `env`. The point of this file
 * existing at all is the handover test in `05-OWNERSHIP-AND-HANDOVER.md`: `terraform apply` in a fresh
 * client project must produce a working stack. If you click something in the console, add it here.
 */

locals {
  name   = "pourcast"
  suffix = var.env
  labels = merge(var.labels, { env = var.env })

  # Fixed audience for worker OIDC tokens. A constant (rather than the service URL) keeps Terraform free
  # of a cycle between the Cloud Run service and the Scheduler job that calls it.
  worker_audience = "pourcast-workers-${var.env}"

  db_instance_name = "${local.name}-${local.suffix}"
  bucket_name      = "${local.name}-media-${local.suffix}"
}

resource "google_project_service" "required" {
  for_each = toset([
    "run.googleapis.com",
    "sqladmin.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudtasks.googleapis.com",
    "cloudscheduler.googleapis.com",
    "artifactregistry.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "storage.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
  ])

  service = each.value

  # Leave APIs enabled if the stack is torn down — disabling them can break unrelated resources.
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "containers" {
  location      = var.region
  repository_id = local.name
  description   = "PourCast container images"
  format        = "DOCKER"
  labels        = local.labels

  depends_on = [google_project_service.required]
}
