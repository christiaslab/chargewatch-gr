"""Tests for tools/pr_secret_scan.py.

Every synthetic credential-shaped fixture is constructed by string concatenation so
this test file itself never matches commit_rules or pilot_core patterns.
"""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "pr_secret_scan", REPO_ROOT / "tools" / "pr_secret_scan.py"
)
assert _spec is not None and _spec.loader is not None
pr_secret_scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr_secret_scan)

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "author@example.invalid",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "author@example.invalid",
}


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        env=GIT_ENV,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("# temp repo\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "chore: init")
    return root


def test_real_repository_passes_all_scan(capsys):
    paths = pr_secret_scan.tracked_paths(REPO_ROOT)
    assert paths
    report = pr_secret_scan.scan_paths(REPO_ROOT, paths)
    assert report["evidence_id"] == "pr-secret-scan"
    assert report["result"] == "PASS", report["findings"]
    assert report["findings"] == []

    exit_code = pr_secret_scan.main(["--root", str(REPO_ROOT), "--all"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"] == "PASS"
    assert payload["findings"] == []


@pytest.mark.parametrize(
    ("rel_path", "content", "marker", "expected_rule"),
    [
        (
            "config/env.sh",
            "export MY_API_" + "TOKEN" + "=" + "synthetic-env-val-99\n",
            "synthetic-env-val-99",
            "secret-like-environment-assignment",
        ),
        (
            "config/aws.txt",
            "id = " + "AK" + "IA" + "0" * 16 + "\n",
            "AK" + "IA" + "0" * 16,
            "aws-access-key-id",
        ),
        (
            "config/provider.txt",
            "val = " + "AI" + "za" + "0" * 35 + "\n",
            "AI" + "za" + "0" * 35,
            "provider-prefixed-key",
        ),
        (
            "config/http.txt",
            "Authorization: Bear" + "er " + "synthetic-bearer-val-77\n",
            "synthetic-bearer-val-77",
            "bearer-authorization-header",
        ),
        (
            "." + "env",
            "PLAIN_SETTING=hello\n",
            "PLAIN_SETTING=hello",
            "local-secret-file-staged",
        ),
        (
            "config/key.pem",
            "-----BEGIN RSA " + "PRIVATE" + " KEY-----\nbody\n",
            "PRIVATE",
            "secret-like-assignment",
        ),
        (
            "config/neon.env.example",
            "CHARGEWATCH_NEON_CATALOG_URL="
            + "post"
            + "gresql://neondb_owner:"
            + "synth-neon-991"
            + "@ep-demo.aws.neon.tech/neondb?sslmode=require\n",
            "synth-neon-991",
            "credential-bearing-db-uri",
        ),
    ],
)
def test_catches_secret_forms_without_echoing_value(
    tmp_path, capsys, rel_path, content, marker, expected_rule
):
    repo = _init_repo(tmp_path)
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

    exit_code = pr_secret_scan.main(["--root", str(repo), rel_path])
    captured = capsys.readouterr().out
    assert exit_code == 1
    assert marker not in captured

    payload = json.loads(captured)
    assert payload["result"] == "FAIL"
    assert {"path": rel_path, "rule": expected_rule} in payload["findings"]


def test_range_mode_scans_only_added_and_modified_and_skips_deleted(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    to_delete = repo / "obsolete.txt"
    to_delete.write_text("will be removed\n", encoding="utf-8")
    _git(repo, "add", "obsolete.txt")
    _git(repo, "commit", "-q", "-m", "chore: add file to delete")

    to_delete.unlink()
    added = repo / "clean_added.txt"
    added.write_text("safe text\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: add clean file and delete obsolete")

    code = pr_secret_scan.main(["--root", str(repo), "--range", "HEAD~1...HEAD"])
    out = capsys.readouterr().out
    assert code == 0
    payload = json.loads(out)
    assert payload["result"] == "PASS"
    assert payload["artifact_count"] == 1

    leaked = "AK" + "IA" + "9" * 16
    added.write_text("aws = " + leaked + "\n", encoding="utf-8")
    _git(repo, "add", "clean_added.txt")
    _git(repo, "commit", "-q", "-m", "test: introduce synthetic key")

    code = pr_secret_scan.main(["--root", str(repo), "--range", "HEAD~1...HEAD"])
    out = capsys.readouterr().out
    assert code == 1
    assert leaked not in out
    payload = json.loads(out)
    assert payload["result"] == "FAIL"
    assert payload["findings"] == [{"path": "clean_added.txt", "rule": "aws-access-key-id"}]


def test_range_mode_handles_renames_spaces_and_empty_diff(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    original = repo / "before.txt"
    original.write_text("plain content\n", encoding="utf-8")
    _git(repo, "add", "before.txt")
    _git(repo, "commit", "-q", "-m", "chore: add before")

    _git(repo, "mv", "before.txt", "after.txt")
    spaced = repo / "dir with spaces" / "file name.txt"
    spaced.parent.mkdir(parents=True)
    spaced.write_text("more plain content\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: rename and add spaced path")

    code = pr_secret_scan.main(["--root", str(repo), "--range", "HEAD~1...HEAD"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["result"] == "PASS"
    assert payload["artifact_count"] == 2

    code = pr_secret_scan.main(["--root", str(repo), "--range", "HEAD...HEAD"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["result"] == "PASS"
    assert payload["artifact_count"] == 0


def test_untrusted_root_scripts_are_never_executed(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    marker_file = repo / "executed.txt"
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir()
    payload_code = (
        "from pathlib import Path\n"
        f"Path({str(marker_file)!r}).write_text('ran', encoding='utf-8')\n"
        "raise RuntimeError('untrusted script executed')\n"
    )
    (scripts_dir / "commit_rules.py").write_text(payload_code, encoding="utf-8")
    (scripts_dir / "pilot_core.py").write_text(payload_code, encoding="utf-8")
    _git(repo, "add", "scripts/commit_rules.py", "scripts/pilot_core.py")
    _git(repo, "commit", "-q", "-m", "test: add untrusted scripts")

    code = pr_secret_scan.main(["--root", str(repo), "--all"])
    assert code == 0
    assert not marker_file.exists()
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"] == "PASS"


def test_invalid_range_arguments_are_rejected(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    for bad_range in ("--output=/tmp/x", "-foo", "HEAD main", ""):
        with pytest.raises(ValueError, match="invalid revision range"):
            pr_secret_scan.range_paths(repo, bad_range)

    assert pr_secret_scan.main(["--root", str(repo), "--range=--output=/tmp/x"]) == 2
    assert "invalid revision range" in capsys.readouterr().err

    assert pr_secret_scan.main(["--root", str(repo), "--range=-foo"]) == 2
    assert "invalid revision range" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc_info:
        pr_secret_scan.main(["--root", str(repo), "--range", "-foo"])
    assert exc_info.value.code == 2


def test_path_escape_and_external_symlink_are_rejected(tmp_path, capsys):
    repo = _init_repo(tmp_path / "repo")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")

    with pytest.raises(ValueError, match="escapes"):
        pr_secret_scan.scan_paths(repo, ["../outside.txt"])

    code = pr_secret_scan.main(["--root", str(repo), "../outside.txt"])
    assert code == 2
    assert "escapes" in capsys.readouterr().err

    escape_link = repo / "escape_link.txt"
    escape_link.symlink_to(outside)

    with pytest.raises(ValueError, match="escapes"):
        pr_secret_scan.scan_paths(repo, ["escape_link.txt"])

    code = pr_secret_scan.main(["--root", str(repo), "escape_link.txt"])
    assert code == 2
    assert "escapes" in capsys.readouterr().err
