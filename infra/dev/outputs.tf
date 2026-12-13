output "raw_bucket" {
  description = "Name of the dev raw GCS bucket."
  value       = google_storage_bucket.raw.name
}

output "lake_bucket" {
  description = "Name of the dev lake GCS bucket."
  value       = google_storage_bucket.lake.name
}

output "logger_service_account" {
  description = "Email of the dev Cloud Run logger service account."
  value       = google_service_account.logger_run.email
}

output "scheduler_service_account" {
  description = "Email of the dev Cloud Scheduler service account."
  value       = google_service_account.scheduler.email
}

output "lake_service_account" {
  description = "Email of the dev lake batch service account."
  value       = google_service_account.lake_batch.email
}

output "neon_secret_id" {
  description = "Secret Manager ID for the dev Neon catalog URL."
  value       = google_secret_manager_secret.neon_catalog_url.secret_id
}
