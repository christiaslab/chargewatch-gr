"""Mutation tests for the task-contract loader, run against in-memory briefs and temporary files.

Each test changes one fact of a valid brief and expects validation to fail with
the field named; the clean brief passes and round-trips through ``load_brief``.
The cross-brief tests build briefs, hand-offs and a small git repository in
temporary directories. Standard library only.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from scripts import task_contract

VALID_BRIEF = {
    "schema_version": 1,
    "task_id": "increment-2-task-contract",
    "goal": "Add the task-contract loader and its tests so the workflow input has a contract file.",
    "owned_paths": [
        "contracts/task-contract.yaml",
        "scripts/task_contract.py",
        "scripts/test_task_contract.py",
    ],
    "out_of_scope": ["any file under .claude/ or adapters/", "any change to pilot-manifest.yaml"],
    "done_means": [
        "python3 -m unittest scripts/test_task_contract.py",
        "python3 scripts/verify_repository.py",
    ],
    "hand_back": "A session hand-off under docs/ that quotes the verification result and lists every file written.",
    "plan_id": "synthetic-dashboard",
    "node_id": "build",
    "note": "Example brief used by the tests.",
}


class TaskContractMutationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.brief = copy.deepcopy(VALID_BRIEF)

    def assert_fails(self, fragment: str) -> None:
        errors = task_contract.validate_brief(self.brief)
        self.assertTrue(errors, "expected a validation error")
        self.assertTrue(any(fragment in error for error in errors), f"{fragment!r} not in {errors}")

    def test_clean_brief_passes(self) -> None:
        self.assertEqual(task_contract.validate_brief(self.brief), [])

    def test_optional_fields_may_be_absent(self) -> None:
        for key in task_contract.OPTIONAL:
            del self.brief[key]
        self.assertEqual(task_contract.validate_brief(self.brief), [])

    def test_missing_required_field_fails(self) -> None:
        del self.brief["done_means"]
        self.assert_fails("missing field: done_means")

    def test_unknown_field_fails(self) -> None:
        self.brief["model"] = "anything"
        self.assert_fails("unknown field(s) ['model']")

    def test_wrong_schema_version_fails(self) -> None:
        self.brief["schema_version"] = 2
        self.assert_fails("unsupported schema_version")

    def test_task_id_must_be_a_slug(self) -> None:
        self.brief["task_id"] = "Increment 2"
        self.assert_fails("task_id must match")

    def test_task_id_at_bound_passes_and_one_over_fails(self) -> None:
        self.brief["task_id"] = "a" * task_contract.MAX_ID_LENGTH
        self.assertEqual(task_contract.validate_brief(self.brief), [])
        self.brief["task_id"] = "a" * (task_contract.MAX_ID_LENGTH + 1)
        self.assert_fails("task_id exceeds")

    def test_goal_length_bound(self) -> None:
        self.brief["goal"] = "g" * (task_contract.MAX_GOAL_LENGTH + 1)
        self.assert_fails("goal exceeds")

    def test_owned_paths_must_not_be_empty(self) -> None:
        self.brief["owned_paths"] = []
        self.assert_fails("owned_paths must have at least 1 entry")

    def test_absolute_owned_path_fails(self) -> None:
        self.brief["owned_paths"] = ["/etc/passwd"]
        self.assert_fails("must be relative")

    def test_parent_segment_in_owned_path_fails(self) -> None:
        self.brief["owned_paths"] = ["scripts/../reference/x.md"]
        self.assert_fails("must not contain a '..' segment")

    def test_protected_owned_path_fails(self) -> None:
        self.brief["owned_paths"] = ["reference/handoff-v1/README.md"]
        self.assert_fails("inside the protected path reference/")
        self.brief["owned_paths"] = ["runs/baseline-2026-08-15-001.yaml"]
        self.assert_fails("is a protected path")

    def test_duplicate_owned_path_fails(self) -> None:
        self.brief["owned_paths"] = ["scripts/a.py", "scripts/a.py"]
        self.assert_fails("duplicates an earlier entry")

    def test_too_many_owned_paths_fails(self) -> None:
        self.brief["owned_paths"] = [f"scripts/f{index}.py" for index in range(task_contract.MAX_OWNED_PATHS + 1)]
        self.assert_fails("owned_paths exceeds")

    def test_done_means_must_not_be_empty(self) -> None:
        self.brief["done_means"] = []
        self.assert_fails("done_means must have at least 1 entry")

    def test_blank_command_fails(self) -> None:
        self.brief["done_means"] = ["   "]
        self.assert_fails("done_means[0] must be a non-empty string")

    def test_out_of_scope_may_be_empty_but_entries_are_bounded(self) -> None:
        self.brief["out_of_scope"] = []
        self.assertEqual(task_contract.validate_brief(self.brief), [])
        self.brief["out_of_scope"] = ["x" * (task_contract.MAX_OUT_OF_SCOPE_LENGTH + 1)]
        self.assert_fails("out_of_scope[0] exceeds")

    def test_note_length_bound(self) -> None:
        self.brief["note"] = "n" * (task_contract.MAX_NOTE_LENGTH + 1)
        self.assert_fails("note exceeds")

    def test_non_object_brief_fails(self) -> None:
        self.assertEqual(task_contract.validate_brief(["not", "an", "object"]), ["brief must be an object"])

    def test_load_brief_round_trip_and_duplicate_key_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief.json"
            path.write_text(json.dumps(self.brief), encoding="utf-8")
            self.assertEqual(task_contract.load_brief(path), self.brief)
            text = json.dumps(self.brief)
            duplicated = text[:-1] + ', "goal": "second goal"}'
            path.write_text(duplicated, encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                task_contract.load_brief(path)
            self.assertIn("duplicate key", str(raised.exception))

    def test_load_brief_reports_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "brief.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as raised:
                task_contract.load_brief(path)
            self.assertIn("not valid JSON", str(raised.exception))

    def test_cli_exit_codes(self) -> None:
        def run(argv: list[str]) -> tuple[int, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = task_contract.main(argv)
            return code, out.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps(self.brief), encoding="utf-8")
            code, text = run(["task_contract.py", str(good), "--active"])
            self.assertEqual(code, 0)
            self.assertTrue(text.startswith("VALID"))
            bad = Path(tmp) / "bad.json"
            self.brief["owned_paths"] = []
            bad.write_text(json.dumps(self.brief), encoding="utf-8")
            code, text = run(["task_contract.py", str(bad), "--active"])
            self.assertEqual(code, 1)
            self.assertTrue(text.startswith("INVALID"))
            self.assertEqual(run(["task_contract.py"])[0], 2)
            self.assertEqual(run(["task_contract.py", str(Path(tmp) / "missing.json")])[0], 2)


def _brief(task_id: str, *paths: str) -> dict:
    brief = copy.deepcopy(VALID_BRIEF)
    brief["task_id"] = task_id
    brief["owned_paths"] = [*paths, f"tasks/{task_id}.json"]
    return brief


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class CrossBriefTest(unittest.TestCase):
    def overlaps(self, mine: list[str], theirs: list[str]) -> list[str]:
        return task_contract.overlap_errors(_brief("paes-901-a", *mine), [("tasks/paes-902-b.json", _brief("paes-902-b", *theirs))])

    def test_disjoint_paths_pass(self) -> None:
        self.assertEqual(self.overlaps(["scripts/a.py"], ["scripts/b.py", "docs/b.md"]), [])

    def test_shared_path_fails(self) -> None:
        errors = self.overlaps(["scripts/a.py", "docs/x.md"], ["scripts/a.py"])
        self.assertEqual(len(errors), 1)
        self.assertIn("owned_paths[0] overlaps active brief tasks/paes-902-b.json", errors[0])

    def test_nested_path_fails_in_both_directions(self) -> None:
        self.assertTrue(self.overlaps(["scripts/hooks/guard.py"], ["scripts/"]))
        self.assertTrue(self.overlaps(["scripts"], ["scripts/hooks/guard.py"]))

    def test_name_prefix_without_separator_passes(self) -> None:
        self.assertEqual(self.overlaps(["scripts/ab"], ["scripts/a"]), [])

    def test_paths_are_normalised(self) -> None:
        self.assertTrue(self.overlaps(["docs/x.md"], ["docs\\x.md"]))
        self.assertTrue(self.overlaps(["docs/"], ["docs"]))

    def test_own_tasks_file_is_excluded(self) -> None:
        mine = _brief("paes-901-a", "scripts/a.py")
        theirs = _brief("paes-902-b", "tasks/paes-901-a.json")
        theirs["owned_paths"] = ["tasks/paes-901-a.json", "tasks/paes-902-b.json"]
        self.assertEqual(task_contract.overlap_errors(mine, [("b", theirs)]), [])
        self.assertTrue(task_contract.overlap_errors(_brief("paes-903-c", "tasks/"), [("b", theirs)]))

    def test_same_task_id_is_skipped(self) -> None:
        brief = _brief("paes-901-a", "scripts/a.py")
        self.assertEqual(task_contract.overlap_errors(brief, [("self", copy.deepcopy(brief))]), [])

    def test_open_sessions_table_selects_rows_not_merged_or_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "AGENTS.md", "| Need | Record |\n| --- | --- |\n| Latest session hand-off and open items | [h](docs/handoffs/H.md) |\n")
            _write(root / "docs/handoffs/H.md", "# H\n\n## Open sessions\n\n| Session | Ticket | Branch | Pull request | State |\n| --- | --- | --- | --- | --- |\n"
                   "| a | PAES-901 | feat/paes-901-a | #1 | pushed, idle |\n| b | PAES-902 | feat/paes-902-b | #2 | merged; archived at close |\n"
                   "| c | PAES-903 | feat/paes-903-c | none | running |\n\n## Next\n\n| x | PAES-904 | y | z | running |\n")
            for task_id in ("paes-901-a", "paes-902-b", "paes-903-c", "paes-904-d"):
                _write(root / f"tasks/{task_id}.json", "{}")
            found, source = task_contract.find_active_briefs(root)
            self.assertEqual([path.name for path in found], ["paes-901-a.json", "paes-903-c.json"])
            self.assertIn("Open sessions table of docs/handoffs/H.md", source)

    def test_handoff_md_wins_over_the_pointer_and_a_missing_one_falls_back(self) -> None:
        # PAES-098 (Decision 0049 point 2): HANDOFF.md at the root is read first; without it the AGENTS.md pointer is.
        table = "## Open sessions\n\n| Session | Ticket | Branch | Pull request | State |\n| --- | --- | --- | --- | --- |\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "AGENTS.md", "| Latest session hand-off and open items | [h](docs/handoffs/H.md) |\n")
            _write(root / "docs/handoffs/H.md", "# H\n\n" + table + "| a | PAES-901 | feat/paes-901-a | none | running |\n")
            for task_id in ("paes-901-a", "paes-902-b"):
                _write(root / f"tasks/{task_id}.json", "{}")
            found, source = task_contract.find_active_briefs(root)
            self.assertEqual([path.name for path in found], ["paes-901-a.json"])
            self.assertIn("Open sessions table of docs/handoffs/H.md", source)
            _write(root / "HANDOFF.md", "# Hand-off\n\n" + table + "| b | PAES-902 | feat/paes-902-b | none | running |\n")
            found, source = task_contract.find_active_briefs(root)
            self.assertEqual([path.name for path in found], ["paes-902-b.json"])
            self.assertIn("Open sessions table of HANDOFF.md", source)

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_without_table_branches_ahead_of_main_are_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def git(*args: str) -> None:
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                               cwd=root, check=True, capture_output=True)

            git("init", "-q", "-b", "main")
            _write(root / "AGENTS.md", "| Latest session hand-off | [h](docs/handoffs/H.md) |\n")
            _write(root / "docs/handoffs/H.md", "# H\n\n## Next\n\nNone.\n")
            for task_id in ("paes-901-a", "paes-902-b"):
                _write(root / f"tasks/{task_id}.json", "{}")
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            git("branch", "docs/paes-902-b")
            git("checkout", "-q", "-b", "feat/paes-901-a")
            _write(root / "scripts/a.py", "")
            git("add", "-A")
            git("commit", "-q", "-m", "work")
            found, source = task_contract.find_active_briefs(root)
            self.assertEqual([path.name for path in found], ["paes-901-a.json"])
            self.assertIn("git cherry", source)

    def test_cli_refuses_an_overlap_with_an_active_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mine = _write(Path(tmp) / "mine.json", json.dumps(_brief("paes-901-a", "scripts/a.py")))
            theirs = _write(Path(tmp) / "theirs.json", json.dumps(_brief("paes-902-b", "scripts/")))
            other = _write(Path(tmp) / "other.json", json.dumps(_brief("paes-903-c", "docs/c.md")))
            broken = _write(Path(tmp) / "broken.json", "{}")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(task_contract.main(["task_contract.py", str(mine), "--active", str(other)]), 0)
                self.assertEqual(task_contract.main(["task_contract.py", str(mine), "--active", str(other), str(theirs)]), 1)
                self.assertEqual(task_contract.main(["task_contract.py", str(mine), "--active", str(broken)]), 1)
                self.assertEqual(task_contract.main(["task_contract.py", str(mine), "--active", str(Path(tmp) / "missing.json")]), 2)
            text = out.getvalue()
            self.assertIn("overlaps active brief", text)
            self.assertIn("paes-902-b owns 'scripts/'", text)
            self.assertIn("is invalid", text)


HANDOFF_WITHOUT_TABLE = "# H\n\n## Next\n\nNothing.\n"


@unittest.skipUnless(shutil.which("git"), "git not available")
class SquashAwareFallbackTest(unittest.TestCase):
    """The fallback rule over branches, in a temporary repository that squash-merges."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.git("init", "-q", "-b", "main")
        _write(self.root / "AGENTS.md", "| Latest session hand-off | [h](docs/handoffs/H.md) |\n")
        _write(self.root / "docs/handoffs/H.md", HANDOFF_WITHOUT_TABLE)
        _write(self.root / "README.md", "base\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        result = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                                cwd=self.root, check=True, capture_output=True, text=True)
        return result.stdout

    def commit_file(self, name: str, content: str, message: str) -> None:
        _write(self.root / name, content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def briefs(self, *task_ids: str, **owned: list[str]) -> None:
        for task_id in task_ids:
            _write(self.root / f"tasks/{task_id}.json", json.dumps(_brief(task_id, *owned.get(task_id.replace("-", "_"), ["docs/" + task_id + ".md"]))))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "briefs")

    def active(self) -> list[str]:
        found, _ = task_contract.find_active_briefs(self.root)
        return [path.name for path in found]

    def squash_merge(self, branch: str) -> None:
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--squash", branch)
        self.git("commit", "-q", "-m", f"squash {branch}")

    def test_squash_merged_branch_is_not_active_until_it_gains_a_commit(self) -> None:
        self.briefs("paes-901-a")
        self.git("checkout", "-q", "-b", "feat/paes-901-a")
        self.commit_file("scripts/a.py", "one\n", "first")
        self.commit_file("scripts/a.py", "two\n", "second")
        self.squash_merge("feat/paes-901-a")
        self.assertIn("+", self.git("cherry", "main", "feat/paes-901-a"), "cherry must still report the squashed commits")
        self.assertEqual(self.active(), [])
        self.git("checkout", "-q", "feat/paes-901-a")
        self.commit_file("scripts/a.py", "three\n", "after merge")
        self.assertEqual(self.active(), ["paes-901-a.json"])

    def test_branch_that_reverts_main_head_stays_active_and_blocks_an_overlap(self) -> None:
        self.briefs("paes-901-a", "paes-902-b", paes_901_a=["scripts/shared.py"], paes_902_b=["scripts/"])
        self.commit_file("scripts/shared.py", "main\n", "main work")
        self.git("checkout", "-q", "-b", "fix/paes-901-a")
        self.git("revert", "--no-edit", "HEAD")
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"), self.git("rev-parse", "main~1^{tree}"), "the branch tip has the tree of main~1")
        self.assertEqual(self.active(), ["paes-901-a.json"])
        self.git("checkout", "-q", "main")
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(task_contract, "ROOT", self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_contract.main(["task_contract.py", str(self.root / "tasks/paes-902-b.json")])
        self.assertEqual(code, 1)
        self.assertTrue(out.getvalue().startswith("INVALID"))
        self.assertIn("overlaps active brief tasks/paes-901-a.json", out.getvalue())

    def test_exact_slug_activates_one_brief_and_not_its_siblings(self) -> None:
        self.briefs("paes-901-a", "paes-901-b", "paes-901-c")
        self.git("checkout", "-q", "-b", "feat/paes-901-b")
        self.commit_file("scripts/b.py", "b\n", "work")
        self.assertEqual(self.active(), ["paes-901-b.json"])

    def test_without_an_exact_slug_every_brief_of_the_number_is_active(self) -> None:
        self.briefs("paes-901-a", "paes-901-b", "paes-902-c")
        self.git("checkout", "-q", "-b", "docs/paes-901-other-name")
        self.commit_file("docs/x.md", "x\n", "work")
        self.assertEqual(self.active(), ["paes-901-a.json", "paes-901-b.json"])

    def test_explicit_empty_open_sessions_means_no_active_brief(self) -> None:
        self.briefs("paes-901-a")
        self.git("checkout", "-q", "-b", "feat/paes-901-a")
        self.commit_file("scripts/a.py", "a\n", "work")
        _write(self.root / "docs/handoffs/H.md", "# H\n\n## Open sessions\n\nNone. One brief shaped, not started.\n\n## Next\n\nx\n")
        found, source = task_contract.find_active_briefs(self.root)
        self.assertEqual(found, [])
        self.assertIn("Open sessions table of docs/handoffs/H.md", source)

    def test_missing_open_sessions_heading_falls_back_to_branches(self) -> None:
        self.briefs("paes-901-a")
        self.git("checkout", "-q", "-b", "feat/paes-901-a")
        self.commit_file("scripts/a.py", "a\n", "work")
        found, source = task_contract.find_active_briefs(self.root)
        self.assertEqual([path.name for path in found], ["paes-901-a.json"])
        self.assertIn("git cherry", source)

    def test_a_failed_git_cherry_counts_the_branch_active_and_says_so(self) -> None:
        self.briefs("paes-901-a", "paes-902-b")
        self.git("branch", "feat/paes-902-b")
        self.git("checkout", "-q", "-b", "feat/paes-901-a")
        self.commit_file("scripts/a.py", "a\n", "work")
        found, source = task_contract.find_active_briefs(self.root)
        self.assertEqual([path.name for path in found], ["paes-901-a.json"], "an empty successful cherry is not active")
        self.assertNotIn("git failed", source)
        real_git = task_contract._git

        def failing_cherry(root: Path, *args: str) -> str | None:
            return None if args[0] == "cherry" else real_git(root, *args)

        with unittest.mock.patch.object(task_contract, "_git", failing_cherry):
            found, source = task_contract.find_active_briefs(self.root)
        self.assertEqual([path.name for path in found], ["paes-901-a.json", "paes-902-b.json"])
        self.assertIn("git failed, counted active: cherry refs/heads/feat/paes-901-a, cherry refs/heads/feat/paes-902-b", source)

    def test_a_failed_branch_listing_is_never_valid(self) -> None:
        self.briefs("paes-901-a")
        real_git = task_contract._git

        def failing_listing(root: Path, *args: str) -> str | None:
            return None if args[0] == "for-each-ref" else real_git(root, *args)

        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(task_contract, "ROOT", self.root), unittest.mock.patch.object(task_contract, "_git", failing_listing), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_contract.main(["task_contract.py", str(self.root / "tasks/paes-901-a.json")])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue().splitlines()[1], "git for-each-ref failed: branches not listed, active briefs unknown")
        with unittest.mock.patch.object(task_contract, "ROOT", self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_contract.main(["task_contract.py", str(self.root / "tasks/paes-901-a.json")])
        self.assertEqual(code, 0, "a successful listing with no branch ref stays VALID")

    def test_unmerged_branch_with_an_overlapping_path_stays_invalid_and_names_its_source(self) -> None:
        self.briefs("paes-901-a", "paes-902-b", paes_901_a=["scripts/shared.py"], paes_902_b=["scripts/"])
        self.git("checkout", "-q", "-b", "feat/paes-901-a")
        self.commit_file("scripts/shared.py", "a\n", "work")
        self.git("checkout", "-q", "main")
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(task_contract, "ROOT", self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = task_contract.main(["task_contract.py", str(self.root / "tasks/paes-902-b.json")])
        self.assertEqual(code, 1)
        self.assertTrue(out.getvalue().startswith("INVALID"))
        self.assertIn("overlaps active brief tasks/paes-901-a.json", out.getvalue())
        self.assertIn("checked against 1 active brief(s) from branches with commits not on main", err.getvalue())


if __name__ == "__main__":
    unittest.main()
