#!/usr/bin/env python3
"""Check a session hand-off against the Close card (policies/stage-cards.md, card 6).

A hand-off passes when it has the four headings `## Outcome`, `## Verification`,
`## Open items` and `## Next`, each once and in that order; holds 60 lines or
fewer; and quotes a verification result in a code span or a fenced code block
inside the `## Verification` section. Other headings may sit between them.
Lines inside a fenced code block are never read as headings.

The checker prints one line per failed check with a closed reason code and
never prints hand-off content. It reads no project specification and no
configuration. Standard library only, read-only, no network.

Reason codes: file-not-found, not-a-regular-file, not-utf8, missing-heading,
duplicate-heading, heading-order, line-limit, no-quoted-result.

Usage: python3 scripts/handoff_check.py PATH
Exit 0 when the hand-off passes, 1 when a check fails, 2 when the file cannot be read.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from pathlib import Path

HEADINGS = ("## Outcome", "## Verification", "## Open items", "## Next")
LINE_LIMIT = 60
REASON_CODES = (
    "file-not-found",
    "not-a-regular-file",
    "not-utf8",
    "missing-heading",
    "duplicate-heading",
    "heading-order",
    "line-limit",
    "no-quoted-result",
)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
SECTION_HEADING = re.compile(r"^#{1,2} ")


def _scan(lines: list[str]) -> tuple[list[tuple[int, str]], list[tuple[int, int]]]:
    """Return the headings outside code blocks and the closed code blocks as (start, end) line indexes."""
    headings: list[tuple[int, str]] = []
    blocks: list[tuple[int, int]] = []
    fence: str | None = None
    start = 0
    for index, line in enumerate(lines):
        match = FENCE.match(line)
        if fence is None:
            if match:
                fence, start = match.group(1), index
            elif SECTION_HEADING.match(line):
                headings.append((index, line.rstrip()))
        elif match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                and not line.strip()[len(match.group(1)):].strip():
            blocks.append((start, index))
            fence = None
    return headings, blocks


def _verification_quoted(lines: list[str], headings: list[tuple[int, str]], blocks: list[tuple[int, int]]) -> bool:
    """True when the Verification section holds a non-empty code span or closed code block."""
    begin = next(index for index, text in headings if text == "## Verification")
    end = next((index for index, _ in headings if index > begin), len(lines))
    for start, stop in blocks:
        if begin < start and stop < end and any(line.strip() for line in lines[start + 1:stop]):
            return True
    in_block = {index for start, stop in blocks for index in range(start, stop + 1)}
    for index in range(begin + 1, end):
        if index in in_block:
            continue
        if any(match.group(2).strip() for match in CODE_SPAN.finditer(lines[index])):
            return True
    return False


def check_text(text: str) -> list[tuple[str, str]]:
    """Return the failed checks of a hand-off text as (reason code, detail) pairs."""
    failures: list[tuple[str, str]] = []
    lines = text.splitlines()
    headings, blocks = _scan(lines)
    found = [text for _, text in headings]
    for heading in HEADINGS:
        count = found.count(heading)
        if count == 0:
            failures.append(("missing-heading", heading))
        elif count > 1:
            failures.append(("duplicate-heading", f"{heading} appears {count} times"))
    present = [heading for heading in found if heading in HEADINGS]
    first_seen = list(dict.fromkeys(present))
    expected = [heading for heading in HEADINGS if heading in first_seen]
    if first_seen != expected:
        failures.append(("heading-order", "expected " + ", ".join(HEADINGS)))
    if len(lines) > LINE_LIMIT:
        failures.append(("line-limit", f"{len(lines)} lines, limit {LINE_LIMIT}"))
    if "## Verification" in found and not _verification_quoted(lines, headings, blocks):
        failures.append(("no-quoted-result", "no code span or code block under ## Verification"))
    return failures


def check_path(path: Path) -> list[tuple[str, str]]:
    """Return the failed checks of the hand-off at path, file errors included."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return [("file-not-found", "no file at the given path")]
    except OSError:
        return [("not-a-regular-file", "the path cannot be inspected")]
    if not stat.S_ISREG(mode):
        return [("not-a-regular-file", "the path is a link, a directory or a special file")]
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return [("not-utf8", "the file is not UTF-8 text")]
    except OSError:
        return [("not-a-regular-file", "the file cannot be read")]
    return check_text(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a session hand-off against the Close card.")
    parser.add_argument("path", help="the hand-off file to check")
    args = parser.parse_args(argv)
    failures = check_path(Path(args.path))
    for code, detail in failures:
        print(f"FAIL {code}: {detail}")
    if not failures:
        print("handoff-check: PASS")
        return 0
    print(f"handoff-check: FAIL ({len(failures)} failed)")
    file_codes = {"file-not-found", "not-a-regular-file", "not-utf8"}
    return 2 if failures[0][0] in file_codes else 1


if __name__ == "__main__":
    sys.exit(main())
