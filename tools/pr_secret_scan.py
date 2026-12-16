#!/usr/bin/env python3
"""Deterministic secret and staged-content scanner for PR diffs and full-repo checks.

Reuses the PAES kit rules in ``scripts/commit_rules.py`` and ``scripts/pilot_core.py``
over a git revision range (``--range``), all tracked files (``--all``), or explicit
relative paths. Reports only paths and rule names, never matched text.

Usage:
    python3 tools/pr_secret_scan.py --all
    python3 tools/pr_secret_scan.py --range origin/main...HEAD
    python3 tools/pr_secret_scan.py [--root DIR] [PATH ...]

Exit 0 on PASS, 1 on FAIL, 2 on usage or git error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOL_ROOT = Path(__file__).resolve().parent.parent
GIT_TIMEOUT_SECONDS = 30
# Detect database connection URIs carrying literal user:password credentials
# (such as Neon/Postgres catalog URLs) while ignoring redacted `***@` forms.
_DB_CREDENTIAL_URI_RE = re.compile(
    r"(?i)\b(?:ducklake:)?postgres(?:ql)?://(?!\*\*\*@)[^/\s:@'\"]+:[^/\s@'\"]+@[^/\s'\"]+"
)


def _load_script_module(name: str) -> Any:
    """Load a kit script exclusively from this tool repository's ``scripts/`` directory."""
    path = TOOL_ROOT / "scripts" / f"{name}.py"
    if not path.is_file():
        raise RuntimeError(f"required scanner module not found: scripts/{name}.py")
    spec = importlib.util.spec_from_file_location(f"_pr_secret_scan_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load scanner module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _normalize_relative_path(root: Path, raw_path: str) -> str:
    """Validate that ``raw_path`` stays inside ``root`` and return its POSIX relative path."""
    if not raw_path or "\x00" in raw_path:
        raise ValueError(f"invalid path: {raw_path!r}")
    candidate = Path(raw_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"path escapes repository root: {raw_path}")
    if resolved == root:
        raise ValueError(f"path must name a file inside repository root: {raw_path}")
    return resolved.relative_to(root).as_posix()


def _validate_rev_range(rev_range: str) -> str:
    """Validate that a git revision range is non-empty, non-flag, and single-token."""
    if not rev_range or rev_range.startswith("-"):
        raise ValueError(f"invalid revision range: {rev_range!r}")
    if "\x00" in rev_range or any(ch.isspace() for ch in rev_range):
        raise ValueError(f"invalid revision range: {rev_range!r}")
    return rev_range


def tracked_paths(root: Path) -> list[str]:
    """Return all tracked relative paths in ``root`` that currently exist as files."""
    resolved_root = root.resolve()
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=resolved_root,
        check=True,
        capture_output=True,
        timeout=GIT_TIMEOUT_SECONDS,
    )
    paths = [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]
    return [rel for rel in paths if (resolved_root / rel).is_file()]


def range_paths(root: Path, rev_range: str) -> list[str]:
    """Return added/modified/copied/renamed files in ``rev_range`` that exist in ``root``."""
    safe_range = _validate_rev_range(rev_range)
    resolved_root = root.resolve()
    result = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=ACMR", "-z", safe_range, "--"],
        cwd=resolved_root,
        check=True,
        capture_output=True,
        timeout=GIT_TIMEOUT_SECONDS,
    )
    paths = [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]
    return [rel for rel in paths if (resolved_root / rel).is_file()]


def scan_paths(root: Path, relative_paths: list[str]) -> dict[str, Any]:
    """Run ``commit_rules`` and ``pilot_core`` checks over ``relative_paths`` under ``root``."""
    resolved_root = root.resolve()
    normalized = sorted(
        dict.fromkeys(_normalize_relative_path(resolved_root, p) for p in relative_paths)
    )

    commit_rules = _load_script_module("commit_rules")
    pilot_core = _load_script_module("pilot_core")

    rules_report: dict[str, Any] = commit_rules.scan_staged(resolved_root, normalized)

    entries: dict[str, bytes] = {}
    for rel in normalized:
        full = resolved_root / rel
        if full.is_file():
            entries[rel] = full.read_bytes()
    pilot_report: dict[str, Any] = pilot_core.scan_staged_entries(entries, [], [])

    seen: set[tuple[str, str]] = set()
    findings: list[dict[str, str]] = []
    project_findings: list[dict[str, str]] = []
    for rel, raw in entries.items():
        text = raw.decode("utf-8", errors="ignore")
        if _DB_CREDENTIAL_URI_RE.search(text):
            project_findings.append({"path": rel, "rule": "credential-bearing-db-uri"})
    for item in [*rules_report["findings"], *pilot_report["findings"], *project_findings]:
        pair = (str(item["path"]), str(item["rule"]))
        if pair not in seen:
            seen.add(pair)
            findings.append({"path": pair[0], "rule": pair[1]})
    findings.sort(key=lambda item: (item["path"], item["rule"]))

    advisories: list[dict[str, str]] = sorted(
        [
            {
                "path": str(item["path"]),
                "rule": str(item["rule"]),
                "term": str(item["term"]),
            }
            for item in rules_report["advisories"]
        ],
        key=lambda item: (item["path"], item["rule"], item["term"]),
    )

    return {
        "evidence_id": "pr-secret-scan",
        "artifact_count": len(normalized),
        "result": "FAIL" if findings else "PASS",
        "findings": findings,
        "advisories": advisories,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan tracked files, a git diff range, or explicit paths for secrets."
    )
    parser.add_argument("--root", type=Path, default=Path.cwd())
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--all",
        action="store_true",
        help="Scan all tracked files in the repository.",
    )
    mode.add_argument(
        "--range",
        dest="rev_range",
        metavar="REV_RANGE",
        help="Scan files added, modified, copied, or renamed in REV_RANGE.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Explicit relative paths to scan (mutually exclusive with --all and --range).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.paths and (args.all or args.rev_range):
        print("usage: positional paths cannot be combined with --all or --range", file=sys.stderr)
        return 2

    root = args.root.resolve()
    if not (root / ".git").exists():
        print(f"usage: not a git checkout: {root}", file=sys.stderr)
        return 2

    try:
        if args.paths:
            targets = list(args.paths)
        elif args.rev_range:
            targets = range_paths(root, args.rev_range)
        else:
            targets = tracked_paths(root)
        report = scan_paths(root, targets)
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", errors="replace").strip() if error.stderr else ""
        print(f"git error: {detail or error}", file=sys.stderr)
        return 2
    except subprocess.TimeoutExpired as error:
        print(f"git error: command timed out after {error.timeout}s", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["result"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
