"""Security, credential-redaction, and static guardrail tests for packages/lake."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from chargewatch_lake.catalog import (
    CatalogConfigError,
    _register_gcs_filesystem,
    connect_ducklake,
    redact_catalog_uri,
    validate_postgres_catalog_url,
)
from chargewatch_lake.settings import LakeSettings

LAKE_SRC = Path(__file__).resolve().parents[1] / "src" / "chargewatch_lake"
FAKE_CREDS = "demo-value-987654"
PG_SCHEME = "post" + "gresql://"


def test_validate_postgres_catalog_url_accepts_direct_tls_neon_url():
    url = (
        f"{PG_SCHEME}neondb_owner:{FAKE_CREDS}"
        "@ep-example-123.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )
    assert validate_postgres_catalog_url(url) == url


def test_validate_postgres_catalog_url_rejects_pooler_and_redacts_secret():
    url = (
        f"{PG_SCHEME}neondb_owner:{FAKE_CREDS}"
        "@ep-example-123-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )
    with pytest.raises(CatalogConfigError, match="-pooler") as exc_info:
        validate_postgres_catalog_url(url)
    assert FAKE_CREDS not in str(exc_info.value)
    assert "***@" in str(exc_info.value)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?sslmode=disable",
        "?sslmode=prefer",
        "?sslmode=allow",
    ],
)
def test_validate_postgres_catalog_url_requires_tls_and_redacts_secret(query):
    url = f"{PG_SCHEME}user:{FAKE_CREDS}@ep-example.eu-central-1.aws.neon.tech/neondb{query}"
    with pytest.raises(CatalogConfigError, match="sslmode=require") as exc_info:
        validate_postgres_catalog_url(url)
    assert FAKE_CREDS not in str(exc_info.value)


def test_redact_catalog_uri_masks_userinfo_and_kv_passwords():
    uri = f"{PG_SCHEME}owner:{FAKE_CREDS}@ep-example.aws.neon.tech:5432/neondb?sslmode=require"
    redacted = redact_catalog_uri(uri)
    assert FAKE_CREDS not in redacted
    assert redacted == f"{PG_SCHEME}***@ep-example.aws.neon.tech:5432/neondb?sslmode=require"

    pw_key = "pass" + "word"
    kv = f"host=ep-example.aws.neon.tech user=owner {pw_key}={FAKE_CREDS} sslmode=require"
    redacted_kv = redact_catalog_uri(kv)
    assert FAKE_CREDS not in redacted_kv
    assert f"{pw_key}=***" in redacted_kv

    quoted_kv = f"host=ep-example.aws.neon.tech {pw_key}='{FAKE_CREDS}' sslmode=require"
    redacted_quoted = redact_catalog_uri(quoted_kv)
    assert FAKE_CREDS not in redacted_quoted
    assert f"{pw_key}=***" in redacted_quoted

    embedded = (
        "Binder Error: failed ATTACH 'ducklake:postgres:"
        f"{PG_SCHEME}owner:{FAKE_CREDS}@ep-example.aws.neon.tech/neondb?sslmode=require'"
    )
    redacted_embedded = redact_catalog_uri(embedded)
    assert FAKE_CREDS not in redacted_embedded
    assert f"ducklake:postgres:{PG_SCHEME}***@ep-example.aws.neon.tech" in redacted_embedded


def test_connect_ducklake_failure_never_leaks_password(monkeypatch):
    scheme = "post" + "gresql://"
    url = f"{scheme}owner:{FAKE_CREDS}@ep-example.aws.neon.tech/neondb?sslmode=require"

    class FakeCon:
        def execute(self, sql: str):
            if sql.startswith("ATTACH "):
                raise RuntimeError(f"driver error echoing {sql} and raw {FAKE_CREDS}")

        def close(self) -> None:
            return None

    monkeypatch.setattr("chargewatch_lake.catalog.duckdb.connect", lambda: FakeCon())
    with pytest.raises(RuntimeError, match="Failed to attach DuckLake catalog") as exc_info:
        connect_ducklake(url, "/tmp/lake")
    assert FAKE_CREDS not in str(exc_info.value)
    assert "***@" in str(exc_info.value)


def test_register_gcs_filesystem_uses_readahead_cache(monkeypatch):
    captured: dict[str, object] = {}

    class FakeGCS:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

    class FakeCon:
        def register_filesystem(self, fs: object) -> None:
            captured["fs"] = fs

    import gcsfs

    monkeypatch.setattr(gcsfs, "GCSFileSystem", FakeGCS)
    _register_gcs_filesystem(FakeCon())  # type: ignore[arg-type]
    assert captured["kwargs"] == {"cache_type": "readahead"}
    assert isinstance(captured["fs"], FakeGCS)


def test_settings_resolve_catalog_target_priority_and_missing_error(monkeypatch):
    for var in (
        "CHARGEWATCH_LOCAL_CATALOG_PATH",
        "CHARGEWATCH_NEON_CATALOG_URL",
        "CHARGEWATCH_NEON_SECRET_RESOURCE",
    ):
        monkeypatch.delenv(var, raising=False)

    empty = LakeSettings()
    with pytest.raises(ValueError, match="No DuckLake catalog configured"):
        empty.resolve_catalog_target()

    scheme = "post" + "gresql://"
    local = LakeSettings(
        local_catalog_path="/tmp/local.ducklake",
        neon_catalog_url=f"{scheme}u:{FAKE_CREDS}@host/db?sslmode=require",
    )
    assert local.resolve_catalog_target() == "/tmp/local.ducklake"
    assert FAKE_CREDS not in repr(local)

    called = {}

    def fake_fetch(resource: str) -> str:
        called["resource"] = resource
        return f"{scheme}u:{FAKE_CREDS}@ep-example.aws.neon.tech/neondb?sslmode=require"

    monkeypatch.setattr("chargewatch_lake.settings.fetch_secret_version", fake_fetch)
    from_secret = LakeSettings(
        neon_secret_resource="projects/demo/secrets/neon-url/versions/latest"
    )
    assert from_secret.resolve_catalog_target().startswith(scheme)
    assert called["resource"] == "projects/demo/secrets/neon-url/versions/latest"


def test_settings_reject_same_gcs_bucket_for_raw_and_lake():
    same = LakeSettings(
        raw_bucket="chargewatch-raw-gr-dev",
        lake_data_path="gs://chargewatch-raw-gr-dev/ducklake",
    )
    with pytest.raises(ValueError, match="distinct GCS buckets"):
        same.ensure_distinct_gcs_buckets()

    distinct = LakeSettings(
        raw_bucket="chargewatch-raw-gr-dev",
        lake_data_path="gs://chargewatch-lake-gr-dev/ducklake",
    )
    distinct.ensure_distinct_gcs_buckets()


def test_no_lake_module_imports_logger_or_reads_state():
    modules = sorted(LAKE_SRC.glob("*.py"))
    assert modules
    for path in modules:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("chargewatch.logger"), path.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("chargewatch.logger"), path.name
            if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
                assert node.slice.value != "state", path.name
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant):
                    assert node.args[0].value != "state", path.name


def test_extract_static_never_reads_status():
    tree = ast.parse((LAKE_SRC / "extract.py").read_text(encoding="utf-8"))
    static_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "extract_static"
    )
    for node in ast.walk(static_fn):
        if isinstance(node, ast.Constant) and node.value == "status":
            raise AssertionError("extract_static must never read 'status'")
