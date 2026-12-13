provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}

locals {
  required_apis = toset([
    "artifactregistry.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
  ])
}

resource "google_project_service" "apis" {
  for_each = local.required_apis

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_storage_bucket" "raw" {
  name                        = var.raw_bucket_name
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = false
  }

  lifecycle_rule {
    action {
      type          = "SetStorageClass"
      storage_class = "COLDLINE"
    }

    condition {
      age                   = var.raw_coldline_age_days
      matches_storage_class = ["STANDARD"]
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "lake" {
  name                        = var.lake_bucket_name
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }

    condition {
      days_since_noncurrent_time = var.lake_noncurrent_retention_days
    }
  }

  lifecycle {
    precondition {
      condition     = var.raw_bucket_name != var.lake_bucket_name
      error_message = "raw_bucket_name and lake_bucket_name must be distinct so lake writes never mask the dead-man watcher or weaken raw immutability."
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "logger_run" {
  account_id   = "chargewatch-run"
  display_name = "ChargeWatch Dev Cloud Run Logger"

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "scheduler" {
  account_id   = "chargewatch-scheduler"
  display_name = "ChargeWatch Dev Cloud Scheduler"

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "lake_batch" {
  account_id   = "chargewatch-lake"
  display_name = "ChargeWatch Dev Lake Batch"

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "logger_raw_creator" {
  bucket = google_storage_bucket.raw.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.logger_run.email}"
}

resource "google_storage_bucket_iam_member" "lake_raw_viewer" {
  bucket = google_storage_bucket.raw.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.lake_batch.email}"
}

resource "google_storage_bucket_iam_member" "lake_bucket_admin" {
  bucket = google_storage_bucket.lake.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.lake_batch.email}"
}

resource "google_secret_manager_secret" "neon_catalog_url" {
  secret_id = var.neon_secret_id

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "lake_neon_secret_accessor" {
  secret_id = google_secret_manager_secret.neon_catalog_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.lake_batch.email}"
}

resource "google_monitoring_notification_channel" "email" {
  count = trimspace(var.alert_email) != "" ? 1 : 0

  display_name = "ChargeWatch dev alerts"
  type         = "email"

  labels = {
    email_address = trimspace(var.alert_email)
  }

  depends_on = [google_project_service.apis]
}

resource "google_monitoring_alert_policy" "dead_man" {
  count = trimspace(var.alert_email) != "" ? 1 : 0

  display_name          = "chargewatch-dev-raw-ingestion-silence"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.email[0].name]

  conditions {
    display_name = "No successful WriteObject calls to the raw bucket for 30 min"

    condition_absent {
      filter   = "metric.type=\"storage.googleapis.com/api/request_count\" AND resource.type=\"gcs_bucket\" AND resource.label.bucket_name=\"${google_storage_bucket.raw.name}\" AND metric.label.method=\"WriteObject\" AND metric.label.response_code=\"OK\""
      duration = "1800s"

      aggregations {
        alignment_period     = "600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = "Fires when the dev raw bucket goes 30 minutes without a successful WriteObject call. Check Cloud Run logs for the logger service and Cloud Scheduler job history."
  }

  depends_on = [google_project_service.apis]
}
