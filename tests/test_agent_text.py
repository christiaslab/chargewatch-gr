"""The always-loaded instructions stay lean and point at real files; owned text has no dashes."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS_MD = ROOT / "AGENTS.md"
CLAUDE_MD = ROOT / "CLAUDE.md"
MAX_AGENTS_MD_BYTES = 5000

# Frozen records keep their text (AGENTS.md); everything else tracked and owned here is checked.
FROZEN = ("docs/decisions.md", "docs/specs/", "docs/audits/", "tasks/", "adapters/")
KIT_COPIES = ("policies/", "contracts/", "docs/KIT_BOOK.md", ".claude/", "scripts/")
DASHES = re.compile(r"[\u2013\u2014]")


def _owned_text_files() -> list[str]:
    names = subprocess.run(
        ["git", "ls-files", "--", "*.md", "*.py", "*.sh", "*.yaml", "*.yml", "*.toml"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.split()
    return [n for n in names if not n.startswith(FROZEN + KIT_COPIES) or n.endswith(".sh")]


def test_agents_md_stays_within_its_budget():
    size = len(AGENTS_MD.read_bytes())
    assert size <= MAX_AGENTS_MD_BYTES, f"AGENTS.md is {size} B; move detail into docs/ or a check"


def test_agents_md_points_only_at_files_that_exist():
    paths = re.findall(r"`([\w./-]+\.(?:md|yaml|yml|py|json|toml))`", AGENTS_MD.read_text("utf-8"))
    missing = [p for p in paths if not (ROOT / p).exists()]
    assert not missing


def test_claude_md_only_imports_agents_md():
    assert CLAUDE_MD.read_text(encoding="utf-8").strip() == "@AGENTS.md"


@pytest.mark.parametrize("name", _owned_text_files())
def test_no_em_or_en_dash(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    lines = [i for i, line in enumerate(text.splitlines(), 1) if DASHES.search(line)]
    assert not lines, f"{name}: em or en dash on lines {lines}; use a colon, comma or full stop"


def test_public_docs_say_reported_uptime():
    glossary = (ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    entry = re.search(r"^- \*\*Reported uptime\*\*:.*$", glossary, re.MULTILINE)
    assert entry is not None
    assert "- **Uptime**:" not in glossary
    assert "coverage" in entry.group(0).lower()
    assert "stale share" in entry.group(0).lower()

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    bare = re.findall(r"(?<!\breported[\s-])\buptime\b", readme, re.IGNORECASE)
    assert not bare, f"README.md uses bare uptime without 'reported': {bare}"
    assert "coverage" in readme.lower() and "stale share" in readme.lower()
