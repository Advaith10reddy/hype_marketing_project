/**
 * Media bucket and (optionally) Cloud CDN.
 *
 * Meta and TikTok *pull* media from a URL, so published assets have to be publicly readable at a stable
 * address. Created in Phase 0, used from Phase 4.
 *
 * Set `cdn_domain` to serve media from a client-owned domain through Cloud CDN — the platforms prefer a
 * verified domain, and it keeps URLs stable if the bucket is ever renamed. Leave it empty and media is
 * served straight from the bucket.
 */

resource "google_storage_bucket" "media" {
  name                        = local.bucket_name
  location                    = upper(var.region)
  force_destroy               = false
  uniform_bucket_level_access = true
  labels                      = local.labels

  versioning {
    enabled = true
  }

  cors {
    origin          = ["*"]
    method          = ["GET", "HEAD"]
    response_header = ["Content-Type"]
    max_age_seconds = 3600
  }

  depends_on = [google_project_service.required]
}

# Public read on objects only. Nobody can list the bucket or write to it without IAM.
resource "google_storage_bucket_iam_member" "media_public_read" {
  bucket = google_storage_bucket.media.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

# --- Cloud CDN (optional) ----------------------------------------------------

resource "google_compute_backend_bucket" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name        = "${local.name}-media-backend-${local.suffix}"
  bucket_name = google_storage_bucket.media.name
  enable_cdn  = true

  cdn_policy {
    cache_mode        = "CACHE_ALL_STATIC"
    default_ttl       = 3600
    max_ttl           = 86400
    client_ttl        = 3600
    negative_caching  = true
    serve_while_stale = 86400
  }
}

resource "google_compute_url_map" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name            = "${local.name}-media-urlmap-${local.suffix}"
  default_service = google_compute_backend_bucket.media[0].id
}

resource "google_compute_managed_ssl_certificate" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name = "${local.name}-media-cert-${local.suffix}"

  managed {
    domains = [var.cdn_domain]
  }
}

resource "google_compute_target_https_proxy" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name             = "${local.name}-media-https-${local.suffix}"
  url_map          = google_compute_url_map.media[0].id
  ssl_certificates = [google_compute_managed_ssl_certificate.media[0].id]
}

resource "google_compute_global_address" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name = "${local.name}-media-ip-${local.suffix}"
}

resource "google_compute_global_forwarding_rule" "media" {
  count = var.cdn_domain == "" ? 0 : 1

  name       = "${local.name}-media-fr-${local.suffix}"
  target     = google_compute_target_https_proxy.media[0].id
  ip_address = google_compute_global_address.media[0].address
  port_range = "443"
}
