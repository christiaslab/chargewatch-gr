#!/usr/bin/env python3
"""Deterministic summarizer and deduplicated GitHub Issue sync for scheduled audits.

Standard library only. Designed for GitHub Actions jobs where an audit job runs
read-only (`contents: read`) and passes only normalized PASS/FAIL check statuses
to a separate notification job (`issues: write`). Never prints or posts raw
command output into a public GitHub issue.

Usage:
    python3 tools/audit_issue_sync.py --summarize [--export-only]
    python3 tools/audit_issue_sync.py --sync [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUDIT_LABEL = "automated-audit"
AUDIT_LABEL_COLOR = "b60205"
AUDIT_LABEL_DESCRIPTION = "Automated scheduled repository audit alerts"
ISSUE_MARKER = "<!-- chargewatch-scheduled-audit -->"
ISSUE_TITLE = "Scheduled audit failed on main"
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_SERVER_URL = "https://github.com"
HTTP_TIMEOUT_SECONDS = 20

# Ordered tuple of (output_key, display_label, outcome_env_var, status_env_var).
CHECK_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("verify_kit", "verify-kit", "OUTCOME_VERIFY_KIT", "AUDIT_VERIFY_KIT"),
    ("secret_scan", "secret-scan", "OUTCOME_SECRET_SCAN", "AUDIT_SECRET_SCAN"),
    ("lint", "ruff-lint", "OUTCOME_LINT", "AUDIT_LINT"),
    ("format", "ruff-format", "OUTCOME_FORMAT", "AUDIT_FORMAT"),
    ("pytest", "pytest", "OUTCOME_PYTEST", "AUDIT_PYTEST"),
    ("dashboard", "dashboard-tests", "OUTCOME_DASHBOARD", "AUDIT_DASHBOARD"),
)

_ALLOWED_STATUSES = frozenset({"PASS", "FAIL"})
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_RUN_ID_RE = re.compile(r"^[0-9]+$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_HTTPS_URL_RE = re.compile(r"^https://[^\s/$.?#].[^\s]*$")

ApiRequester = Callable[[str, str, dict[str, Any] | None, dict[str, str]], tuple[int, Any]]


def _validate_repository(repository: str) -> str:
    parts = repository.split("/")
    if len(parts) != 2:
        raise ValueError(f"invalid repository: {repository!r}")
    for seg in parts:
        if not seg or seg in (".", "..") or not _SEGMENT_RE.fullmatch(seg):
            raise ValueError(f"invalid repository: {repository!r}")
    return repository


def _api_error_detail(data: Any) -> str:
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        cleaned = " ".join(data["message"].split())
        if cleaned:
            return f": {cleaned[:120]}"
    return ""


@dataclass(frozen=True)
class AuditReport:
    """Validated, sanitized status snapshot of a scheduled audit run."""

    checks: tuple[tuple[str, str], ...]
    repository: str
    run_id: str
    sha: str
    server_url: str = DEFAULT_SERVER_URL

    def __post_init__(self) -> None:
        if not self.checks:
            raise ValueError("checks must not be empty")
        for label, status in self.checks:
            if status not in _ALLOWED_STATUSES:
                raise ValueError(f"invalid status for {label!r}: {status!r}")
        _validate_repository(self.repository)
        if not _RUN_ID_RE.fullmatch(self.run_id):
            raise ValueError(f"invalid run_id: {self.run_id!r}")
        if not _SHA_RE.fullmatch(self.sha):
            raise ValueError(f"invalid sha: {self.sha!r}")
        if not _HTTPS_URL_RE.fullmatch(self.server_url):
            raise ValueError(f"invalid server_url: {self.server_url!r}")

    @property
    def passed(self) -> bool:
        return all(status == "PASS" for _, status in self.checks)

    @property
    def failed_checks(self) -> list[str]:
        return [label for label, status in self.checks if status != "PASS"]

    @property
    def run_url(self) -> str:
        return f"{self.server_url.rstrip('/')}/{self.repository}/actions/runs/{self.run_id}"

    @property
    def short_sha(self) -> str:
        return self.sha[:7]

    def render_table(self) -> str:
        lines = ["| Check | Status |", "| --- | --- |"]
        for label, status in self.checks:
            lines.append(f"| `{label}` | `{status}` |")
        return "\n".join(lines)

    def render_failure_body(self) -> str:
        failed = ", ".join(f"`{name}`" for name in self.failed_checks)
        return (
            f"{ISSUE_MARKER}\n"
            f"The scheduled repository audit failed on `main` at commit `{self.short_sha}`.\n\n"
            f"- Failed checks: {failed}\n"
            f"- Workflow run: {self.run_url}\n\n"
            f"{self.render_table()}\n\n"
            "Raw command output is omitted from this issue; inspect the linked workflow run.\n"
        )

    def render_failure_comment(self) -> str:
        failed = ", ".join(f"`{name}`" for name in self.failed_checks)
        return (
            f"Scheduled audit still failing on `main` at commit `{self.short_sha}`.\n\n"
            f"- Failed checks: {failed}\n"
            f"- Workflow run: {self.run_url}\n\n"
            f"{self.render_table()}\n"
        )

    def render_recovery_comment(self) -> str:
        return (
            f"All scheduled audit checks passed on `main` at commit `{self.short_sha}`.\n\n"
            f"- Workflow run: {self.run_url}\n\n"
            f"{self.render_table()}\n\n"
            "Closing this issue automatically.\n"
        )


def normalize_step_outcome(outcome: str | None) -> str:
    """Convert a GitHub Actions step outcome into strict PASS or FAIL."""
    return "PASS" if (outcome or "").strip().lower() == "success" else "FAIL"


def summarize_from_env(env: Mapping[str, str]) -> dict[str, str]:
    """Read OUTCOME_* environment variables and return normalized output key/value pairs."""
    results: dict[str, str] = {}
    for output_key, _, outcome_env, _ in CHECK_SPECS:
        results[output_key] = normalize_step_outcome(env.get(outcome_env))
    results["overall"] = "PASS" if all(v == "PASS" for v in results.values()) else "FAIL"
    return results


def report_from_env(env: Mapping[str, str]) -> AuditReport:
    """Build a strictly validated AuditReport from workflow notification env vars."""
    job_result = (env.get("AUDIT_JOB_RESULT") or "").strip().lower()
    checks: list[tuple[str, str]] = []
    for _, label, _, status_env in CHECK_SPECS:
        raw = (env.get(status_env) or "").strip().upper()
        if not raw:
            # Fail closed if the audit job exited before exporting check outputs.
            status = "FAIL"
        elif raw in _ALLOWED_STATUSES:
            status = raw
        else:
            raise ValueError(f"unexpected status in {status_env}: {raw!r}")
        checks.append((label, status))

    # Fail closed if AUDIT_JOB_RESULT is missing or non-success.
    if job_result != "success" and all(s == "PASS" for _, s in checks):
        checks.append(("audit-job", "FAIL"))

    return AuditReport(
        checks=tuple(checks),
        repository=(env.get("GITHUB_REPOSITORY") or "").strip(),
        run_id=(env.get("GITHUB_RUN_ID") or "").strip(),
        sha=(env.get("GITHUB_SHA") or "").strip(),
        server_url=(env.get("GITHUB_SERVER_URL") or DEFAULT_SERVER_URL).strip(),
    )


def _default_requester(
    method: str,
    url: str,
    payload: dict[str, Any] | None,
    headers: dict[str, str],
) -> tuple[int, Any]:
    if not _HTTPS_URL_RE.fullmatch(url):
        raise ValueError(f"refusing non-HTTPS URL: {url!r}")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        try:
            parsed: Any = json.loads(body) if body else None
        except json.JSONDecodeError:
            parsed = {"message": body[:200]}
        return err.code, parsed


class GitHubIssueClient:
    """Minimal GitHub REST client scoped strictly to labels and issues on one repository."""

    def __init__(
        self,
        repository: str,
        credential: str,
        *,
        api_url: str = DEFAULT_API_URL,
        requester: ApiRequester = _default_requester,
    ) -> None:
        _validate_repository(repository)
        if not credential:
            raise ValueError("AUDIT_GH_AUTH or GITHUB_TOKEN is required")
        if not _HTTPS_URL_RE.fullmatch(api_url):
            raise ValueError(f"invalid api_url: {api_url!r}")
        self._repository = repository
        self._api_url = api_url.rstrip("/")
        self._requester = requester
        auth_header = " ".join(("Bearer", credential))
        self._headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": auth_header,
            "Content-Type": "application/json",
            "User-Agent": "chargewatch-gr-scheduled-audit",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        url = f"{self._api_url}/repos/{self._repository}{path}"
        return self._requester(method, url, payload, dict(self._headers))

    def find_open_audit_issue(self) -> int | None:
        query = urllib.parse.urlencode({"state": "open", "labels": AUDIT_LABEL, "per_page": 100})
        status, data = self._call("GET", f"/issues?{query}")
        if status != 200 or not isinstance(data, list):
            raise RuntimeError(f"failed to list issues (HTTP {status}){_api_error_detail(data)}")
        issues = [item for item in data if isinstance(item, dict) and "pull_request" not in item]
        for item in issues:
            if ISSUE_MARKER in (item.get("body") or ""):
                return int(item["number"])
        for item in issues:
            if item.get("title") == ISSUE_TITLE:
                return int(item["number"])
        return None

    def ensure_label(self) -> None:
        status, data = self._call(
            "POST",
            "/labels",
            {
                "name": AUDIT_LABEL,
                "color": AUDIT_LABEL_COLOR,
                "description": AUDIT_LABEL_DESCRIPTION,
            },
        )
        if status not in (200, 201, 422):
            raise RuntimeError(
                f"failed to ensure label {AUDIT_LABEL!r} (HTTP {status}){_api_error_detail(data)}"
            )

    def create_issue(self, title: str, body: str) -> int:
        status, data = self._call(
            "POST",
            "/issues",
            {"title": title, "body": body, "labels": [AUDIT_LABEL]},
        )
        if status != 201 or not isinstance(data, dict) or "number" not in data:
            raise RuntimeError(f"failed to create issue (HTTP {status}){_api_error_detail(data)}")
        return int(data["number"])

    def comment_issue(self, issue_number: int, body: str) -> None:
        status, data = self._call("POST", f"/issues/{issue_number}/comments", {"body": body})
        if status != 201:
            raise RuntimeError(
                f"failed to comment on issue #{issue_number} (HTTP {status})"
                f"{_api_error_detail(data)}"
            )

    def close_issue(self, issue_number: int) -> None:
        status, data = self._call(
            "PATCH",
            f"/issues/{issue_number}",
            {"state": "closed", "state_reason": "completed"},
        )
        if status != 200:
            raise RuntimeError(
                f"failed to close issue #{issue_number} (HTTP {status}){_api_error_detail(data)}"
            )


def sync_audit_issue(
    report: AuditReport,
    *,
    client: GitHubIssueClient,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Open, update, or auto-close the single deduplicated scheduled-audit issue."""
    existing = client.find_open_audit_issue()

    if report.passed:
        if existing is None:
            return {"action": "noop", "overall": "PASS", "issue_number": None, "dry_run": dry_run}
        if dry_run:
            return {
                "action": "would_close",
                "overall": "PASS",
                "issue_number": existing,
                "dry_run": True,
            }
        client.comment_issue(existing, report.render_recovery_comment())
        client.close_issue(existing)
        return {
            "action": "closed",
            "overall": "PASS",
            "issue_number": existing,
            "dry_run": False,
        }

    if existing is not None:
        if dry_run:
            return {
                "action": "would_comment",
                "overall": "FAIL",
                "failed_checks": report.failed_checks,
                "issue_number": existing,
                "dry_run": True,
            }
        client.comment_issue(existing, report.render_failure_comment())
        return {
            "action": "commented",
            "overall": "FAIL",
            "failed_checks": report.failed_checks,
            "issue_number": existing,
            "dry_run": False,
        }

    if dry_run:
        return {
            "action": "would_open",
            "overall": "FAIL",
            "failed_checks": report.failed_checks,
            "issue_number": None,
            "dry_run": True,
        }

    client.ensure_label()
    created = client.create_issue(ISSUE_TITLE, report.render_failure_body())
    return {
        "action": "opened",
        "overall": "FAIL",
        "failed_checks": report.failed_checks,
        "issue_number": created,
        "dry_run": False,
    }


