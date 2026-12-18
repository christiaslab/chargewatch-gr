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

resource "google_artifact_registry_repository" "lake" {
  repository_id = var.lake_artifact_repo
  location      = var.region
  description   = "Container images for the ChargeWatch dev lake batch jobs."
  format        = "DOCKER"

  cleanup_policies {
    id     = "delete-old-images"
    action = "DELETE"

    condition {
      tag_state  = "ANY"
      older_than = "1209600s"
    }
  }

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"

    most_recent_versions {
      keep_count = 5
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_cloud_run_v2_job" "bronze_loader" {
  count = trimspace(var.lake_image) != "" ? 1 : 0

  name                = var.lake_job_name
  location            = var.region
  deletion_protection = false

  template {
    task_count = 1

    template {
      service_account = google_service_account.lake_batch.email
      timeout         = "${var.lake_job_timeout_seconds}s"
      max_retries     = 1

      containers {
        image = trimspace(var.lake_image)
        args  = ["load", "--day", "yesterday"]

        resources {
          limits = {
            cpu    = var.lake_job_cpu
            memory = var.lake_job_memory
          }
        }

        env {
          name  = "CHARGEWATCH_RAW_BUCKET"
          value = google_storage_bucket.raw.name
        }

        env {
          name  = "CHARGEWATCH_RAW_PREFIX"
          value = var.raw_prefix
        }

        env {
          name  = "CHARGEWATCH_LAKE_DATA_PATH"
          value = "gs://${google_storage_bucket.lake.name}/ducklake"
        }

        env {
          name  = "CHARGEWATCH_NEON_SECRET_RESOURCE"
          value = "${google_secret_manager_secret.neon_catalog_url.id}/versions/latest"
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition     = !(var.lake_job_cpu == "4" && var.lake_job_memory == "1Gi")
      error_message = "Cloud Run Jobs require at least 2Gi of memory when lake_job_cpu is 4."
    }
  }

  depends_on = [
    google_project_service.apis,
    google_storage_bucket_iam_member.lake_raw_viewer,
    google_storage_bucket_iam_member.lake_bucket_admin,
    google_secret_manager_secret_iam_member.lake_neon_secret_accessor,
  ]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_bronze_invoker" {
  count = trimspace(var.lake_image) != "" ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_job.bronze_loader[0].location
  name     = google_cloud_run_v2_job.bronze_loader[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "bronze_daily" {
  count = trimspace(var.lake_image) != "" ? 1 : 0

  name             = "chargewatch-bronze-daily"
  region           = var.region
  description      = "Triggers the dev Bronze DuckLake Cloud Run Job daily for yesterday UTC."
  schedule         = var.lake_schedule
  time_zone        = "Etc/UTC"
  paused           = var.lake_schedule_paused
  attempt_deadline = "180s"

  retry_config {
    retry_count          = 1
    min_backoff_duration = "30s"
    max_backoff_duration = "120s"
  }

  http_target {
    http_method = "POST"
    uri         = "https://${var.region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.project_id}/jobs/${google_cloud_run_v2_job.bronze_loader[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [
    google_project_service.apis,
    google_cloud_run_v2_job_iam_member.scheduler_bronze_invoker,
  ]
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
