/**
 * Secret Manager.
 *
 * Terraform creates the containers for secrets. Human-provided values such as Supabase DATABASE_URL
 * are added as versions outside Terraform state. The KEK is generated here because the application
 * needs a version on first deploy and it must be stable until deliberately rotated.
 */

locals {
  active_secrets = {
    "encryption-key"    = "KEK for platform token envelope encryption (base64, 32 bytes)"
    "auth-token-secret" = "HMAC signing secret for the access tokens issued by /auth/login"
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

# Generated here for the same reason as the KEK: the service needs a version on first deploy, and it
# must stay stable until deliberately rotated. Rotating it signs out every user at once — which is
# also the emergency "revoke all sessions" lever, since access tokens are stateless.
resource "random_bytes" "auth_token_secret" {
  length = 32
}

resource "google_secret_manager_secret_version" "auth_token_secret" {
  secret      = google_secret_manager_secret.app["auth-token-secret"].id
  secret_data = random_bytes.auth_token_secret.base64
}
