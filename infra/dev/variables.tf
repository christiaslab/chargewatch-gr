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
  description = "Optional email for the dead-man alert; leave empty to skip creating the alert channel and policy in dev."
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
}

variable "raw_prefix" {
  type        = string
  description = "Canonical GCS prefix for raw snapshots inside raw_bucket_name."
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
  description = "Cloud Run Job name for the dev Bronze DuckLake batch loader."
  default     = "chargewatch-bronze-loader"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,61}[a-z0-9]$", var.lake_job_name))
    error_message = "lake_job_name must be a lowercase Cloud Run Job name."
  }
}

variable "lake_image" {
  type        = string
  description = "Container image URI in Artifact Registry for Dockerfile.lake; leave empty to skip creating the Cloud Run Job and Scheduler until the first image is pushed."
  default     = ""
}

variable "lake_job_cpu" {
  type        = string
  description = "vCPU limit for the Bronze Cloud Run Job container."
  default     = "2"

  validation {
    condition     = contains(["1", "2", "4"], var.lake_job_cpu)
    error_message = "lake_job_cpu must be one of 1, 2, or 4."
  }
}

variable "lake_job_memory" {
  type        = string
  description = "Memory limit for the Bronze Cloud Run Job container."
  default     = "2Gi"

  validation {
    condition     = contains(["1Gi", "2Gi", "4Gi"], var.lake_job_memory)
    error_message = "lake_job_memory must be one of 1Gi, 2Gi, or 4Gi."
  }
}

variable "lake_job_timeout_seconds" {
  type        = number
  description = "Per-task execution timeout in seconds for the Bronze Cloud Run Job."
  default     = 600

  validation {
    condition     = var.lake_job_timeout_seconds >= 60 && var.lake_job_timeout_seconds <= 3600 && floor(var.lake_job_timeout_seconds) == var.lake_job_timeout_seconds
    error_message = "lake_job_timeout_seconds must be an integer between 60 and 3600."
  }
}

variable "lake_schedule" {
  type        = string
  description = "UTC cron schedule for the dev Bronze Cloud Run Job."
  default     = "0 1 * * *"
}

variable "lake_schedule_paused" {
  type        = bool
  description = "Keep the dev Bronze Cloud Scheduler job paused by default so dev never runs unattended until enabled by the owner."
  default     = true
}
