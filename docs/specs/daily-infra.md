# Daily lake Cloud Run Job and alerting spec

*Status: approved by owner on 2026-12-30. Follows `docs/specs/daily-run.md` (section 9) and `docs/specs/m2-bronze-lake.md` (Cloud Run Job follow-up). Scoped strictly to `infra/dev/`, `Dockerfile.lake`, and `tests/test_infra_guard.py`.*

## 1. Goal

Package and configure the dev Cloud Run v2 Job and Cloud Scheduler trigger to run `chargewatch-lake daily` unattended once per UTC day over the production raw archive (read-only), write Bronze/Silver to the dev lake and Gold to the dedicated Neon Gold database, and alert on the absence of a successful daily run.

Nothing in this increment touches `src/chargewatch/logger/`, production scripts, or production GCP resources.

## 2. Architecture and trust boundaries

```mermaid
flowchart LR
    prod_raw[("Production raw bucket<br/>(read-only objectViewer,<br/>granted manually by owner)")]
    sched["Cloud Scheduler<br/>chargewatch-lake-daily<br/>0 1 * * * UTC<br/>paused=true default"]
    job["Cloud Run v2 Job<br/>chargewatch-lake-daily<br/>daily --days 10<br/>2 vCPU / 4Gi / 3600s"]
    lake_gcs[("Dev lake bucket<br/>gs://<lake>/ducklake")]
    s_cat["Secret Manager<br/>neon-catalog-url"]
    s_gold["Secret Manager<br/>neon-gold-url (tofu import)"]
    alert["Cloud Monitoring Alert<br/>PromQL absent_over_time[26h]<br/>enabled = !lake_schedule_paused"]

    prod_raw -->|read-only| job
    sched -->|roles/run.invoker| job
    job -->|secretAccessor| s_cat
    job -->|secretAccessor| s_gold
    job -->|objectAdmin| lake_gcs
    alert -.watches succeeded runs.-> job
```

## 3. Infrastructure changes (`infra/dev/` and `Dockerfile.lake`)

### 3.1 Container image default (`Dockerfile.lake`)
- Change the default `CMD` from `["load", "--day", "yesterday"]` to `["daily", "--days", "10"]`.
- Preserve all isolation invariants checked by `tests/test_write_path_guard.py`: only `chargewatch-lake` and `chargewatch-raw-layout`, non-root user `app`, build-time DuckDB `ducklake` and `postgres` extensions.

### 3.2 Gold Secret Manager container (`infra/dev/main.tf`, `variables.tf`, `outputs.tf`)
- Add `variable "neon_gold_secret_id"` (default `"chargewatch-dev-neon-gold-url"`, non-empty trimmed validation).
- Add `google_secret_manager_secret.neon_gold_url` with automatic replication and zero `google_secret_manager_secret_version` resources in HCL (the owner imports the existing secret with `tofu import` and manages secret versions out-of-band).
- Add `google_secret_manager_secret_iam_member.lake_neon_gold_secret_accessor` granting `roles/secretmanager.secretAccessor` exclusively to `google_service_account.lake_batch` (never `logger_run`, never `scheduler`).
- Expose `CHARGEWATCH_GOLD_SECRET_RESOURCE = "${google_secret_manager_secret.neon_gold_url.id}/versions/latest"` on the Cloud Run Job container (never plaintext `CHARGEWATCH_GOLD_URL`).

### 3.3 Optional read-only source raw bucket
- Add `variable "lake_source_raw_bucket"` (default `""`, validated as empty or a valid lowercase GCS bucket name with no whitespace, `gs://` prefix, or `/` path separators).
- Resolve `local.lake_raw_bucket` to `var.lake_source_raw_bucket` when non-empty, otherwise fall back to `google_storage_bucket.raw.name`.
- Enforce lifecycle `precondition` checks on both `google_storage_bucket.lake` (`local.lake_raw_bucket != var.lake_bucket_name`, always active even when `lake_image == ""`) and `google_cloud_run_v2_job.lake_daily`, ensuring lake writes can never collide with raw storage.
- `infra/dev/` never declares IAM bindings on the production GCP project. The owner grants `roles/storage.objectViewer` on the production raw bucket to the dev `chargewatch-lake` service account once by hand.

