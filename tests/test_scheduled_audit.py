"""Workflow security guards and offline unit tests for tools/audit_issue_sync.py."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
CI_WORKFLOW = WORKFLOWS_DIR / "ci.yml"
SCHEDULED_WORKFLOW = WORKFLOWS_DIR / "scheduled-audit.yml"
SECURITY_WORKFLOW = WORKFLOWS_DIR / "security.yml"

_PINNED_SHA_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_BLOCK_SCALAR_RE = re.compile(r"^[|>][+-]?\d?[+-]?$")


def _load_sync_module() -> Any:
    path = ROOT / "tools" / "audit_issue_sync.py"
    spec = importlib.util.spec_from_file_location("audit_issue_sync", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SYNC = _load_sync_module()


def _workflow_files() -> list[Path]:
    files = sorted([*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml")])
    assert files, "no workflow files found under .github/workflows/"
    return files


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def _run_blocks(text: str) -> list[str]:
    """Extract single-line, block-scalar, and plain multi-line `run:` scripts."""
    lines = text.splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        match = re.match(r"^(\s*(?:-\s*)?)run:\s*(.*)$", lines[idx])
        if not match:
            idx += 1
            continue
        indent = len(match.group(1))
        rest = _strip_yaml_comment(match.group(2)).strip()
        idx += 1
        body: list[str] = []
        if rest and not _BLOCK_SCALAR_RE.fullmatch(rest):
            body.append(rest)
        while idx < len(lines):
            line = lines[idx]
            if line.strip() and (len(line) - len(line.lstrip())) <= indent:
                break
            body.append(line)
            idx += 1
        blocks.append("\n".join(body))
    return blocks


def _step_blocks(text: str) -> list[str]:
    """Split workflow text into individual step blocks starting at `- name:` or `- uses:`."""
    lines = text.splitlines()
    blocks: list[str] = []
    idx = 0
    while idx < len(lines):
        match = re.match(r"^(\s+)-\s+(?:name|uses|run|id):", lines[idx])
        if not match:
            idx += 1
            continue
        indent = len(match.group(1))
        chunk = [lines[idx]]
        idx += 1
        while idx < len(lines):
            line = lines[idx]
            stripped = line.lstrip()
            line_indent = len(line) - len(stripped)
            if stripped and not stripped.startswith("#"):
                if line_indent < indent or (line_indent == indent and stripped.startswith("- ")):
                    break
            chunk.append(line)
            idx += 1
        blocks.append("\n".join(chunk))
    return blocks


def _job_sections(text: str) -> dict[str, str]:
    """Split the `jobs:` block into `{job_name: raw_section}`."""
    jobs_match = re.search(r"^jobs:\s*$", text, re.MULTILINE)
    assert jobs_match is not None, "missing top-level jobs: block"
    lines = text[jobs_match.end() :].splitlines()
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        job_header = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if job_header:
            current = job_header.group(1)
            sections[current] = [line]
        elif current is not None:
            sections[current].append(line)
    return {name: "\n".join(body) for name, body in sections.items()}


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_all_workflows_declare_top_level_permissions_and_pin_actions(path: Path):
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^permissions:\s*(?:#.*)?$", text, re.MULTILINE), (
        f"{path.name} missing explicit top-level permissions:"
    )
    uses_refs = re.findall(r"^\s*-?\s*uses:\s*([^\s#]+)", text, re.MULTILINE)
    assert uses_refs, f"{path.name} declares no actions"
    for ref in uses_refs:
        assert _PINNED_SHA_RE.fullmatch(ref), f"{path.name}: unpinned action {ref!r}"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_all_checkouts_disable_persisted_credentials(path: Path):
    text = path.read_text(encoding="utf-8")
    checkout_steps = [
        block
        for block in _step_blocks(text)
        if re.search(r"uses:\s*actions/checkout@[0-9a-f]{40}", block)
    ]
    assert checkout_steps, f"{path.name} has no actions/checkout step"
    for block in checkout_steps:
        uncommented = "\n".join(_strip_yaml_comment(line) for line in block.splitlines())
        assert re.search(r"^\s+persist-credentials:\s*false\s*$", uncommented, re.MULTILINE), (
            f"{path.name}: checkout step missing persist-credentials: false"
        )


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_all_workflows_avoid_expression_injection_in_run_blocks(path: Path):
    text = path.read_text(encoding="utf-8")
    for block in _run_blocks(text):
        assert "${{" not in block, f"{path.name}: expression interpolation in run block: {block!r}"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_pull_request_workflows_never_request_write_permissions(path: Path):
    text = path.read_text(encoding="utf-8")
    uncommented = "\n".join(_strip_yaml_comment(line) for line in text.splitlines())
    has_pr_trigger = bool(
        re.search(
            r"(?:^\s+pull_request(?:_target)?:|^on:\s*(?:\[[^\]]*\b)?pull_request(?:_target)?\b)",
            uncommented,
            re.MULTILINE,
        )
    )
    if has_pr_trigger:
        assert not re.search(r"\bwrite(?:-all)?\b", uncommented), (
            f"{path.name} triggers on pull_request and must not request write permissions"
        )


def test_scheduled_audit_workflow_invariants():
    text = SCHEDULED_WORKFLOW.read_text(encoding="utf-8")
    uncommented = "\n".join(_strip_yaml_comment(line) for line in text.splitlines())
    assert "pull_request" not in uncommented
    assert not re.search(r"^\s+push:", uncommented, re.MULTILINE)
    assert "schedule:" in uncommented
    assert "workflow_dispatch:" in uncommented
    assert "default: false" in uncommented
    assert "concurrency:" in uncommented

    jobs_start = uncommented.index("\njobs:")
    top_section = uncommented[:jobs_start]
    assert not re.search(r"\bwrite(?:-all)?\b", top_section)

    jobs = _job_sections(uncommented)
    assert set(jobs) == {"audit", "notify", "enforce"}
    assert not re.search(r"\bwrite(?:-all)?\b", jobs["audit"])
    assert not re.search(r"\bwrite(?:-all)?\b", jobs["enforce"])

    # The only write permission in the entire workflow must be `issues: write` in `notify`.
    write_lines = [
        line.strip()
        for line in jobs["notify"].splitlines()
        if re.search(r"\bwrite(?:-all)?\b", line)
    ]
    assert write_lines == ["issues: write"]
    assert "github.ref == 'refs/heads/main'" in jobs["notify"]
    assert "github.event_name == 'schedule'" in jobs["notify"]
    assert "inputs.sync_issue == true" in jobs["notify"]
    assert "always()" not in jobs["notify"]
    assert "--export-only" in jobs["audit"]


def test_security_workflow_avoids_duplicate_schedule_and_ci_runs_guard_suite():
    sec_text = "\n".join(
        _strip_yaml_comment(line)
        for line in SECURITY_WORKFLOW.read_text(encoding="utf-8").splitlines()
    )
    assert "schedule:" not in sec_text
    assert "pull_request:" in sec_text
    sec_runs = "\n".join(_run_blocks(sec_text))
    assert "tools/pr_secret_scan.py" in sec_runs
    assert "pytest" not in sec_runs

    ci_text = "\n".join(
        _strip_yaml_comment(line) for line in CI_WORKFLOW.read_text(encoding="utf-8").splitlines()
    )
    assert "pull_request:" in ci_text
    assert not re.search(r"^\s+paths(?:-ignore)?:", ci_text, re.MULTILINE)
    ci_runs = "\n".join(_run_blocks(ci_text))
    assert "pytest tests packages/lake/tests" in ci_runs


def test_normalize_step_outcome_is_fail_closed():
    assert SYNC.normalize_step_outcome("success") == "PASS"
    assert SYNC.normalize_step_outcome("SUCCESS") == "PASS"
    for bad in ("failure", "cancelled", "skipped", "", None, "unknown"):
        assert SYNC.normalize_step_outcome(bad) == "FAIL"


def test_summarize_from_env_all_pass_and_partial_fail():
    all_ok = {outcome_env: "success" for _, _, outcome_env, _ in SYNC.CHECK_SPECS}
    res_ok = SYNC.summarize_from_env(all_ok)
    assert res_ok["overall"] == "PASS"
    assert all(v == "PASS" for v in res_ok.values())

    partial = dict(all_ok)
    partial["OUTCOME_PYTEST"] = "failure"
    partial["OUTCOME_DASHBOARD"] = "skipped"
    res_fail = SYNC.summarize_from_env(partial)
    assert res_fail["overall"] == "FAIL"
    assert res_fail["pytest"] == "FAIL"
    assert res_fail["dashboard"] == "FAIL"
    assert res_fail["verify_kit"] == "PASS"


def _base_sync_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "AUDIT_JOB_RESULT": "success",
        "GITHUB_REPOSITORY": "pchristias/chargewatch-gr",
        "GITHUB_RUN_ID": "123456789",
        "GITHUB_SHA": "919698babcdef1234567890",
        "GITHUB_SERVER_URL": "https://github.com",
    }
    for _, _, _, status_env in SYNC.CHECK_SPECS:
        env[status_env] = "PASS"
    if overrides:
        env.update(overrides)
    return env


def test_report_from_env_fail_closed_and_strict_validation():
    ok_report = SYNC.report_from_env(_base_sync_env())
    assert ok_report.passed is True
    assert (
        ok_report.run_url == "https://github.com/pchristias/chargewatch-gr/actions/runs/123456789"
    )

    # Missing output env var fails closed as FAIL.
    missing_report = SYNC.report_from_env(_base_sync_env({"AUDIT_VERIFY_KIT": ""}))
    assert missing_report.passed is False
    assert "verify-kit" in missing_report.failed_checks

    # Empty or failed AUDIT_JOB_RESULT fails closed even when check outputs are PASS.
    for bad_job_result in ("", "failure", "cancelled"):
        bad_report = SYNC.report_from_env(_base_sync_env({"AUDIT_JOB_RESULT": bad_job_result}))
        assert bad_report.passed is False
        assert "audit-job" in bad_report.failed_checks

    # Arbitrary untrusted status text is rejected instead of reaching a public issue.
    with pytest.raises(ValueError, match="unexpected status"):
        SYNC.report_from_env(_base_sync_env({"AUDIT_LINT": "SECRET_LEAK"}))

    for bad_repo in ("bad repo", "owner/..", "./repo", "onlyone", "a/b/c"):
        with pytest.raises(ValueError, match="invalid repository"):
            SYNC.report_from_env(_base_sync_env({"GITHUB_REPOSITORY": bad_repo}))

    with pytest.raises(ValueError, match="invalid server_url"):
        SYNC.report_from_env(_base_sync_env({"GITHUB_SERVER_URL": "http://insecure.example"}))


class _FakeGitHub:
    def __init__(
        self,
        open_issues: list[dict[str, Any]] | None = None,
        label_status: int = 201,
        overrides: dict[tuple[str, str], tuple[int, Any]] | None = None,
    ):
        self.open_issues = open_issues or []
        self.label_status = label_status
        self.overrides = overrides or {}
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None,
        headers: dict[str, str],
    ) -> tuple[int, Any]:
        assert headers["Authorization"].split(" ", 1) == ["Bearer", "dummyauth"]
        self.calls.append((method, url, payload))
        for (m, suffix), resp in self.overrides.items():
            if method == m and suffix in url:
                return resp
        if method == "GET" and "/issues?" in url:
            return 200, self.open_issues
        if method == "POST" and url.endswith("/labels"):
            return self.label_status, {"name": SYNC.AUDIT_LABEL}
        if method == "POST" and url.endswith("/issues"):
            return 201, {"number": 99}
        if method == "POST" and url.endswith("/comments"):
            return 201, {"id": 500}
        if method == "PATCH" and "/issues/" in url:
            return 200, {"state": "closed"}
        raise AssertionError(f"unexpected request: {method} {url}")


def test_sync_audit_issue_opens_single_issue_on_failure_and_tolerates_existing_label():
    fake = _FakeGitHub(open_issues=[], label_status=422)
    client = SYNC.GitHubIssueClient("pchristias/chargewatch-gr", "dummyauth", requester=fake)
    report = SYNC.report_from_env(_base_sync_env({"AUDIT_SECRET_SCAN": "FAIL"}))

    result = SYNC.sync_audit_issue(report, client=client)
    assert result == {
        "action": "opened",
        "overall": "FAIL",
        "failed_checks": ["secret-scan"],
        "issue_number": 99,
        "dry_run": False,
    }
    assert [m for m, _, _ in fake.calls] == ["GET", "POST", "POST"]
    create_payload = fake.calls[2][2]
    assert create_payload is not None
    assert create_payload["labels"] == [SYNC.AUDIT_LABEL]
    assert SYNC.ISSUE_MARKER in create_payload["body"]
    assert "| `secret-scan` | `FAIL` |" in create_payload["body"]
    assert "| `verify-kit` | `PASS` |" in create_payload["body"]
    assert "Raw command output is omitted" in create_payload["body"]


def test_sync_audit_issue_deduplicates_by_marker_and_title_fallback():
    # Marker match ignores pull requests.
    open_items = [
        {"number": 70, "title": SYNC.ISSUE_TITLE, "body": SYNC.ISSUE_MARKER, "pull_request": {}},
        {"number": 42, "title": "Custom title", "body": f"{SYNC.ISSUE_MARKER}\nold body"},
    ]
    fake = _FakeGitHub(open_issues=open_items)
    client = SYNC.GitHubIssueClient("pchristias/chargewatch-gr", "dummyauth", requester=fake)
    report = SYNC.report_from_env(_base_sync_env({"AUDIT_PYTEST": "FAIL"}))

    result = SYNC.sync_audit_issue(report, client=client)
    assert result["action"] == "commented"
    assert result["issue_number"] == 42
    assert len(fake.calls) == 2
    assert fake.calls[1][1].endswith("/issues/42/comments")

    # Title fallback when marker was edited out.
    title_only = [{"number": 55, "title": SYNC.ISSUE_TITLE, "body": "edited body"}]
    fake_fallback = _FakeGitHub(open_issues=title_only)
    fb_client = SYNC.GitHubIssueClient(
        "pchristias/chargewatch-gr", "dummyauth", requester=fake_fallback
    )
    fb_result = SYNC.sync_audit_issue(report, client=fb_client)
    assert fb_result["action"] == "commented"
    assert fb_result["issue_number"] == 55


def test_sync_audit_issue_closes_open_issue_on_recovery_and_noop_when_clean():
    open_items = [{"number": 42, "title": SYNC.ISSUE_TITLE, "body": SYNC.ISSUE_MARKER}]
    fake = _FakeGitHub(open_issues=open_items)
    client = SYNC.GitHubIssueClient("pchristias/chargewatch-gr", "dummyauth", requester=fake)
    ok_report = SYNC.report_from_env(_base_sync_env())

    closed = SYNC.sync_audit_issue(ok_report, client=client)
    assert closed == {"action": "closed", "overall": "PASS", "issue_number": 42, "dry_run": False}
    assert [(m, u.split("/repos/pchristias/chargewatch-gr")[1]) for m, u, _ in fake.calls] == [
        ("GET", "/issues?state=open&labels=automated-audit&per_page=100"),
        ("POST", "/issues/42/comments"),
        ("PATCH", "/issues/42"),
    ]
    assert fake.calls[2][2] == {"state": "closed", "state_reason": "completed"}

    fake_clean = _FakeGitHub(open_issues=[])
    clean_client = SYNC.GitHubIssueClient(
        "pchristias/chargewatch-gr", "dummyauth", requester=fake_clean
    )
    noop = SYNC.sync_audit_issue(ok_report, client=clean_client)
    assert noop == {"action": "noop", "overall": "PASS", "issue_number": None, "dry_run": False}
    assert len(fake_clean.calls) == 1


def test_sync_audit_issue_dry_run_never_mutates_on_open_comment_or_close():
    fail_report = SYNC.report_from_env(_base_sync_env({"AUDIT_LINT": "FAIL"}))
    ok_report = SYNC.report_from_env(_base_sync_env())
    existing = [{"number": 42, "title": SYNC.ISSUE_TITLE, "body": SYNC.ISSUE_MARKER}]

    fake_open = _FakeGitHub(open_issues=[])
    res_open = SYNC.sync_audit_issue(
        fail_report,
        client=SYNC.GitHubIssueClient(
            "pchristias/chargewatch-gr", "dummyauth", requester=fake_open
        ),
        dry_run=True,
    )
    assert res_open["action"] == "would_open"
    assert len(fake_open.calls) == 1

    fake_comment = _FakeGitHub(open_issues=existing)
    res_comment = SYNC.sync_audit_issue(
        fail_report,
        client=SYNC.GitHubIssueClient(
            "pchristias/chargewatch-gr", "dummyauth", requester=fake_comment
        ),
        dry_run=True,
    )
    assert res_comment["action"] == "would_comment"
    assert res_comment["issue_number"] == 42
    assert len(fake_comment.calls) == 1

    fake_close = _FakeGitHub(open_issues=existing)
    res_close = SYNC.sync_audit_issue(
        ok_report,
        client=SYNC.GitHubIssueClient(
            "pchristias/chargewatch-gr", "dummyauth", requester=fake_close
        ),
        dry_run=True,
    )
    assert res_close["action"] == "would_close"
    assert res_close["issue_number"] == 42
    assert len(fake_close.calls) == 1


def test_github_client_validation_and_http_error_paths(monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(ValueError, match="AUDIT_GH_AUTH"):
        SYNC.GitHubIssueClient("pchristias/chargewatch-gr", "")
    with pytest.raises(ValueError, match="invalid repository"):
        SYNC.GitHubIssueClient("owner/..", "dummyauth")
    with pytest.raises(ValueError, match="invalid api_url"):
        SYNC.GitHubIssueClient("pchristias/chargewatch-gr", "dummyauth", api_url="http://api")

    with pytest.raises(ValueError, match="non-HTTPS"):
        SYNC._default_requester("GET", "http://example.com", None, {})

    def _raise_http_error(*_args: Any, **_kwargs: Any) -> Any:
        raise urllib.error.HTTPError(
            "https://api.github.com/repos/x/y/issues",
            403,
            "Forbidden",
            hdrs={},  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"message": "Resource not accessible"}'),
        )

    monkeypatch.setattr(SYNC.urllib.request, "urlopen", _raise_http_error)
    status, parsed = SYNC._default_requester(
        "GET", "https://api.github.com/repos/x/y/issues", None, {}
    )
    assert status == 403
    assert parsed == {"message": "Resource not accessible"}

    fake_err = _FakeGitHub(overrides={("GET", "/issues?"): (403, {"message": "Forbidden"})})
    err_client = SYNC.GitHubIssueClient(
        "pchristias/chargewatch-gr", "dummyauth", requester=fake_err
    )
    with pytest.raises(RuntimeError, match=r"\(HTTP 403\): Forbidden"):
        err_client.find_open_audit_issue()


def test_cli_summarize_and_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    gh_out = tmp_path / "github_output.txt"
    gh_summary = tmp_path / "step_summary.md"
    for _, _, outcome_env, _ in SYNC.CHECK_SPECS:
        monkeypatch.setenv(outcome_env, "success")
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(gh_summary))

    rc_ok = SYNC.main(["--summarize"])
    assert rc_ok == 0
    assert json.loads(capsys.readouterr().out)["overall"] == "PASS"
    assert "overall=PASS\n" in gh_out.read_text(encoding="utf-8")
    assert "Overall: **PASS**" in gh_summary.read_text(encoding="utf-8")

    monkeypatch.setenv("OUTCOME_VERIFY_KIT", "failure")
    assert SYNC.main(["--summarize"]) == 1
    assert json.loads(capsys.readouterr().out)["overall"] == "FAIL"
    assert SYNC.main(["--summarize", "--export-only"]) == 0
    assert json.loads(capsys.readouterr().out)["overall"] == "FAIL"

    for key, value in _base_sync_env({"AUDIT_VERIFY_KIT": "FAIL"}).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AUDIT_GH_AUTH", "dummyauth")
    fake = _FakeGitHub(open_issues=[])
    assert SYNC.main(["--sync"], requester=fake) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "opened"
    assert out["issue_number"] == 99
