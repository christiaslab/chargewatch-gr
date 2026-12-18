import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = REPO_ROOT / "infra"
DEV_DIR = INFRA_DIR / "dev"
SOURCE_SUFFIXES = {".tf", ".md", ".example"}
REQUIRED_GITIGNORE = (
    ".terraform/",
    "*.tfstate",
    "*.tfstate.*",
    "*.tfplan",
    "*.tfvars",
    "*.tfvars.json",
    "!*.tfvars.example",
)


def _infra_source_files():
    files = []
    for path in sorted(INFRA_DIR.rglob("*")):
        if path.is_file() and ".terraform" not in path.parts and path.suffix in SOURCE_SUFFIXES:
            files.append(path)
    return files


def _tf_files(root):
    files = []
    for path in sorted(root.rglob("*.tf")):
        if path.is_file() and ".terraform" not in path.parts:
            files.append(path)
    return files


def _strip_hcl_comments(text):
    out = []
    idx = 0
    length = len(text)
    in_string = False
    while idx < length:
        char = text[idx]
        if in_string:
            out.append(char)
            if char == "\\" and idx + 1 < length:
                out.append(text[idx + 1])
                idx += 2
                continue
            if char == '"':
                in_string = False
            idx += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            idx += 1
        elif char == "#":
            while idx < length and text[idx] != "\n":
                idx += 1
        elif char == "/" and idx + 1 < length and text[idx + 1] == "/":
            while idx < length and text[idx] != "\n":
                idx += 1
        elif char == "/" and idx + 1 < length and text[idx + 1] == "*":
            idx += 2
            while idx + 1 < length and not (text[idx] == "*" and text[idx + 1] == "/"):
                idx += 1
            idx += 2
        else:
            out.append(char)
            idx += 1
    return "".join(out)


def _dev_hcl():
    tf_files = _tf_files(DEV_DIR)
    assert tf_files
    chunks = [_strip_hcl_comments(p.read_text(encoding="utf-8")) for p in tf_files]
    return "\n\n".join(chunks)


def _extract_block(text, header_pattern):
    cleaned = _strip_hcl_comments(text)
    match = re.search(header_pattern, cleaned)
    assert match is not None, f"Missing HCL block matching {header_pattern}"
    block_start = match.start()
    brace_start = match.end() - 1
    depth = 0
    for idx in range(brace_start, len(cleaned)):
        char = cleaned[idx]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                block_end = idx + 1
                return cleaned[block_start:block_end]
    raise AssertionError(f"Unclosed HCL block matching {header_pattern}")


def _extract_all_blocks(text, header_pattern):
    cleaned = _strip_hcl_comments(text)
    blocks = []
    for match in re.finditer(header_pattern, cleaned):
        block_start = match.start()
        brace_start = match.end() - 1
        depth = 0
        for idx in range(brace_start, len(cleaned)):
            char = cleaned[idx]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    block_end = idx + 1
                    blocks.append(cleaned[block_start:block_end])
                    break
    return blocks


def test_dev_infra_uses_gcs_remote_backend():
    versions = _strip_hcl_comments((DEV_DIR / "versions.tf").read_text(encoding="utf-8"))
    assert re.search(r'backend\s+"gcs"\s*\{', versions)
    assert re.search(r'source\s*=\s*"hashicorp/google"', versions)
    assert re.search(r'version\s*=\s*"~>\s*6\.0"', versions)

    dev_hcl = _dev_hcl()
    provider_block = _extract_block(dev_hcl, r'provider\s+"google"\s*\{')
    assert re.search(r"user_project_override\s*=\s*true", provider_block)
    assert re.search(r"billing_project\s*=\s*var\.project_id", provider_block)

    locals_block = _extract_block(dev_hcl, r"\blocals\s*\{")
    assert '"iam.googleapis.com"' in locals_block


def test_raw_and_lake_are_distinct_hardened_buckets():
    dev_hcl = _dev_hcl()
    buckets = {}
    for name in ("raw", "lake"):
        pattern = rf'resource\s+"google_storage_bucket"\s+"{name}"\s*\{{'
        block = _extract_block(dev_hcl, pattern)
        assert re.search(r"uniform_bucket_level_access\s*=\s*true", block)
        assert re.search(r'public_access_prevention\s*=\s*"enforced"', block)
        assert re.search(r"force_destroy\s*=\s*false", block)
        buckets[name] = block

    lifecycle_block = _extract_block(buckets["lake"], r"\blifecycle\s*\{")
    precondition_block = _extract_block(lifecycle_block, r"\bprecondition\s*\{")
    assert "var.raw_bucket_name != var.lake_bucket_name" in precondition_block

    alert_pattern = r'resource\s+"google_monitoring_alert_policy"\s+"dead_man"\s*\{'
    alert_block = _extract_block(dev_hcl, alert_pattern)
    assert "google_storage_bucket.raw.name" in alert_block
    assert "google_storage_bucket.lake" not in alert_block


