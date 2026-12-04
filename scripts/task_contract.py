#!/usr/bin/env python3
"""Validate a task brief against contracts/task-contract.yaml.

A brief is a JSON object that bounds one unit of work: goal, owned paths, what is
out of scope, the commands that prove completion, and how the result is handed
back. The schema is closed: every field is required or listed as optional, and
any other key is an error. Identifiers are slugs, texts are length-bounded, and
owned paths must be relative, inside the repository and outside the protected
evidence paths. Standard library only.

A valid brief is then compared with every active brief (Decision 0035 point 4):
validation fails when two briefs own the same path or one owns a path nested
under the other's. Each brief's own tasks/ file is left out of the comparison.
Active briefs are found by rule: the tickets in the Open sessions table of the
current hand-off, the working note HANDOFF.md at the root (Decision 0049 point 2), or
when it is absent the hand-off that the AGENTS.md row "Latest session hand-off" points to, in rows whose
state is neither merged nor archived; a section that holds no table and opens
with "None." names no active brief. When the section is absent, every brief whose
branch (type/paes-###-slug) has commits not on main by git cherry and a tip tree
that matches no main commit outside the branch (git log branch..main; a match is
a squash merge); the branch names the brief
tasks/paes-###-slug.json, or every tasks/paes-###-*.json when none matches
exactly. The flag --active replaces the rule with the briefs it names.
Read-only, no network.

Usage: python3 scripts/task_contract.py BRIEF.json [--active [BRIEF.json ...]]
Exit 0 when valid, 1 when invalid or overlapping (errors on stdout), 2 on a usage error.
"""
from __future__ import annotations

import json
import posixpath
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
REQUIRED = ("schema_version", "task_id", "goal", "owned_paths", "out_of_scope", "done_means", "hand_back")
OPTIONAL = ("plan_id", "node_id", "note")

ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_ID_LENGTH = 64
MAX_GOAL_LENGTH = 500
MAX_PATH_LENGTH = 256
MAX_OWNED_PATHS = 64
MAX_OUT_OF_SCOPE = 64
MAX_OUT_OF_SCOPE_LENGTH = 200
MAX_DONE_MEANS = 32
MAX_COMMAND_LENGTH = 500
MAX_HAND_BACK_LENGTH = 500
MAX_NOTE_LENGTH = 1000

# A brief may not own these paths; changing them is a decision or a new record.
PROTECTED_PATHS = (
    "reference/",
    "runs/baseline-2026-08-15-001.yaml",
    "runs/exp-001-in-process-orchestration.json",
    "runs/exp-002-matched-orchestration-confirmation.json",
    "examples/synthetic-dashboard/output/",
    "docs/experiments/",
)


def _id_errors(value: Any, where: str) -> list[str]:
    if not isinstance(value, str) or not value:
        return [f"{where} must be a non-empty string"]
    errors: list[str] = []
    if len(value) > MAX_ID_LENGTH:
        errors.append(f"{where} exceeds {MAX_ID_LENGTH} characters ({len(value)})")
    if not ID_PATTERN.fullmatch(value):
        errors.append(f"{where} must match {ID_PATTERN.pattern}: {value!r}")
    return errors


def _text_errors(value: Any, where: str, limit: int) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return [f"{where} must be a non-empty string"]
    if len(value) > limit:
        return [f"{where} exceeds {limit} characters ({len(value)})"]
    return []


def _list_errors(value: Any, where: str, minimum: int, maximum: int) -> list[str]:
    if not isinstance(value, list):
        return [f"{where} must be a list"]
    if len(value) < minimum:
        return [f"{where} must have at least {minimum} entr{'y' if minimum == 1 else 'ies'}"]
    if len(value) > maximum:
        return [f"{where} exceeds {maximum} entries ({len(value)})"]
    return []


def _path_errors(value: Any, where: str) -> list[str]:
    if not isinstance(value, str) or not value:
        return [f"{where} must be a non-empty string"]
    errors: list[str] = []
    if len(value) > MAX_PATH_LENGTH:
        errors.append(f"{where} exceeds {MAX_PATH_LENGTH} characters ({len(value)})")
    if value.startswith("/") or value.startswith("\\") or re.match(r"^[A-Za-z]:", value):
        errors.append(f"{where} must be relative to the repository root: {value!r}")
    parts = value.replace("\\", "/").split("/")
    if ".." in parts:
        errors.append(f"{where} must not contain a '..' segment: {value!r}")
    if any(part == "" for part in parts[:-1]) or value.startswith("./"):
        errors.append(f"{where} must be a normalized path: {value!r}")
    for protected in PROTECTED_PATHS:
        if protected.endswith("/"):
            if value == protected.rstrip("/") or value.startswith(protected):
                errors.append(f"{where} is inside the protected path {protected}: {value!r}")
        elif value == protected:
            errors.append(f"{where} is a protected path: {value!r}")
    return errors


