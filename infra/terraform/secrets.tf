/**
 * Secret Manager.
 *
 * Terraform creates the containers for secrets. Human-provided values such as Supabase DATABASE_URL
 * are added as versions outside Terraform state. The KEK is generated here because the application
 * needs a version on first deploy and it must be stable until deliberately rotated.
 */

locals {
  active_secrets = {
    "encryption-key" = "KEK for platform token envelope encryption (base64, 32 bytes)"
  }

  placeholder_secrets = {
    "database-url"           = "Supabase pooled asyncpg DATABASE_URL"
    "events-api-key"         = "Ticketmaster/Eventbrite key from the client's billing account"
    "renderer-api-key"       = "Optional creative renderer key"
    "meta-system-user-token" = "Meta System User token from the client's Business Manager"
    "tiktok-client-secret"   = "TikTok app client secret from the client's developer account"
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

resource "random_bytes" "encryption_key" {
  length = 32
}

resource "google_secret_manager_secret_version" "encryption_key" {
  secret      = google_secret_manager_secret.app["encryption-key"].id
  secret_data = random_bytes.encryption_key.base64
}
