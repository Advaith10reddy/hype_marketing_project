terraform {
  required_version = ">= 1.9.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.12"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # State lives in a GCS bucket in the client's project so the stack stays reproducible after handover.
  #   terraform init -backend-config="bucket=<state-bucket>" -backend-config="prefix=pourcast/staging"
  backend "gcs" {}
}

provider "google" {
  project = var.project_id
  region  = var.region
}
