#!/usr/bin/env python3
"""SessionStart hook: a read-only banner. Wiring only; fails open.

Prints the checkout's HEAD, branch and cleanliness, the hand-off pointer from
AGENTS.md when that row exists, and the first fenced command under the
"## Verification" heading of AGENTS.md when it exists. It names no rule of its
own: AGENTS.md is the rule. It stores nothing and derives no status:
verification is run, not remembered. On any error it prints one line to stderr
and exits 0. Standard library only; part of the portable kit (Decision 0012).
Kit v43 (Decision 0038 point 1): with a project specification it prints
`isolation: <mode>`, read by the resolver of the kit's scripts/kit.py, and in the
acknowledged-unguarded mode one line saying the intent guard is the only guard;
without a specification, or without that module, it prints nothing about it.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

HANDOFF = "HANDOFF.md"
POINTER = re.compile(r"\| Latest session hand-off and open items \| \[([^\]]+)\]")
VERIFICATION = re.compile(r"^## Verification\n.*?```[a-z]*\n([^\n]+)\n", re.MULTILINE | re.DOTALL)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True, timeout=10).stdout.strip()


def isolation_lines(root: Path) -> tuple[str, ...]:
    """Kit v43: the specification's isolation mode through the kit's one resolver, imported from the scripts/ beside
    this hook; nothing when the target has no specification or the module cannot be loaded (fail open)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import kit  # the kit copy in scripts/
        path = root / kit.SPEC
        if not path.is_file():
            return ()
        spec = kit.parse_spec(path.read_text(encoding="utf-8"))
    except Exception:
        return ()
    try:
        mode = kit.isolation_mode(spec)
    except ValueError as error:
        return (f"isolation: refused, {error}",)
    except Exception:  # fail open on an older kit copy
        return ()
    if mode == kit.UNGUARDED_MODE:
        return (f"isolation: {mode}", f"unguarded mode: {kit.UNGUARDED_LINE}")
    return (f"isolation: {mode}",)


def banner(root: Path) -> str:
    head = git(root, "rev-parse", "--short", "HEAD")
    branch = git(root, "branch", "--show-current") or "(detached)"
    dirty = bool(git(root, "status", "--porcelain"))
    agents = (root / "AGENTS.md").read_text(encoding="utf-8") if (root / "AGENTS.md").is_file() else ""
    # Kit v51 (Decision 0049 point 2): the current hand-off is the gitignored working note HANDOFF.md; a kit 50 target
    # without it keeps its AGENTS.md pointer, so an upgrade needs no manual step.
    match = POINTER.search(agents)
    if (root / HANDOFF).is_file():
        handoff = HANDOFF
    else:
        handoff = match.group(1) if match else f"(no {HANDOFF} and no hand-off pointer in AGENTS.md)"
    command = VERIFICATION.search(agents)
    verification = command.group(1).strip() if command else "(no fenced command under ## Verification in AGENTS.md)"
    return "\n".join((
        "PAES session banner (read-only)",
        f"checkout: {root.name} at {head} on {branch}, working tree {'has uncommitted changes' if dirty else 'clean'}",
        f"hand-off: {handoff}",
        f"verification: not run at session start; run {verification} and quote the result before reporting completion",
        *isolation_lines(root),
        "rules: AGENTS.md",
    ))


def main() -> int:
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
    try:
        print(banner(root))
    except Exception as error:  # fail open: one line, exit 0
        print(f"session banner unavailable: {type(error).__name__}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
