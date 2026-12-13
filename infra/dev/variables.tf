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