### 3.4 Cloud Run v2 Job and Cloud Scheduler (`chargewatch-lake-daily`)
- Rename default `var.lake_job_name` to `"chargewatch-lake-daily"` and scheduler job to `"chargewatch-lake-daily"`.
- Run container args `["daily", "--days", tostring(var.lake_daily_window_days)]`, where `var.lake_daily_window_days` defaults to `10` (validated `1..30`).
- Raise `var.lake_job_memory` default to `"4Gi"` (three full-size days peaked at 2.1 to 2.5 GB in dev testing), allow `["1Gi", "2Gi", "4Gi", "8Gi"]`, and enforce lifecycle preconditions against invalid Cloud Run CPU/memory pairs (`4 vCPU` with `1Gi`, `1 vCPU` with `8Gi`).
- Raise `var.lake_job_timeout_seconds` default to `3600` (a normal daily run takes about 5 minutes; a 10-day catch-up takes about 40 minutes).
- Keep `var.lake_schedule` at `"0 1 * * *"` UTC with an HCL `validation` block enforcing a daily 5-field UTC cron at or after `00:20` UTC (the settle window of `docs/specs/daily-run.md`). Keep `var.lake_schedule_paused` at `true` by default so dev never runs unattended until the owner finishes the initial backfill and enables it.

### 3.5 Absence-of-success alerting
- Alert on the absence of a successful daily run, not only on failed executions, so a silent scheduler or misconfigured trigger cannot go unnoticed.
- Google Cloud Monitoring `condition_absent` caps trigger absence duration at 23.5 hours (`84600s`), which would false-alarm on a 24-hour cron job.
- Instead, use `google_monitoring_alert_policy.lake_daily_success_absent` with `condition_prometheus_query_language`:
  - Query: `absent_over_time(run_googleapis_com:job_completed_execution_count{monitored_resource="cloud_run_job", job_name="${google_cloud_run_v2_job.lake_daily[0].name}", location="${var.region}", result="succeeded"}[${var.lake_alert_absence_hours}h])`
  - `var.lake_alert_absence_hours` defaults to `26` (validated `25..48` hours).
  - `duration = "0s"` (required by Cloud Monitoring for PromQL lookbacks over 25 hours), `evaluation_interval = "300s"`, and `disable_metric_validation = true` (so `tofu apply` succeeds before the job completes its first execution). PromQL alert policies auto-close natively after `max(270s, 2 * evaluation_interval)` (`600s`), so no `alert_strategy.auto_close` block is set.
  - Created when both `var.alert_email` and `var.lake_image` are non-empty, with `enabled = !var.lake_schedule_paused` so it activates automatically when the schedule is unpaused and stays quiet during initial backfill.

## 4. Rollout order (owner-run, outside this PR)

1. Grant one-time cross-project `roles/storage.objectViewer` on the production raw bucket to the dev `chargewatch-lake` service account.
2. Run `tofu import` for `google_secret_manager_secret.neon_gold_url`.
3. Build and push the `Dockerfile.lake` image to Artifact Registry with BuildKit enabled.
4. Set `lake_image` and `lake_source_raw_bucket` in gitignored `infra/dev/terraform.tfvars` (keeping `lake_schedule_paused = true`, and ensuring `lake_job_name` is unset or `"chargewatch-lake-daily"` so renaming replaces the older `chargewatch-bronze-loader` and `chargewatch-bronze-daily` resources cleanly without a name collision), then run `tofu plan` and `tofu apply`.
5. Run the initial archive backfill from the laptop while the schedule stays paused.
6. Run one manual execution of `chargewatch-lake-daily` and confirm exit code `0`.
7. Set `lake_schedule_paused = false` in `infra/dev/terraform.tfvars` and run `tofu apply` to enable both the daily schedule and the 26-hour absence alert.

## 5. Verification

- `python3 scripts/task_contract.py tasks/infra-001-daily-lake-job.json`
- `tofu fmt -check -recursive infra/dev` and offline `tofu init -backend=false && tofu validate`
- `uv run --frozen --no-sync ruff check` and `uv run --frozen --no-sync ruff format --check`
- `uv run --frozen --no-sync pytest` (including `tests/test_infra_guard.py`, `tests/test_write_path_guard.py`, `tests/test_guardrails.py`, `tests/test_agent_text.py`, and all `packages/lake/tests/`)
- `uv run --frozen --project dashboard pytest dashboard/tests`
- `python3 tools/pr_secret_scan.py --all` and `python3 scripts/verify_kit.py`
