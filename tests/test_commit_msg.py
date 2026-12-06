"""Commit message rules from tools/commit_msg.py, and the whole history against them."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("commit_msg", ROOT / "tools" / "commit_msg.py")
commit_msg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(commit_msg)


@pytest.mark.parametrize(
    "message",
    [
        "feat(dashboard): add the operator data-quality scorecard",
        "docs: shape PR bodies\n\nWhy one.\nWhy two.\nWhy three.\n",
        "fix!: drop the alias\n",
        'Revert "feat: something"\n\nThis reverts commit abc.',
        "chore: tidy\n# a git comment line\n",
    ],
)
def test_good_messages_pass(message):
    assert commit_msg.problems(message) == []


@pytest.mark.parametrize(
    ("message", "fragment"),
    [
        ("Add the scorecard", "is not '<type>"),
        ("feature: add the scorecard", "is not '<type>"),
        ("feat: " + "x" * 67, "73 characters"),
        ("docs: x\nbody without blank line", "blank line"),
        ("docs: x\n\none\ntwo\nthree\nfour", "4 lines"),
        ("", "empty subject"),
    ],
)
def test_bad_messages_name_the_rule(message, fragment):
    assert any(fragment in problem for problem in commit_msg.problems(message))


def test_bot_authors_come_from_the_specification():
    assert "49699333+dependabot[bot]@users.noreply.github.com" in commit_msg.bot_authors()


def test_history_meets_the_rules():
    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"], capture_output=True, text=True, cwd=ROOT
    ).stdout.strip()
    if shallow != "false":
        pytest.skip("shallow clone; CI checks the pull request range instead")
    assert commit_msg.check_range("HEAD") == []
