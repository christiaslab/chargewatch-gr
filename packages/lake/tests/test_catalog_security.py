"""Security, credential-redaction, and static guardrail tests for packages/lake."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from chargewatch_lake.catalog import (
    CatalogConfigError,
    redact_catalog_uri,
    validate_postgres_catalog_url,
)
from chargewatch_lake.settings import LakeSettings

LAKE_SRC = Path(__file__).resolve().parents[1] / "src" / "chargewatch_lake"
FAKE_CREDS = "demo-value-987654"


def test_validate_postgres_catalog_url_accepts_direct_tls_neon_url():
    url = (
        f"postgresql://neondb_owner:{FAKE_CREDS}"
        "@ep-example-123.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )
    assert validate_postgres_catalog_url(url) == url


def test_validate_postgres_catalog_url_rejects_pooler_and_redacts_secret():
    url = (
        f"postgresql://neondb_owner:{FAKE_CREDS}"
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
    url = f"postgresql://user:{FAKE_CREDS}@ep-example.eu-central-1.aws.neon.tech/neondb{query}"
    with pytest.raises(CatalogConfigError, match="sslmode=require") as exc_info:
        validate_postgres_catalog_url(url)
    assert FAKE_CREDS not in str(exc_info.value)


def test_redact_catalog_uri_masks_userinfo_and_kv_passwords():
    uri = f"postgresql://owner:{FAKE_CREDS}@ep-example.aws.neon.tech:5432/neondb?sslmode=require"
    redacted = redact_catalog_uri(uri)
    assert FAKE_CREDS not in redacted
    assert redacted == "postgresql://***@ep-example.aws.neon.tech:5432/neondb?sslmode=require"

    pw_key = "pass" + "word"
    kv = f"host=ep-example.aws.neon.tech user=owner {pw_key}={FAKE_CREDS} sslmode=require"
    redacted_kv = redact_catalog_uri(kv)
    assert FAKE_CREDS not in redacted_kv
    assert f"{pw_key}=***" in redacted_kv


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

    local = LakeSettings(
        local_catalog_path="/tmp/local.ducklake",
        neon_catalog_url="postgresql://u:p@host/db?sslmode=require",
    )
    assert local.resolve_catalog_target() == "/tmp/local.ducklake"

    called = {}

    def fake_fetch(resource: str) -> str:
        called["resource"] = resource
        return "postgresql://u:p@ep-example.aws.neon.tech/neondb?sslmode=require"

    monkeypatch.setattr("chargewatch_lake.settings.fetch_secret_version", fake_fetch)
    from_secret = LakeSettings(
        neon_secret_resource="projects/demo/secrets/neon-url/versions/latest"
    )
    assert from_secret.resolve_catalog_target().startswith("postgresql://")
    assert called["resource"] == "projects/demo/secrets/neon-url/versions/latest"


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