def validate_brief(brief: Any) -> list[str]:
    """Return a list of schema errors; empty means valid."""
    if not isinstance(brief, dict):
        return ["brief must be an object"]
    errors: list[str] = [f"brief missing field: {key}" for key in REQUIRED if key not in brief]
    if errors:
        return errors
    extra = sorted(set(brief) - set(REQUIRED) - set(OPTIONAL))
    if extra:
        errors.append(f"brief: unknown field(s) {extra}")
    if brief["schema_version"] != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version: {brief['schema_version']!r}")
    errors.extend(_id_errors(brief["task_id"], "task_id"))
    errors.extend(_text_errors(brief["goal"], "goal", MAX_GOAL_LENGTH))

    errors.extend(_list_errors(brief["owned_paths"], "owned_paths", 1, MAX_OWNED_PATHS))
    if isinstance(brief["owned_paths"], list):
        seen: set[str] = set()
        for index, path in enumerate(brief["owned_paths"]):
            where = f"owned_paths[{index}]"
            errors.extend(_path_errors(path, where))
            if isinstance(path, str):
                if path in seen:
                    errors.append(f"{where} duplicates an earlier entry: {path!r}")
                seen.add(path)

    errors.extend(_list_errors(brief["out_of_scope"], "out_of_scope", 0, MAX_OUT_OF_SCOPE))
    if isinstance(brief["out_of_scope"], list):
        for index, item in enumerate(brief["out_of_scope"]):
            errors.extend(_text_errors(item, f"out_of_scope[{index}]", MAX_OUT_OF_SCOPE_LENGTH))

    errors.extend(_list_errors(brief["done_means"], "done_means", 1, MAX_DONE_MEANS))
    if isinstance(brief["done_means"], list):
        for index, command in enumerate(brief["done_means"]):
            errors.extend(_text_errors(command, f"done_means[{index}]", MAX_COMMAND_LENGTH))

    errors.extend(_text_errors(brief["hand_back"], "hand_back", MAX_HAND_BACK_LENGTH))
    for key in ("plan_id", "node_id"):
        if key in brief:
            errors.extend(_id_errors(brief[key], key))
    if "note" in brief:
        errors.extend(_text_errors(brief["note"], "note", MAX_NOTE_LENGTH))
    return errors


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key in brief: {key!r}")
        result[key] = value
    return result


def load_brief(path: Path) -> dict[str, Any]:
    """Load and validate a brief; raise ValueError with every error joined by newlines."""
    try:
        brief = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as error:
        raise ValueError(f"brief is not valid JSON: {error}") from error
    errors = validate_brief(brief)
    if errors:
        raise ValueError("\n".join(errors))
    return brief


ROOT = Path(__file__).resolve().parent.parent
TICKET_PATTERN = re.compile(r"\bPAES-(\d{3,})\b", re.IGNORECASE)
BRANCH_PATTERN = re.compile(r"^refs/(?:heads|remotes/origin)/[a-z]+/paes-(\d{3,})-([a-z0-9-]+)$")
CLOSED_STATE = re.compile(r"\b(?:merged|archived)\b", re.IGNORECASE)
EMPTY_SESSIONS = re.compile(r"^none(?:\.(?:\s|$)|$)", re.IGNORECASE)


