variable "project_id" {
  type        = string
  description = "GCP project ID for the isolated dev environment."

  validation {
    condition     = length(trimspace(var.project_id)) > 0 && var.project_id == trimspace(var.project_id)
    error_message = "project_id must be non-empty with no leading or trailing whitespace."
  }
}

variable "region" {
  type        = string
  description = "GCP region for dev buckets and regional resources."
  default     = "europe-west1"
}

variable "raw_bucket_name" {
  type        = string
  description = "Globally unique GCS bucket name for immutable dev raw dumps."

  validation {
    condition     = length(trimspace(var.raw_bucket_name)) > 0 && var.raw_bucket_name == trimspace(var.raw_bucket_name)
    error_message = "raw_bucket_name must be non-empty with no leading or trailing whitespace."
  }
}

variable "lake_source_raw_bucket" {
  type        = string
  description = "Optional existing GCS raw bucket name for the daily lake job to read (for example, the production raw bucket via an external read-only objectViewer binding). Leave empty to read raw_bucket_name."
  default     = ""

  validation {
    condition     = var.lake_source_raw_bucket == "" || can(regex("^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$", var.lake_source_raw_bucket))
    error_message = "lake_source_raw_bucket must be empty or a valid lowercase GCS bucket name with no whitespace, gs:// prefix, or slashes."
  }
}

variable "lake_bucket_name" {
  type        = string
  description = "Globally unique GCS bucket name for dev DuckLake Parquet storage."

  validation {
    condition     = length(trimspace(var.lake_bucket_name)) > 0 && var.lake_bucket_name == trimspace(var.lake_bucket_name)
    error_message = "lake_bucket_name must be non-empty with no leading or trailing whitespace."
  }
}

variable "alert_email" {
  type        = string
  description = "Optional email for dev Cloud Monitoring alerts; leave empty to skip creating the alert channel and policies."
  default     = ""
}

variable "raw_coldline_age_days" {
  type        = number
  description = "Age in days before raw STANDARD objects transition to COLDLINE."
  default     = 30

  validation {
    condition     = var.raw_coldline_age_days >= 1 && floor(var.raw_coldline_age_days) == var.raw_coldline_age_days
    error_message = "raw_coldline_age_days must be a positive integer."
  }
}

variable "lake_noncurrent_retention_days" {
  type        = number
  description = "Days to retain noncurrent lake object versions before deletion."
  default     = 14

  validation {
    condition     = var.lake_noncurrent_retention_days >= 1 && floor(var.lake_noncurrent_retention_days) == var.lake_noncurrent_retention_days
    error_message = "lake_noncurrent_retention_days must be a positive integer."
  }
}

variable "neon_secret_id" {
  type        = string
  description = "Secret Manager secret ID for the dev Neon DuckLake catalog connection string."
  default     = "chargewatch-dev-neon-catalog-url"

  validation {
    condition     = length(trimspace(var.neon_secret_id)) > 0 && var.neon_secret_id == trimspace(var.neon_secret_id)
    error_message = "neon_secret_id must be non-empty with no leading or trailing whitespace."
  }
}

variable "neon_gold_secret_id" {
  type        = string
  description = "Secret Manager secret ID for the dev Neon Gold database connection string."
  default     = "chargewatch-dev-neon-gold-url"

  validation {
    condition     = length(trimspace(var.neon_gold_secret_id)) > 0 && var.neon_gold_secret_id == trimspace(var.neon_gold_secret_id)
    error_message = "neon_gold_secret_id must be non-empty with no leading or trailing whitespace."
  }
}

variable "raw_prefix" {
  type        = string
  description = "Canonical GCS prefix for raw snapshots inside the raw bucket."
  default     = "raw"

  validation {
    condition     = length(trimspace(var.raw_prefix)) > 0 && var.raw_prefix == trimspace(var.raw_prefix) && !startswith(var.raw_prefix, "/") && !endswith(var.raw_prefix, "/")
    error_message = "raw_prefix must be non-empty with no leading/trailing whitespace or slashes."
  }
}