def _write_github_output(path: Path, values: Mapping[str, str]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def _write_step_summary(path: Path, results: Mapping[str, str]) -> None:
    lines = ["## Scheduled Audit Summary", "", "| Check | Status |", "| --- | --- |"]
    for output_key, label, _, _ in CHECK_SPECS:
        lines.append(f"| `{label}` | `{results[output_key]}` |")
    lines.append("")
    lines.append(f"Overall: **{results['overall']}**")
    lines.append("")
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main(
    argv: list[str] | None = None,
    *,
    requester: ApiRequester = _default_requester,
) -> int:
    parser = argparse.ArgumentParser(description="Summarize or sync scheduled audit status.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--summarize",
        action="store_true",
        help="Normalize OUTCOME_* env vars to PASS/FAIL and write GITHUB_OUTPUT.",
    )
    mode.add_argument(
        "--sync",
        action="store_true",
        help="Open, comment on, or auto-close the deduplicated automated-audit GitHub issue.",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="With --summarize, exit 0 so GitHub Actions preserves job outputs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect open issues without mutating GitHub state (only with --sync).",
    )
    args = parser.parse_args(argv)

    if args.summarize:
        results = summarize_from_env(os.environ)
        github_output = os.environ.get("GITHUB_OUTPUT")
        if github_output:
            _write_github_output(Path(github_output), results)
        step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if step_summary:
            _write_step_summary(Path(step_summary), results)
        print(json.dumps(results, sort_keys=True))
        if args.export_only:
            return 0
        return 0 if results["overall"] == "PASS" else 1

    report = report_from_env(os.environ)
    credential = (os.environ.get("AUDIT_GH_AUTH") or os.environ.get("GITHUB_TOKEN") or "").strip()
    api_url = (os.environ.get("GITHUB_API_URL") or DEFAULT_API_URL).strip()
    client = GitHubIssueClient(report.repository, credential, api_url=api_url, requester=requester)
    outcome = sync_audit_issue(report, client=client, dry_run=args.dry_run)
    print(json.dumps(outcome, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
