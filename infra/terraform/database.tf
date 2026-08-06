/**
 * Cloud SQL for PostgreSQL 16.
 *
 * No public authorized networks: the only way in is the Google-managed proxy, which is what Cloud Run's
 * `/cloudsql` socket uses. Backups and PITR are on — this database holds the audit trail for a regulated
 * category, and losing it is not recoverable from anywhere else.
 */

resource "google_sql_database_instance" "main" {
  name             = local.db_instance_name
  database_version = "POSTGRES_16"
  region           = var.region

  deletion_protection = var.db_deletion_protection

  settings {
    tier                        = var.db_tier
    availability_type           = var.db_availability_type
    disk_size                   = 10
    disk_type                   = "PD_SSD"
    disk_autoresize             = true
    deletion_protection_enabled = var.db_deletion_protection
    user_labels                 = local.labels

    backup_configuration {
      enabled                        = true
      start_time                     = "09:00" # UTC — outside US retail hours
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7

      backup_retention_settings {
        retained_backups = 14
      }
    }

    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = "ENCRYPTED_ONLY"
      # No authorized_networks: reachable only through the Cloud SQL proxy with IAM.
    }

    maintenance_window {
      day          = 2 # Tuesday
      hour         = 10
      update_track = "stable"
    }

    insights_config {
      query_insights_enabled = true
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_sql_database" "app" {
  name     = local.name
  instance = google_sql_database_instance.main.name
}

resource "random_password" "db" {
  length  = 32
  special = false # keeps the URL-encoding of the connection string boring
}

resource "google_sql_user" "app" {
  name     = local.name
  instance = google_sql_database_instance.main.name
  password = random_password.db.result
}
