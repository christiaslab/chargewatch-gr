"""Security, credential-redaction, and static guardrail tests for packages/lake."""

from __future__ import annotations

import ast
import re
import traceback
from pathlib import Path

import duckdb
import pytest

from chargewatch_lake.catalog import (
    GOLD_ALIAS,
    CatalogConfigError,
    _register_gcs_filesystem,
    attach_gold,
    connect_ducklake,
    redact_catalog_uri,
    validate_postgres_catalog_url,
)
from chargewatch_lake.cli import main as cli_main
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


def test_validate_postgres_catalog_url_rejects_pooler():
    url = (
        f"{PG_SCHEME}neondb_owner:{FAKE_CREDS}"
        "@ep-example-123-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )
    with pytest.raises(CatalogConfigError, match="-pooler") as exc_info:
        validate_postgres_catalog_url(url)
    assert FAKE_CREDS not in str(exc_info.value)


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


@pytest.mark.parametrize(
    "url",
    [
        f"{PG_SCHEME}owner:se'{FAKE_CREDS}@ep-example.aws.neon.tech/neondb",
        f"{PG_SCHEME}owner:se'{FAKE_CREDS}@ep-example-pooler.aws.neon.tech/neondb?sslmode=require",
        f"{PG_SCHEME}/neondb?options={FAKE_CREDS}",
        FAKE_CREDS,
    ],
)
def test_a_malformed_url_is_never_quoted(url):
    with pytest.raises(CatalogConfigError) as exc_info:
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


def test_attach_gold_checks_the_url_and_never_leaks_the_password():
    class FakeCon:
        def execute(self, sql: str):
            if sql.startswith("ATTACH "):
                raise RuntimeError(f"driver error echoing {sql} and raw {FAKE_CREDS}")

    host = f"{PG_SCHEME}owner:{FAKE_CREDS}@ep-example.aws.neon.tech/neondb"
    with pytest.raises(RuntimeError, match="Failed to attach the Gold database") as exc_info:
        attach_gold(FakeCon(), f"{host}?sslmode=require")  # type: ignore[arg-type]
    assert FAKE_CREDS not in str(exc_info.value)
    with pytest.raises(CatalogConfigError, match="sslmode=require") as exc_info:
        attach_gold(FakeCon(), host)  # type: ignore[arg-type]
    assert FAKE_CREDS not in str(exc_info.value)


@pytest.mark.parametrize(
    "command",
    [
        ["load", "--day", "2026-12-17"],
        ["validate", "--day", "2026-12-17"],
        ["silver", "--day", "2026-12-17"],
        ["gold", "--day", "2026-12-17"],
        ["daily", "--raw-dir", "."],
    ],
)
def test_cli_never_prints_the_password_of_a_lost_connection(monkeypatch, command):
    url = f"{PG_SCHEME}owner:{FAKE_CREDS}@ep-example.aws.neon.tech/neondb?sslmode=require"

    class LostCon:
        def execute(self, *_args: object):
            raise duckdb.IOException(f'Unable to connect to Postgres at "{url}": refused')

        def close(self) -> None:
            return None

    monkeypatch.delenv("CHARGEWATCH_LOCAL_CATALOG_PATH", raising=False)
    monkeypatch.setenv("CHARGEWATCH_NEON_CATALOG_URL", url)
    monkeypatch.setenv("CHARGEWATCH_GOLD_SECRET_RESOURCE", "projects/demo/gold")
    monkeypatch.setattr("chargewatch_lake.settings.fetch_secret_version", lambda _name: url)
    monkeypatch.setattr("chargewatch_lake.cli.connect_ducklake", lambda *_args: LostCon())
    with pytest.raises(RuntimeError, match="Unable to connect to Postgres") as exc_info:
        cli_main(command)
    shown = "".join(traceback.format_exception(exc_info.value))
    assert FAKE_CREDS not in shown


@pytest.mark.parametrize("command", ["gold", "daily"])
def test_cli_never_prints_the_password_of_gold(monkeypatch, tmp_path, capsys, command):
    url = f"{PG_SCHEME}owner:{{}}@ep-example.aws.neon.tech/neondb?sslmode=require"
    in_gold = FAKE_CREDS[::-1]
    local = connect_ducklake(str(tmp_path / "catalog.ducklake"), str(tmp_path / "lake"))
    attached = []

    def attach(con: duckdb.DuckDBPyConnection, target: str) -> None:
        attached.append(target)
        con.execute(f"ATTACH ':memory:' AS {GOLD_ALIAS}")

    def lost(*_args: object):
        raise duckdb.IOException(f"connection lost, server said {in_gold} and {FAKE_CREDS}")

    monkeypatch.delenv("CHARGEWATCH_LOCAL_CATALOG_PATH", raising=False)
    monkeypatch.setenv("CHARGEWATCH_NEON_CATALOG_URL", url.format(FAKE_CREDS))
    monkeypatch.setenv("CHARGEWATCH_GOLD_SECRET_RESOURCE", "projects/demo/gold")
    fetch = "chargewatch_lake.settings.fetch_secret_version"
    monkeypatch.setattr(fetch, lambda _name: url.format(in_gold))
    monkeypatch.setattr("chargewatch_lake.cli.connect_ducklake", lambda *_args: local)
    monkeypatch.setattr("chargewatch_lake.cli.attach_gold", attach)
    for module in ("cli", "daily"):
        monkeypatch.setattr(f"chargewatch_lake.{module}.build_gold", lost)

    if command == "daily":
        assert cli_main([command, "--days", "1", "--raw-dir", str(tmp_path)]) == 1
        shown = capsys.readouterr().err
    else:
        with pytest.raises(RuntimeError) as exc_info:
            cli_main([command, "--day", "2026-12-17"])
        shown = "".join(traceback.format_exception(exc_info.value))
    assert attached == [url.format(in_gold)]
    assert "connection lost, server said *** and ***" in shown


def test_agent_ro_only_reads_gold_and_has_no_login():
    script = (LAKE_SRC / "sql" / "agent_ro.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in script.splitlines() if not line.strip().startswith("--"))
    assert re.findall(r"(?:ALTER DEFAULT .+)?\b(?:GRANT|REVOKE) [^;']+", code) == [
        "REVOKE ALL ON SCHEMA public FROM PUBLIC, agent_ro",
        "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, agent_ro",
        "REVOKE ALL ON DATABASE %I FROM agent_ro",
        "REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC",
        "GRANT CONNECT ON DATABASE %I TO agent_ro",
        "REVOKE ALL ON SCHEMA gold FROM agent_ro",
        "REVOKE ALL ON ALL TABLES IN SCHEMA gold FROM agent_ro",
        "GRANT USAGE ON SCHEMA gold TO agent_ro",
        "GRANT SELECT ON ALL TABLES IN SCHEMA gold TO agent_ro",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO agent_ro",
    ]
    assert re.findall(r"(?:CREATE|ALTER) ROLE .*", code) == ["CREATE ROLE agent_ro NOLOGIN;"]
    assert "PASSWORD" not in code.upper()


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


def test_gold_needs_its_own_setting_unless_the_catalog_is_local(monkeypatch):
    catalog = f"{PG_SCHEME}owner@ep-catalog.aws.neon.tech/neondb?sslmode=require"
    gold = f"{PG_SCHEME}owner@ep-gold.aws.neon.tech/neondb?sslmode=require"
    stored = {"projects/demo/gold": gold, "projects/demo/no-url": "ep-gold/neondb"}
    fetch = "chargewatch_lake.settings.fetch_secret_version"
    monkeypatch.setattr(fetch, stored.__getitem__)
    monkeypatch.delenv("CHARGEWATCH_GOLD_SECRET_RESOURCE", raising=False)

    with pytest.raises(ValueError, match="No Gold database configured"):
        LakeSettings().resolve_gold_target(catalog)
    own = LakeSettings(gold_secret_resource="projects/demo/gold")
    assert own.resolve_gold_target(catalog) == gold
    assert own.resolve_gold_target("/tmp/local.ducklake") == "/tmp/local.ducklake"
    # Any other text would make a local file and write Gold there.
    with pytest.raises(CatalogConfigError, match="expected a postgres://"):
        LakeSettings(gold_secret_resource="projects/demo/no-url").resolve_gold_target(catalog)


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
