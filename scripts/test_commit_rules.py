"""Mutation tests for the staged-content rules and the vendor-term matcher, in temporary git repositories.

Standard library only. Each repository is created fresh, the file under test is
staged, and the scan must report the rule without echoing the file's text.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import commit_rules

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "author@example.invalid",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "author@example.invalid",
}


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=root, env=GIT_ENV, check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


class VendorTermMatcherTest(unittest.TestCase):
    def test_word_hits_are_reported_lowercase_and_sorted(self) -> None:
        self.assertEqual(commit_rules.vendor_hits("Reviewed with Claude Code and OpenAI tools"), ["claude", "openai"])

    def test_path_and_host_forms_are_not_hits(self) -> None:
        for text in (".claude/settings.json", "CLAUDE.local.md", "https://developers.openai.com/", "codex/README.md"):
            self.assertEqual(commit_rules.vendor_hits(text), [], text)

    def test_partial_words_are_not_hits(self) -> None:
        self.assertEqual(commit_rules.vendor_hits("llamas geminis copilots"), [])

    def test_custom_terms_replace_the_default_list(self) -> None:
        self.assertEqual(commit_rules.vendor_hits("Claude and Acme", ("acme",)), ["acme"])


class WideSecretPatternTest(unittest.TestCase):
    """Kit v33: one positive and one negative case per wider form; the strings are built by concatenation so that this
    file spells no secret shape itself (hand-off 91 Learned PY)."""

    def test_environment_assignment(self) -> None:
        self.assertEqual(commit_rules.wide_secret_rules("export OPENAI_API_" + "KEY" + "=" + "abc123"), ["secret-like-environment-assignment"])
        self.assertEqual(commit_rules.wide_secret_rules("MAX_RETRIES=5\nPUBLIC_KEY_PATH=/etc/x\nexport PATH=/bin"), [])

    def test_bearer_header(self) -> None:
        self.assertEqual(commit_rules.wide_secret_rules("Authorization: Bear" + "er " + "eyJhbGciOiJIUzI1NiJ9.x"), ["bearer-authorization-header"])
        self.assertEqual(commit_rules.wide_secret_rules("a Bearer header is sent; Bearer authorization"), [])

    def test_aws_access_key_id(self) -> None:
        self.assertEqual(commit_rules.wide_secret_rules("aws_id = AK" + "IA" + "ABCDEFGH" + "IJKLMNOP"), ["aws-access-key-id"])
        self.assertEqual(commit_rules.wide_secret_rules("AKIAKI AK" + "IA" + "abcdefghijklmnop AK" + "IA" + "ABCDEFGHIJ"), [])

    def test_provider_prefixed_keys(self) -> None:
        for sample in ("sk" + "-" + "a" * 24, "gh" + "p_" + "A1" * 18, "github_" + "pat_" + "a" * 30,
                       "xo" + "xb-" + "12-" * 5, "AI" + "za" + "x" * 35):
            self.assertEqual(commit_rules.wide_secret_rules("k=" + sample), ["provider-prefixed-key"], sample[:4])
        self.assertEqual(commit_rules.wide_secret_rules("sk-short ghp_x github_pat_ xoxb- AIza task-123"), [])

    def test_environment_assignment_spaced_json_and_yaml_forms(self) -> None:
        # kit v34 (PAES-025): spaces around the equals sign, a quoted name with a colon, and a bare YAML colon
        for sample in ("OPENAI_API_" + "KEY" + " = " + '"abc123"', '{"OPENAI_API_' + 'KEY' + '": "abc123"}',
                       "DB_" + "PASSWORD" + ": hunter2", "'APP_" + "SECRET" + "' = 'x'"):
            self.assertEqual(commit_rules.wide_secret_rules(sample), ["secret-like-environment-assignment"], sample[:6])
        negative = ("MAX_RETRIES = 5\nPUBLIC_KEY_PATH: /etc/x\nif API_" + "KEY" + " == other:\n"
                    'os.environ["X_' + 'TOKEN"]\nX_' + "KEY:\n  nested: 1\n")
        self.assertEqual(commit_rules.wide_secret_rules(negative), [])

    def test_environment_assignment_keeps_the_v33_forms(self) -> None:
        # session 96 (PAES-025): a no-space value that starts with an equals sign, and the plain no-space form
        for sample in ("API_" + "KEY" + "=" + "=" + "abc123", "DB_" + "PASSWORD" + "=" + "hunter2"):
            self.assertEqual(commit_rules.wide_secret_rules(sample), ["secret-like-environment-assignment"], sample[:6])
        self.assertEqual(commit_rules.wide_secret_rules("if API_" + "KEY" + " == other:"), [])

    def test_every_v33_environment_positive_still_matches(self) -> None:
        # the kit v33 expression as a literal baseline: every positive sample of this module it matched, v34 matches
        v33 = re.compile(r"\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD)=\S+")
        current = dict(commit_rules.WIDE_SECRET_PATTERNS)["secret-like-environment-assignment"]
        samples = (
            "export OPENAI_API_" + "KEY" + "=" + "abc123", "OPENAI_API_" + "KEY" + " = " + '"abc123"',
            '{"OPENAI_API_' + 'KEY' + '": "abc123"}', "DB_" + "PASSWORD" + ": hunter2", "'APP_" + "SECRET" + "' = 'x'",
            "API_" + "KEY" + "=" + "=" + "abc123", "DB_" + "PASSWORD" + "=" + "hunter2",
            "A_" + "TOKEN" + "=" + "v1 and AK" + "IA" + "Q" * 16, "export OPENAI_API_" + "KEY" + "=" + "synthetic-value\n",
            "Authorization: Bear" + "er " + "eyJhbGciOiJIUzI1NiJ9.x", "aws_id = AK" + "IA" + "ABCDEFGH" + "IJKLMNOP",
        )
        matched = [sample for sample in samples if v33.search(sample)]
        self.assertEqual(len(matched), 5)
        for sample in matched:
            self.assertTrue(current.search(sample), sample[:6])

    def test_bearer_header_has_no_minimum_length(self) -> None:
        # kit v34 (PAES-025): a short token after an Authorization header, or a short bare token with a digit or symbol
        for sample in ("Authorization: Bear" + "er " + "abc", '"Authorization": "Bear' + 'er ' + 'q"', "Bear" + "er " + "a.b"):
            self.assertEqual(commit_rules.wide_secret_rules(sample), ["bearer-authorization-header"], sample[:6])
        # the two forms kit v33 flagged: sixteen or more letters after a bare Bearer, and a token on the next line
        for sample in ("Bear" + "er " + "abcdefgh" + "ijklmnop", "Bear" + "er\n" + "tok" + "3n"):
            self.assertEqual(commit_rules.wide_secret_rules(sample), ["bearer-authorization-header"], sample[:6])
        self.assertEqual(commit_rules.wide_secret_rules("Bearer token auth; send Bearer $TOKEN; Bearer\nnext"), [])

    def test_aws_temporary_access_key_id(self) -> None:
        # kit v34 (PAES-025): the temporary STS prefix ASIA beside the long-term AKIA
        self.assertEqual(commit_rules.wide_secret_rules("aws_id = AS" + "IA" + "ABCDEFGH" + "IJKLMNOP"), ["aws-access-key-id"])
        self.assertEqual(commit_rules.wide_secret_rules("ASIAN AS" + "IA" + "abcdefghijklmnop AS" + "IA" + "ABCDEFGHIJ"), [])

    def test_rules_are_sorted_and_never_echo(self) -> None:
        text = "A_" + "TOKEN" + "=" + "v1 and AK" + "IA" + "Q" * 16
        self.assertEqual(commit_rules.wide_secret_rules(text), ["aws-access-key-id", "secret-like-environment-assignment"])


class LocalFileRuleTest(unittest.TestCase):
    def test_local_instruction_files(self) -> None:
        for name in ("CLAUDE.local.md", "AGENTS.local.md", "notes/foo.local.md", ".claude/settings.local.json"):
            self.assertEqual(commit_rules.local_file_rule(name), "local-instruction-file-staged", name)

    def test_secret_files_except_the_example(self) -> None:
        self.assertEqual(commit_rules.local_file_rule(".env"), "local-secret-file-staged")
        self.assertEqual(commit_rules.local_file_rule("backend/.env.production"), "local-secret-file-staged")
        self.assertIsNone(commit_rules.local_file_rule(".env.example"))
        self.assertIsNone(commit_rules.local_file_rule("AGENTS.md"))


class StagedScanTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        git(self.root, "init", "-q", "-b", "main")
        (self.root / ".gitignore").write_text("secrets/\n", encoding="utf-8")
        (self.root / "README.md").write_text("# temporary\n", encoding="utf-8")
        git(self.root, "add", ".gitignore", "README.md")
        git(self.root, "commit", "-q", "-m", "chore: bootstrap temporary repository")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def stage(self, relative: str, text: str, force: bool = False) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        try:
            path.read_bytes()
        except PermissionError:
            # The Codex review sandbox (adapters/codex-review.sb) denies file-read on
            # secret-file names, so git add could not read this file either.
            self.skipTest(f"file-read of {relative} denied by the review sandbox secret-file name rule")
        git(self.root, "add", *(["-f"] if force else []), relative)

    def test_clean_stage_passes_with_no_advisory(self) -> None:
        self.stage("docs/note.md", "A plain note.\n")
        report = commit_rules.scan_staged(self.root)
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["advisories"], [])

    def test_staged_local_instruction_file_fails(self) -> None:
        self.stage("CLAUDE.local.md", "private session routine\n")
        report = commit_rules.scan_staged(self.root)
        self.assertEqual(report["result"], "FAIL")
        self.assertIn({"path": "CLAUDE.local.md", "rule": "local-instruction-file-staged"}, report["findings"])
        self.assertNotIn("private session routine", str(report))

    def test_staged_ignored_path_fails(self) -> None:
        self.stage("secrets/key.txt", "not-a-real-value\n", force=True)
        report = commit_rules.scan_staged(self.root)
        self.assertEqual(report["result"], "FAIL")
        self.assertIn({"path": "secrets/key.txt", "rule": "gitignored-path-staged"}, report["findings"])
        self.assertNotIn("not-a-real-value", str(report))

    def test_staged_wide_secret_form_fails_without_echo(self) -> None:
        self.stage("deploy/run.sh", "export OPENAI_API_" + "KEY" + "=" + "synthetic-value\n")
        report = commit_rules.scan_staged(self.root)
        self.assertEqual(report["result"], "FAIL")
        self.assertEqual(report["findings"], [{"path": "deploy/run.sh", "rule": "secret-like-environment-assignment"}])
        self.assertIn("aws-access-key-id", report["checks"])
        self.assertNotIn("synthetic-value", str(report))

    def test_vendor_name_is_an_advisory_not_a_failure(self) -> None:
        self.stage("docs/decision.md", "The adapter targets Claude Code as the development environment.\n")
        report = commit_rules.scan_staged(self.root)
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(report["advisories"], [{"path": "docs/decision.md", "rule": "vendor-name-in-content", "term": "claude"}])
        self.assertNotIn("development environment", str(report))

    def test_explicit_paths_are_scanned_without_staging(self) -> None:
        (self.root / "AGENTS.local.md").write_text("local\n", encoding="utf-8")
        report = commit_rules.scan_staged(self.root, ["AGENTS.local.md"])
        self.assertEqual(report["result"], "FAIL")

    def test_cli_exit_codes(self) -> None:
        def run(argv: list[str]) -> tuple[int, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = commit_rules.main(argv)
            return code, out.getvalue()

        self.stage("docs/note.md", "fine\n")
        code, text = run(["--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn('"result": "PASS"', text)
        self.stage(".env", "SEC" + "RET=" + "synthetic\n", force=True)
        code, text = run(["--root", str(self.root)])
        self.assertEqual(code, 1)
        self.assertNotIn("synthetic", text)
        with tempfile.TemporaryDirectory() as plain:
            self.assertEqual(run(["--root", plain])[0], 2)


if __name__ == "__main__":
    unittest.main()
