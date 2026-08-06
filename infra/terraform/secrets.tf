/**
 * Secret Manager.
 *
 * Terraform creates the *containers* for every secret the system will ever need, and versions for only
 * the two it can generate itself. Real third-party keys are added by a human with
 * `gcloud secrets versions add` — they must never enter Terraform state or the repository
 * (`05-OWNERSHIP-AND-HANDOVER.md`).
 */

locals {
  # Wired into Cloud Run now.
  active_secrets = {
    "db-password"    = "Cloud SQL application user password"
    "encryption-key" = "KEK for platform token envelope encryption (base64, 32 bytes)"
  }

  # Created now, consumed by the phase noted. Adding the version is a handover/runbook step.
  placeholder_secrets = {
    "llm-api-key"            = "Anthropic API key (Phase 2) — client's billing account"
    "events-api-key"         = "Ticketmaster/Eventbrite key (Phase 1) — client's billing account"
    "renderer-api-key"       = "Creative renderer key (Phase 2) — client's billing account"
    "meta-system-user-token" = "Meta System User token from the client's Business Manager (Phase 4)"
    "tiktok-client-secret"   = "TikTok app client secret from the client's developer account (Phase 4)"
  }

  all_secrets = merge(local.active_secrets, local.placeholder_secrets)
}

resource "google_secret_manager_secret" "app" {
  for_each = local.all_secrets

  secret_id = "${local.name}-${each.key}-${local.suffix}"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "db_password" {
  secret      = google_secret_manager_secret.app["db-password"].id
  secret_data = random_password.db.result
}

# 32 random bytes, base64-encoded — exactly what app/core/crypto.py expects as the KEK.
resource "random_bytes" "encryption_key" {
  length = 32
}

resource "google_secret_manager_secret_version" "encryption_key" {
  secret      = google_secret_manager_secret.app["encryption-key"].id
  secret_data = random_bytes.encryption_key.base64
}
