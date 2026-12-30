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

  lake_raw_bucket = trimspace(var.lake_source_raw_bucket) != "" ? trimspace(var.lake_source_raw_bucket) : google_storage_bucket.raw.name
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

    precondition {
      condition     = local.lake_raw_bucket != var.lake_bucket_name
      error_message = "lake_source_raw_bucket must differ from lake_bucket_name so lake writes never collide with raw storage."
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

resource "google_secret_manager_secret" "neon_gold_url" {
  secret_id = var.neon_gold_secret_id

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "lake_neon_gold_secret_accessor" {
  secret_id = google_secret_manager_secret.neon_gold_url.secret_id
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

resource "google_cloud_run_v2_job" "lake_daily" {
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
        args  = ["daily", "--days", tostring(var.lake_daily_window_days)]

        resources {
          limits = {
            cpu    = var.lake_job_cpu
            memory = var.lake_job_memory
          }
        }

        env {
          name  = "CHARGEWATCH_RAW_BUCKET"
          value = local.lake_raw_bucket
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

        env {
          name  = "CHARGEWATCH_GOLD_SECRET_RESOURCE"
          value = "${google_secret_manager_secret.neon_gold_url.id}/versions/latest"
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition     = !(var.lake_job_cpu == "4" && var.lake_job_memory == "1Gi")
      error_message = "Cloud Run Jobs require at least 2Gi of memory when lake_job_cpu is 4."
    }

    precondition {
      condition     = !(var.lake_job_cpu == "1" && var.lake_job_memory == "8Gi")
      error_message = "Cloud Run Jobs require at least 2 vCPU when lake_job_memory is 8Gi."
    }

    precondition {
      condition     = local.lake_raw_bucket != google_storage_bucket.lake.name
      error_message = "lake_source_raw_bucket must differ from lake_bucket_name so lake writes never collide with raw storage."
    }
  }

  depends_on = [
    google_project_service.apis,
    google_storage_bucket_iam_member.lake_raw_viewer,
    google_storage_bucket_iam_member.lake_bucket_admin,
    google_secret_manager_secret_iam_member.lake_neon_secret_accessor,
    google_secret_manager_secret_iam_member.lake_neon_gold_secret_accessor,
  ]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_lake_invoker" {
  count = trimspace(var.lake_image) != "" ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_job.lake_daily[0].location
  name     = google_cloud_run_v2_job.lake_daily[0].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "lake_daily" {
  count = trimspace(var.lake_image) != "" ? 1 : 0

  name             = "chargewatch-lake-daily"
  region           = var.region
  description      = "Triggers the dev ChargeWatch daily lake Cloud Run Job (Bronze, Contracts, Silver, Gold) in UTC."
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
    uri         = "https://${var.region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.project_id}/jobs/${google_cloud_run_v2_job.lake_daily[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [
    google_project_service.apis,
    google_cloud_run_v2_job_iam_member.scheduler_lake_invoker,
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

resource "google_monitoring_alert_policy" "lake_daily_success_absent" {
  count = trimspace(var.alert_email) != "" && trimspace(var.lake_image) != "" ? 1 : 0

  display_name          = "chargewatch-dev-lake-daily-success-absent"
  combiner              = "OR"
  enabled               = !var.lake_schedule_paused
  notification_channels = [google_monitoring_notification_channel.email[0].name]

  conditions {
    display_name = "No succeeded daily lake Cloud Run Job execution in ${var.lake_alert_absence_hours}h"

    condition_prometheus_query_language {
      query                     = "absent_over_time(run_googleapis_com:job_completed_execution_count{monitored_resource=\"cloud_run_job\", job_name=\"${google_cloud_run_v2_job.lake_daily[0].name}\", location=\"${var.region}\", result=\"succeeded\"}[${var.lake_alert_absence_hours}h])"
      duration                  = "0s"
      evaluation_interval       = "300s"
      disable_metric_validation = true
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = "Fires when the dev daily lake Cloud Run Job has no succeeded execution within ${var.lake_alert_absence_hours} hours, catching both failed runs and a silent scheduler. Inspect Cloud Run Job execution logs and Cloud Scheduler history for ${google_cloud_run_v2_job.lake_daily[0].name}."
  }

  depends_on = [
    google_project_service.apis,
    google_cloud_run_v2_job.lake_daily,
  ]
}
