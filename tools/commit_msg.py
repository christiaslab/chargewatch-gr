"""Commit message rules: conventional subject of at most 72 characters, body of at most 3 lines.

Run by `.githooks/commit-msg` on one message file, and by CI over a pull request's commits:

    python3 tools/commit_msg.py <message-file>
    python3 tools/commit_msg.py --range origin/main..HEAD

Authors listed under `bot_authors` in `adapters/project-spec.yaml` are exempt in range mode.
Trailers are checked by `scripts/commit_hygiene.py`, not here.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "adapters" / "project-spec.yaml"
TYPES = "feat|fix|docs|chore|test|refactor|ci|build|perf|style|revert"
SUBJECT = re.compile(rf"^({TYPES})(\([a-z0-9./_-]+\))?!?: \S")
GIT_MADE = re.compile(r'^(Merge |Revert ")')
MAX_SUBJECT = 72
MAX_BODY_LINES = 3


def problems(message: str) -> list[str]:
    """Every rule the message breaks; an empty list means it passes."""
    lines = [line for line in message.splitlines() if not line.startswith("#")]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines or not lines[0].strip():
        return ["empty subject"]
    subject, rest = lines[0], lines[1:]
    found: list[str] = []
    if not GIT_MADE.match(subject) and not SUBJECT.match(subject):
        found.append(f"subject is not '<type>(<scope>): <summary>', type one of {TYPES}")
    if len(subject) > MAX_SUBJECT:
        found.append(f"subject is {len(subject)} characters, at most {MAX_SUBJECT}")
    if rest and rest[0].strip():
        found.append("a blank line must separate subject and body")
    body = [line for line in rest if line.strip()]
    if len(body) > MAX_BODY_LINES:
        found.append(f"body is {len(body)} lines, at most {MAX_BODY_LINES}: only the why")
    return found


def bot_authors() -> set[str]:
    """Emails under `bot_authors:` in the project specification, read without a YAML parser."""
    text = SPEC.read_text(encoding="utf-8")
    block = re.search(r"^bot_authors:\s*\n((?:\s+-\s+.*\n?)+)", text, re.MULTILINE)
    if not block:
        return set()
    return {m.strip().strip("\"'") for m in re.findall(r"-\s+(.+)", block.group(1))}


def check_range(revisions: str) -> list[str]:
    output = subprocess.run(
        ["git", "log", "--no-merges", "--format=%H%x00%ae%x00%B%x1e", revisions],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout
    exempt = bot_authors()
    failures: list[str] = []
    for record in filter(str.strip, output.split("\x1e")):
        sha, email, message = record.strip("\n").split("\x00", 2)
        if email in exempt:
            continue
        failures.extend(f"{sha[:12]}: {problem}" for problem in problems(message))
    return failures


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--range":
        failures = check_range(argv[1])
    elif len(argv) == 1:
        failures = problems(Path(argv[0]).read_text(encoding="utf-8"))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    for failure in failures:
        print(f"commit message: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