def test_least_privilege_iam_has_no_project_wide_bindings():
    tf_files = _tf_files(INFRA_DIR)
    assert tf_files
    for path in tf_files:
        content = _strip_hcl_comments(path.read_text(encoding="utf-8"))
        assert "google_project_iam_" not in content, f"Project-wide IAM in {path}"
        assert "_iam_binding" not in content, f"Authoritative IAM binding in {path}"
        assert "_iam_policy" not in content, f"Authoritative IAM policy in {path}"

    dev_hcl = _dev_hcl()
    bucket_iam_pattern = r'resource\s+"google_storage_bucket_iam_member"\s+"[^"]+"\s*\{'
    bucket_iam_blocks = _extract_all_blocks(dev_hcl, bucket_iam_pattern)
    assert len(bucket_iam_blocks) == 3

    logger_blocks = [b for b in bucket_iam_blocks if "google_service_account.logger_run" in b]
    assert len(logger_blocks) == 1
    assert "google_storage_bucket.raw.name" in logger_blocks[0]
    assert '"roles/storage.objectCreator"' in logger_blocks[0]

    lake_blocks = [b for b in bucket_iam_blocks if "google_service_account.lake_batch" in b]
    lake_raw = [b for b in lake_blocks if "google_storage_bucket.raw.name" in b]
    lake_lake = [b for b in lake_blocks if "google_storage_bucket.lake.name" in b]
    assert len(lake_raw) == 1
    assert '"roles/storage.objectViewer"' in lake_raw[0]
    assert "objectCreator" not in lake_raw[0]
    assert "objectAdmin" not in lake_raw[0]
    assert len(lake_lake) == 1
    assert '"roles/storage.objectAdmin"' in lake_lake[0]

    scheduler_blocks = [b for b in bucket_iam_blocks if "google_service_account.scheduler" in b]
    assert not scheduler_blocks

    secret_iam_pattern = r'resource\s+"google_secret_manager_secret_iam_member"\s+"[^"]+"\s*\{'
    secret_iam_blocks = _extract_all_blocks(dev_hcl, secret_iam_pattern)
    assert len(secret_iam_blocks) == 1
    secret_iam = secret_iam_blocks[0]
    assert "google_service_account.lake_batch" in secret_iam
    assert "google_secret_manager_secret.neon_catalog_url" in secret_iam
    assert '"roles/secretmanager.secretAccessor"' in secret_iam
    assert "logger_run" not in secret_iam
    assert "scheduler" not in secret_iam
    assert "admin" not in secret_iam.lower()


def test_no_secret_values_in_infra():
    infra_files = _infra_source_files()
    assert infra_files
    for path in infra_files:
        content = path.read_text(encoding="utf-8")
        assert "google_secret_manager_secret_version" not in content, path
        assert "secret_data" not in content, path


def test_gitignore_protects_opentofu_state_and_tfvars():
    lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for required in REQUIRED_GITIGNORE:
        assert required in lines, f"Missing .gitignore rule: {required}"


def test_no_em_or_en_dash_in_infra():
    infra_files = _infra_source_files()
    assert infra_files
    for path in infra_files:
        content = path.read_text(encoding="utf-8")
        assert "\u2013" not in content, f"En dash found in {path}"
        assert "\u2014" not in content, f"Em dash found in {path}"


def test_dev_bronze_cloud_run_job_and_scheduler_are_least_privilege():
    dev_hcl = _dev_hcl()

    repo_block = _extract_block(
        dev_hcl, r'resource\s+"google_artifact_registry_repository"\s+"lake"\s*\{'
    )
    assert re.search(r'format\s*=\s*"DOCKER"', repo_block)

    job_block = _extract_block(
        dev_hcl, r'resource\s+"google_cloud_run_v2_job"\s+"bronze_loader"\s*\{'
    )
    assert "google_service_account.lake_batch.email" in job_block
    assert "logger_run" not in job_block
    assert "scheduler" not in job_block
    assert '"CHARGEWATCH_RAW_BUCKET"' in job_block
    assert '"CHARGEWATCH_LAKE_DATA_PATH"' in job_block
    assert '"CHARGEWATCH_NEON_SECRET_RESOURCE"' in job_block
    assert "CHARGEWATCH_NEON_CATALOG_URL" not in job_block
    assert "google_secret_manager_secret.neon_catalog_url.id" in job_block
    assert "google_storage_bucket.raw.name" in job_block
    assert "google_storage_bucket.lake.name" in job_block
    assert '"--day"' in job_block
    assert '"yesterday"' in job_block

    job_iam_blocks = _extract_all_blocks(
        dev_hcl, r'resource\s+"google_cloud_run_v2_job_iam_member"\s+"[^"]+"\s*\{'
    )
    assert len(job_iam_blocks) == 1
    job_iam = job_iam_blocks[0]
    assert "google_cloud_run_v2_job.bronze_loader" in job_iam
    assert "google_service_account.scheduler.email" in job_iam
    assert '"roles/run.invoker"' in job_iam
    assert "admin" not in job_iam.lower()

    sched_block = _extract_block(
        dev_hcl, r'resource\s+"google_cloud_scheduler_job"\s+"bronze_daily"\s*\{'
    )
    assert re.search(r'time_zone\s*=\s*"Etc/UTC"', sched_block)
    assert "oauth_token" in sched_block
    assert "google_service_account.scheduler.email" in sched_block
    assert re.search(r"paused\s*=\s*var\.lake_schedule_paused", sched_block)

    vars_hcl = _strip_hcl_comments((DEV_DIR / "variables.tf").read_text(encoding="utf-8"))
    paused_var = _extract_block(vars_hcl, r'variable\s+"lake_schedule_paused"\s*\{')
    assert re.search(r"default\s*=\s*true", paused_var)
    image_var = _extract_block(vars_hcl, r'variable\s+"lake_image"\s*\{')
    assert re.search(r'default\s*=\s*""', image_var)