variable "lake_artifact_repo" {
  type        = string
  description = "Artifact Registry Docker repository ID for dev lake batch images."
  default     = "chargewatch-lake"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,61}[a-z0-9]$", var.lake_artifact_repo))
    error_message = "lake_artifact_repo must be a lowercase Artifact Registry repository ID."
  }
}

variable "lake_job_name" {
  type        = string
  description = "Cloud Run Job name for the dev daily lake batch runner."
  default     = "chargewatch-lake-daily"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,61}[a-z0-9]$", var.lake_job_name))
    error_message = "lake_job_name must be a lowercase Cloud Run Job name."
  }
}

variable "lake_image" {
  type        = string
  description = "Container image URI in Artifact Registry for Dockerfile.lake; leave empty to skip creating the Cloud Run Job, Scheduler, and daily alert until an image is pushed."
  default     = ""
}

variable "lake_job_cpu" {
  type        = string
  description = "vCPU limit for the daily lake Cloud Run Job container."
  default     = "2"

  validation {
    condition     = contains(["1", "2", "4"], var.lake_job_cpu)
    error_message = "lake_job_cpu must be one of 1, 2, or 4."
  }
}

variable "lake_job_memory" {
  type        = string
  description = "Memory limit for the daily lake Cloud Run Job container."
  default     = "4Gi"

  validation {
    condition     = contains(["1Gi", "2Gi", "4Gi", "8Gi"], var.lake_job_memory)
    error_message = "lake_job_memory must be one of 1Gi, 2Gi, 4Gi, or 8Gi."
  }
}

variable "lake_job_timeout_seconds" {
  type        = number
  description = "Per-task execution timeout in seconds for the daily lake Cloud Run Job."
  default     = 3600

  validation {
    condition     = var.lake_job_timeout_seconds >= 60 && var.lake_job_timeout_seconds <= 3600 && floor(var.lake_job_timeout_seconds) == var.lake_job_timeout_seconds
    error_message = "lake_job_timeout_seconds must be an integer between 60 and 3600."
  }
}

variable "lake_daily_window_days" {
  type        = number
  description = "Number of complete UTC days passed to chargewatch-lake daily --days."
  default     = 10

  validation {
    condition     = var.lake_daily_window_days >= 1 && var.lake_daily_window_days <= 30 && floor(var.lake_daily_window_days) == var.lake_daily_window_days
    error_message = "lake_daily_window_days must be an integer between 1 and 30."
  }
}

variable "lake_schedule" {
  type        = string
  description = "Daily UTC cron schedule for the dev daily lake Cloud Run Job (runs at or after 00:20 UTC settle time)."
  default     = "0 1 * * *"

  validation {
    condition = (
      can(regex("^([0-9]|[1-5][0-9]) ([0-9]|1[0-9]|2[0-3]) \\* \\* \\*$", var.lake_schedule)) &&
      try(
        tonumber(split(" ", var.lake_schedule)[1]) > 0 || tonumber(split(" ", var.lake_schedule)[0]) >= 20,
        false
      )
    )
    error_message = "lake_schedule must be a daily UTC 5-field cron ('M H * * *') scheduled at or after 00:20 UTC."
  }
}

variable "lake_schedule_paused" {
  type        = bool
  description = "Keep the dev daily Cloud Scheduler job paused by default so dev never runs unattended until enabled by the owner."
  default     = true
}

variable "lake_alert_absence_hours" {
  type        = number
  description = "Hours without a succeeded daily lake job execution before the PromQL absence alert fires."
  default     = 26

  validation {
    condition     = var.lake_alert_absence_hours >= 25 && var.lake_alert_absence_hours <= 48 && floor(var.lake_alert_absence_hours) == var.lake_alert_absence_hours
    error_message = "lake_alert_absence_hours must be an integer between 25 and 48."
  }
}