def _normalise(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/")).rstrip("/")


def _overlaps(first: str, second: str) -> bool:
    return first == second or first.startswith(second + "/") or second.startswith(first + "/")


def _own_file(brief: dict[str, Any]) -> str:
    return f"tasks/{brief['task_id']}.json"


def overlap_errors(brief: dict[str, Any], active: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Return one error per owned path that is shared with, or nested in, a path of an active brief."""
    errors: list[str] = []
    for label, other in active:
        if other["task_id"] == brief["task_id"]:
            continue
        theirs = [(path, _normalise(path)) for path in other["owned_paths"] if _normalise(path) != _own_file(other)]
        for index, path in enumerate(brief["owned_paths"]):
            mine = _normalise(path)
            if mine == _own_file(brief):
                continue
            for raw, normalised in theirs:
                if _overlaps(mine, normalised):
                    errors.append(f"owned_paths[{index}] overlaps active brief {label} ({other['task_id']} owns {raw!r}): {path!r}")
    return errors


def _brief_for_ticket(root: Path, number: str) -> list[Path]:
    return sorted((root / "tasks").glob(f"paes-{number}-*.json"))


def _briefs_for_branch(root: Path, number: str, slug: str) -> list[Path]:
    """Return the brief named by the branch slug; when none matches exactly, every brief of the ticket number."""
    exact = root / "tasks" / f"paes-{number}-{slug}.json"
    return [exact] if exact.is_file() else _brief_for_ticket(root, number)


def _open_sessions_rows(handoff: str) -> list[list[str]] | None:
    """Return the data rows of the Open sessions table, or None when the table is absent.

    A section whose first non-blank line is "None." (or "None") and that holds no
    table states that no session is open: it returns an empty list, not None.
    """
    section = re.search(r"^## Open sessions\s*$(.*?)(?=^## |\Z)", handoff, re.MULTILINE | re.DOTALL)
    if not section:
        return None
    body = [line.strip() for line in section.group(1).splitlines() if line.strip()]
    lines = [line for line in body if line.startswith("|")]
    if not lines and body and EMPTY_SESSIONS.match(body[0]):
        return []
    if len(lines) < 2:
        return None
    header = [cell.strip().lower() for cell in lines[0].strip("|").split("|")]
    if "ticket" not in header or "state" not in header:
        return None
    ticket, state = header.index("ticket"), header.index("state")
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) > max(ticket, state):
            rows.append([cells[ticket], cells[state]])
    return rows


def _git(root: Path, *args: str) -> str | None:
    """Return the stdout of a git call, or None when git is missing, times out or exits non-zero."""
    try:
        result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def find_active_briefs(root: Path = ROOT) -> tuple[list[Path], str]:
    """Return the active brief files and a short phrase naming how they were found."""
    # PAES-098 (Decision 0049 point 2): the working note HANDOFF.md is the current hand-off; without it the AGENTS.md
    # pointer of a kit 50 layout still names one.
    handoff: Path | None = root / "HANDOFF.md"
    if not handoff.is_file():
        agents = root / "AGENTS.md"
        text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
        pointer = re.search(r"^\|\s*Latest session hand-off[^|]*\|\s*\[[^\]]*\]\(([^)]+)\)", text, re.MULTILINE)
        handoff = root / pointer.group(1) if pointer else None
    rows = _open_sessions_rows(handoff.read_text(encoding="utf-8")) if handoff and handoff.is_file() else None
    if rows is not None:
        found: list[Path] = []
        for ticket, state in rows:
            match = TICKET_PATTERN.search(ticket)
            if match and not CLOSED_STATE.search(state):
                found.extend(_brief_for_ticket(root, match.group(1)))
        return sorted(set(found)), f"Open sessions table of {handoff.relative_to(root).as_posix()}"
    # A squash merge leaves the branch commits unmatched by git cherry, so a branch
    # whose tip tree equals the tree of a main commit the branch does not contain
    # (git log ref..main) also counts as merged. Only those commits are compared, so
    # a branch that restores an older main tree, such as a revert of main's latest
    # commit, stays active. A later commit on a merged branch changes its tip tree
    # and makes it active again.
    # A failed git call fails closed: the branch counts as active and the source names the failure.
    failed: list[str] = []
    found: set[Path] = set()
    refs = _git(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes/origin")
    if refs is None:
        raise RuntimeError("git for-each-ref failed: branches not listed, active briefs unknown")
    for line in refs.splitlines():
        ref = line.strip()
        match = BRANCH_PATTERN.match(ref)
        if not match:
            continue
        cherry = _git(root, "cherry", "main", ref)
        if cherry is None:
            failed.append(f"cherry {ref}")
        elif not any(row.startswith("+") for row in cherry.splitlines()):
            continue
        else:
            tree = _git(root, "rev-parse", f"{ref}^{{tree}}")
            log = _git(root, "log", "--format=%T", f"{ref}..main")
            if tree is None:
                failed.append(f"rev-parse {ref}")
            elif log is None:
                failed.append(f"log {ref}..main")
            elif tree.strip() in log.split():
                continue
        found.update(_briefs_for_branch(root, match.group(1), match.group(2)))
    source = "branches with commits not on main (git cherry, squash-merged trees excluded)"
    if failed:
        source += f"; git failed, counted active: {', '.join(failed)}"
    return sorted(found), source


def main(argv: list[str]) -> int:
    args = argv[1:]
    active_paths: list[Path] | None = None
    if "--active" in args:
        position = args.index("--active")
        active_paths = [Path(item) for item in args[position + 1:]]
        args = args[:position]
    if len(args) != 1:
        print("usage: task_contract.py BRIEF.json [--active [BRIEF.json ...]]", file=sys.stderr)
        return 2
    path = Path(args[0])
    for candidate in [path, *(active_paths or [])]:
        if not candidate.is_file():
            print(f"usage: brief not found: {candidate}", file=sys.stderr)
            return 2
    try:
        brief = load_brief(path)
    except ValueError as error:
        print(f"INVALID {path}\n{error}")
        return 1
    if active_paths is None:
        try:
            active_paths, source = find_active_briefs(ROOT)
        except RuntimeError as error:
            print(f"INVALID {path}\n{error}")
            return 1
    else:
        source = "--active"
    active: list[tuple[str, dict[str, Any]]] = []
    errors: list[str] = []
    for other in active_paths:
        label = other.resolve().relative_to(ROOT).as_posix() if other.resolve().is_relative_to(ROOT) else other.as_posix()
        try:
            loaded = load_brief(other)
        except ValueError as error:
            errors.append(f"active brief {label} is invalid: {str(error).splitlines()[0]}")
            continue
        if loaded["task_id"] != brief["task_id"]:
            active.append((label, loaded))
    errors.extend(overlap_errors(brief, active))
    print(f"checked against {len(active)} active brief(s) from {source}", file=sys.stderr)
    if errors:
        print(f"INVALID {path}\n" + "\n".join(errors))
        return 1
    print(f"VALID {path}: task {brief['task_id']}, {len(brief['owned_paths'])} owned path(s), {len(brief['done_means'])} done-means command(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
