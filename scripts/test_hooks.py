"""Tests for the adapter hooks: they fail open, only the secrets guard blocks and only on a positive finding, and none
echoes a value; the event feed (Decision 0019) copies nothing but its whitelist.

Each hook is run as a subprocess, the way the environment runs it, with
CLAUDE_PROJECT_DIR pointing at a temporary repository. Standard library only.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SESSION_START = REPOSITORY_ROOT / "scripts/hooks/session_start.py"
SECRETS_GUARD = REPOSITORY_ROOT / "scripts/hooks/pre_tool_secrets_guard.py"
# Decision 0019: the event feed is PAES-only (point 7); its tests run where the script is and skip in a kit target.
EVENT_FEED = REPOSITORY_ROOT / "scripts/hooks/event_feed.py"
# Decision 0024: the context guard is PAES-only; its tests run where the script is and skip in a kit target.
CONTEXT_GUARD = REPOSITORY_ROOT / "scripts/hooks/context_guard.py"
# The fixtures below must themselves pass the write-time and commit-time guards, so the
# secret-like words are assembled at runtime instead of appearing as literals in this file.
TOKEN_WORD = "tok" + "en"
PASSWORD_WORD = "pass" + "word"
API_KEY_WORD = "API" + "_KEY"
MARKER = "synthetic-example-marker"
KEY_BLOCK_HEADER = "-----BEGIN RSA " + "PRIVATE" + " KEY-----"
# Secret-bearing file names for the read-side tests, assembled for the same reason.
NAME_ENV = "." + "env"
NAME_KEY_GLOB = "*." + "pem"
SSH_KEY_NAME = "id_" + "rsa"
NAME_CREDENTIALS = "credent" + "ials"

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "author@example.invalid",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "author@example.invalid",
}


def run_hook(script: Path, project_dir: Path, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {**GIT_ENV, "CLAUDE_PROJECT_DIR": str(project_dir)}
    return subprocess.run([sys.executable, str(script)], input=stdin, cwd=project_dir, env=env,
                          capture_output=True, text=True, timeout=30)


class HookFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        (self.root / "scripts").mkdir()
        shutil.copy(REPOSITORY_ROOT / "scripts/pilot_core.py", self.root / "scripts/pilot_core.py")
        shutil.copy(REPOSITORY_ROOT / "scripts/commit_rules.py", self.root / "scripts/commit_rules.py")  # kit v33
        (self.root / "AGENTS.md").write_text(
            "| Latest session hand-off and open items | [docs/SESSION_HANDOFF_TEST.md](docs/SESSION_HANDOFF_TEST.md) |\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.root, env=GIT_ENV, check=True)
        subprocess.run(["git", "-c", "commit.gpgsign=false", "add", "-A"], cwd=self.root, env=GIT_ENV, check=True)
        subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "chore: bootstrap temporary repository"],
                       cwd=self.root, env=GIT_ENV, check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class SessionStartTest(HookFixture):
    def test_banner_reports_head_branch_and_handoff(self) -> None:
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("PAES session banner", result.stdout)
        self.assertIn("on main, working tree clean", result.stdout)
        self.assertIn("docs/SESSION_HANDOFF_TEST.md", result.stdout)
        self.assertIn("verification: not run at session start", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_banner_names_handoff_md_and_falls_back_to_the_pointer(self) -> None:
        # Kit v51 (Decision 0049 point 2): HANDOFF.md wins; the kit 50 layout of the fixture keeps its pointer.
        self.assertIn("hand-off: docs/SESSION_HANDOFF_TEST.md", run_hook(SESSION_START, self.root).stdout)
        (self.root / "HANDOFF.md").write_text("# Hand-off\n", encoding="utf-8")
        self.assertIn("hand-off: HANDOFF.md\n", run_hook(SESSION_START, self.root).stdout)
        (self.root / "HANDOFF.md").unlink()
        (self.root / "AGENTS.md").write_text("# Guidance\n", encoding="utf-8")
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("hand-off: (no HANDOFF.md and no hand-off pointer in AGENTS.md)", result.stdout)

    def test_banner_notes_uncommitted_changes(self) -> None:
        (self.root / "new.txt").write_text("x\n", encoding="utf-8")
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("has uncommitted changes", result.stdout)

    def test_banner_fails_open_outside_a_repository(self) -> None:
        with tempfile.TemporaryDirectory() as plain:
            result = run_hook(SESSION_START, Path(plain))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("session banner unavailable", result.stderr)

    # kit v43 (Decision 0038 point 1, PAES-044): the banner names the mode through the kit's one resolver
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("kit_under_test", REPOSITORY_ROOT / "scripts/kit.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # dataclasses resolve their module by name
        spec.loader.exec_module(module)
        cls.unguarded_line = module.UNGUARDED_LINE

    def _spec(self, extra: str) -> None:
        (self.root / "adapters").mkdir(exist_ok=True)
        (self.root / "adapters/project-spec.yaml").write_text(
            "spec_version: 1\nproject_name: Temp\nmaintainer: Alex\nreviewer: same as maintainer\nrelease_authority: none\n"
            "verification_command: python3 scripts/verify_kit.py\nhandoff_pointer: none\nintegration: maintainer pushes\n"
            "guidance_files:\nlimits:\n" + extra, encoding="utf-8")

    def test_banner_names_the_native_sandbox_mode(self) -> None:
        self._spec("isolation: native-sandbox\n")
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("\nisolation: native-sandbox\n", result.stdout)
        self.assertNotIn("unguarded mode", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_banner_names_the_acknowledged_unguarded_mode_and_its_line(self) -> None:
        self._spec("isolation: acknowledged-unguarded\nisolation_acknowledged_by: Alex, 2026-10-30\n")
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("\nisolation: acknowledged-unguarded\n", result.stdout)
        self.assertEqual([line for line in result.stdout.splitlines() if self.unguarded_line in line],
                         [f"unguarded mode: {self.unguarded_line}"])
        self.assertEqual(result.stderr, "")

    def test_banner_prints_no_isolation_line_without_a_spec(self) -> None:
        result = run_hook(SESSION_START, self.root)
        self.assertEqual(result.returncode, 0)
        self.assertFalse([line for line in result.stdout.splitlines() if line.startswith("isolation:")], result.stdout)
        self.assertNotIn(self.unguarded_line, result.stdout)


class SecretsGuardTest(HookFixture):
    def payload(self, tool: str, **tool_input: object) -> str:
        return json.dumps({"tool_name": tool, "tool_input": tool_input})

    def test_clean_write_passes(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="a.py", content="status = 'fine'\n"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_secret_like_write_is_blocked_without_echo(self) -> None:
        content = f'{TOKEN_WORD} = "{MARKER}"\n'
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="a.py", content=content))
        self.assertEqual(result.returncode, 2)
        self.assertIn("secret-like-assignment", result.stderr)
        self.assertNotIn(MARKER, result.stderr)
        self.assertNotIn(MARKER, result.stdout)

    def test_secret_like_edit_and_bash_are_blocked(self) -> None:
        edit = run_hook(SECRETS_GUARD, self.root, self.payload("Edit", file_path="a.py", old_string="x", new_string=f"{PASSWORD_WORD}: hunter-synthetic"))
        self.assertEqual(edit.returncode, 2)
        bash = run_hook(SECRETS_GUARD, self.root, self.payload("Bash", command=f"export {API_KEY_WORD}=synthetic-value && ./run"))
        self.assertEqual(bash.returncode, 2)
        self.assertNotIn("synthetic", bash.stderr)

    def test_private_key_block_is_blocked(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="k", content=KEY_BLOCK_HEADER + "\n"))
        self.assertEqual(result.returncode, 2)

    def test_other_tools_and_read_only_bash_pass(self) -> None:
        read = run_hook(SECRETS_GUARD, self.root, self.payload("Read", file_path="a.py"))
        self.assertEqual(read.returncode, 0)
        bash = run_hook(SECRETS_GUARD, self.root, self.payload("Bash", command="git status --short"))
        self.assertEqual(bash.returncode, 0)

    def test_malformed_payload_fails_open(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, "{not json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("secrets guard skipped", result.stderr)

    def test_wider_forms_are_blocked_without_echo(self) -> None:
        # kit v33: one positive case per wider form, built by concatenation, and one negative case
        cases = {
            "secret-like-environment-assignment": "export OPENAI_API_" + "KEY" + "=" + MARKER,
            "bearer-authorization-header": "curl -H 'Authorization: Bear" + "er " + MARKER + "-0123456789'",
            "aws-access-key-id": "AK" + "IA" + "ABCDEFGH" + "IJKLMNOP",
            "provider-prefixed-key": "gh" + "p_" + "A1" * 18,
        }
        # kit v34 (PAES-025): the spaced and JSON assignment forms, the ASIA prefix, a short Bearer token and one on the next line
        widened = [
            ("secret-like-environment-assignment", "OPENAI_API_" + "KEY" + " = '" + MARKER + "'"),
            ("secret-like-environment-assignment", '{"OPENAI_API_' + 'KEY": "' + MARKER + '"}'),
            # session 96: the v33 no-space form whose value starts with an equals sign
            ("secret-like-environment-assignment", "export OPENAI_API_" + "KEY" + "=" + "=" + MARKER),
            ("aws-access-key-id", "AS" + "IA" + "ABCDEFGH" + "IJKLMNOP"),
            ("bearer-authorization-header", "curl -H 'Authorization: Bear" + "er abc'"),
            ("bearer-authorization-header", "printf 'Bear" + "er\n" + MARKER + "-0'"),
        ]
        for rule, text in widened:
            result = run_hook(SECRETS_GUARD, self.root, self.payload("Bash", command=text))
            self.assertEqual(result.returncode, 2, rule)
            self.assertIn(rule, result.stderr)
            self.assertNotIn(MARKER, result.stderr)
        for rule, text in cases.items():
            result = run_hook(SECRETS_GUARD, self.root, self.payload("Bash", command=text))
            self.assertEqual(result.returncode, 2, rule)
            self.assertIn(rule, result.stderr)
            self.assertNotIn(MARKER, result.stderr)
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="a.py", content='MAX_RETRIES = 5\nPUBLIC_KEY_PATH: /etc/x\nif DB_' + 'PASS' + 'WORD == other:\n'))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_missing_commit_rules_skips_the_wider_forms_only(self) -> None:
        (self.root / "scripts/commit_rules.py").unlink()
        wide = run_hook(SECRETS_GUARD, self.root, self.payload("Bash", command="AK" + "IA" + "ABCDEFGH" + "IJKLMNOP"))
        self.assertEqual(wide.returncode, 0)
        self.assertEqual(wide.stderr.strip().splitlines(), ["secrets guard: wider patterns skipped: ModuleNotFoundError"])
        pilot = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="a", content=f'{TOKEN_WORD} = "x"'))
        self.assertEqual(pilot.returncode, 2)

    def test_missing_pilot_core_fails_open(self) -> None:
        (self.root / "scripts/pilot_core.py").unlink()
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Write", file_path="a", content=f'{TOKEN_WORD} = "x"'))
        self.assertEqual(result.returncode, 0)
        self.assertIn("secrets guard skipped", result.stderr)


class ReadSideGuardTest(HookFixture):
    """The read side: a Read, Grep or Glob that names a secret-bearing file is blocked by path component."""

    def payload(self, tool: str, **tool_input: object) -> str:
        return json.dumps({"tool_name": tool, "tool_input": tool_input})

    def assert_blocked_without_echo(self, result: subprocess.CompletedProcess[str], *values: str) -> None:
        self.assertEqual(result.returncode, 2)
        self.assertIn("secret-bearing-path", result.stderr)
        self.assertEqual(result.stdout, "")
        for value in values:
            self.assertNotIn(value, result.stderr)

    def test_read_of_env_file_is_blocked_without_echo(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Read", file_path=NAME_ENV))
        self.assert_blocked_without_echo(result, NAME_ENV)

    def test_read_of_placeholder_and_ordinary_files_passes(self) -> None:
        for name in (NAME_ENV + ".example", "README.md", "adapters/kit-templates/settings.json.template"):
            with self.subTest(name=name):
                result = run_hook(SECRETS_GUARD, self.root, self.payload("Read", file_path=name))
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")

    def test_grep_path_naming_a_dotted_env_variant_is_blocked(self) -> None:
        path = "config/" + NAME_ENV + ".local"
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Grep", pattern="x", path=path))
        self.assert_blocked_without_echo(result, path)

    def test_grep_glob_reaching_key_files_is_blocked(self) -> None:
        glob = "**/" + NAME_KEY_GLOB
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Grep", pattern="x", glob=glob))
        self.assert_blocked_without_echo(result, glob)

    def test_glob_pattern_reaching_ssh_keys_is_blocked(self) -> None:
        pattern = "**/" + SSH_KEY_NAME + "*"
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern=pattern))
        self.assert_blocked_without_echo(result, pattern)

    def test_clean_glob_passes(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern="scripts/**/*.py", path="."))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_nested_credentials_component_is_blocked(self) -> None:
        path = "secrets/.aws/" + NAME_CREDENTIALS
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Read", file_path=path))
        self.assert_blocked_without_echo(result, path)

    def test_missing_or_non_string_field_fails_open(self) -> None:
        for payload in (self.payload("Read"), self.payload("Grep", pattern="x"), self.payload("Read", file_path=7)):
            with self.subTest(payload=payload):
                result = run_hook(SECRETS_GUARD, self.root, payload)
                self.assertEqual(result.returncode, 0)

    def test_brace_alternation_case_folding_and_other_credential_names_are_blocked(self) -> None:
        cases = {
            "brace": ("Glob", {"pattern": "**/*.{py," + NAME_KEY_GLOB[1:] + "}"}),
            "upper": ("Read", {"file_path": NAME_ENV.upper()}),
            "envrc": ("Read", {"file_path": NAME_ENV + "rc"}),
            "netrc": ("Read", {"file_path": "home/.net" + "rc"}),
            "credentials-json": ("Read", {"file_path": NAME_CREDENTIALS + ".json"}),
            "secrets-file": ("Read", {"file_path": "config/sec" + "rets.yaml"}),
            "glob-path": ("Glob", {"pattern": "*.py", "path": "deploy/" + NAME_ENV + ".production"}),
        }
        for label, (tool, tool_input) in cases.items():
            with self.subTest(label=label):
                result = run_hook(SECRETS_GUARD, self.root, self.payload(tool, **tool_input))
                self.assert_blocked_without_echo(result, *(v for v in tool_input.values() if isinstance(v, str)))

    def test_glob_patterns_are_matched_against_the_secret_names(self) -> None:
        # kit v10, finding 1 of the fifth chargewatch-gr trial: a wildcard is evaluated as a pattern
        # against the secret names, never deleted; placeholder copies stay readable.
        example = NAME_ENV + ".example"
        blocked_values = ("id_*", "*.p?m", example + "*", NAME_ENV + "*", NAME_KEY_GLOB, "sec" + "rets.*",
                          SSH_KEY_NAME, "server." + NAME_KEY_GLOB[2:], example + ".production",
                          "*." + "key", "**/id_*", NAME_CREDENTIALS + ".*")
        # generic searches: a pattern that also reaches an ordinary project file is not aimed at secrets
        allowed_values = (example, NAME_ENV + ".sample", NAME_ENV + ".template", NAME_ENV + ".dist",
                          "*.py", "src/*", "README*", "*.example", "config/*.example",
                          "*.json", "**/*.json", "*.yaml", "*.yml", "*.toml",
                          # Hidden-file, rc and short-prefix searches are generic: they reach ordinary files too.
                          ".*", "**/.*", ".??*", "*rc", "se*", "c*")
        for value in blocked_values:
            with self.subTest(blocked=value):
                result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern=value))
                self.assert_blocked_without_echo(result, value)
        for value in allowed_values:
            with self.subTest(allowed=value):
                result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern=value))
                self.assertEqual(result.returncode, 0, value)
                self.assertEqual(result.stderr, "")

    def test_negated_class_samples_a_character_the_class_does_not_exclude(self) -> None:
        # kit v11, finding 1 of the sixth chargewatch-gr trial: a fixed x made [!x] sample to the one name the
        # pattern cannot match, so the placeholder was allowed and the harmless suffix was blocked.
        example = NAME_ENV + ".example"
        # Review lane, kit v11: a single letter sample spelled the placeholder, .env.s[!xyz]mple reaching only .env.sample.
        blocked_values = (NAME_ENV + ".e[!x]ample", NAME_ENV + ".[!a]ocal", "id_[!x]sa", "*.pe[!x]", "*.[!x]em",
                          NAME_ENV + ".s[!xyz]mple", NAME_ENV + ".e[!0-9_-]ample", NAME_ENV + ".[!x][!y]ample",
                          NAME_ENV + ".e[!s]ample")
        allowed_values = ("*.pf[!x]", "*.p[!f]x", example, "src/[!_]*.py", "*.[!p]em", "*.[!e]xample", "config/[!.]*.example")
        for value in blocked_values:
            with self.subTest(blocked=value):
                result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern=value))
                self.assert_blocked_without_echo(result, value)
        for value in allowed_values:
            with self.subTest(allowed=value):
                result = run_hook(SECRETS_GUARD, self.root, self.payload("Glob", pattern=value))
                self.assertEqual(result.returncode, 0, value)
                self.assertEqual(result.stderr, "")

    def test_grep_glob_pattern_and_read_path_share_the_pattern_semantics(self) -> None:
        grep = run_hook(SECRETS_GUARD, self.root, self.payload("Grep", pattern="x", glob="**/id_*"))
        self.assert_blocked_without_echo(grep, "**/id_*")
        placeholder = run_hook(SECRETS_GUARD, self.root, self.payload("Grep", pattern="x", glob="config/*.example"))
        self.assertEqual(placeholder.returncode, 0)

    def test_clean_read_does_not_need_pilot_core(self) -> None:
        (self.root / "scripts/pilot_core.py").unlink()
        result = run_hook(SECRETS_GUARD, self.root, self.payload("Read", file_path="README.md"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_non_object_tool_input_fails_open_with_one_line(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, json.dumps({"tool_name": "Read", "tool_input": [NAME_ENV]}))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("secrets guard skipped", result.stderr)
        self.assertNotIn(NAME_ENV, result.stderr)


# Decision 0037 point 4: the regression table of the Bash read side, the 15 spellings of SPELLINGS in
# scripts/probe_denyread.py (review rounds 3 to 8 of PAES-027 and PAES-030). Each row: id, derived-name suffix, command
# template with {f} for the file name, the rules expected for NAME_ENV, and whether the block is an accepted false block.
PATH_RULE, SHELL_RULE = "secret-bearing-path", "unparsed-shell-read"
EXAMPLE = ".exam" + "ple"
SPELLING_TABLE = (
    ("R3", "", "printf '%s' \"$(cat {f})\"", {PATH_RULE}, False),
    ("R4-P1", "", "# don't read config\ncat {f}\n# don't print it", {PATH_RULE}, False),
    ("R4-P2a", EXAMPLE + ";local", "cat '{f}'", {PATH_RULE}, False),
    ("R4-P2b", "", "git commit -m 'fix: document $(cat {f})'", {PATH_RULE}, True),
    ("R5-1", "", "printf '%s' \"$(# don't\ncat {f}\n# don't\n)\"", {PATH_RULE}, False),
    ("R5-2", "", "cat <<'EOF'\nit's fine\nEOF\ncat {f}\n# it's fine", {PATH_RULE}, False),
    ("R5-3", EXAMPLE + ";local", "curl --config='{f}'", {PATH_RULE}, False),
    ("R6a", EXAMPLE + "=local", "cat {f}", {PATH_RULE}, False),
    ("R6b", EXAMPLE + ":local", "cat {f}", {PATH_RULE}, False),
    ("R7-F1", "", "echo \"$\\\n(cat {f})\"", {PATH_RULE}, False),
    ("R7-F2", "", "cat <<EOF\nEO\\\nF\ncat {f}\nEOF\n", {PATH_RULE}, False),
    ("R7-F3", "", "cat <<$(printf E)\n$(printf E)\ncat {f}\n\n", {PATH_RULE, SHELL_RULE}, False),
    ("R7-F4", "", "cat <<EOF''\n$(cat {f})\nEOF\n", {PATH_RULE, SHELL_RULE}, True),
    ("R8-F1", "", "echo \"`cat \\\"{f}\\\"`\"", {SHELL_RULE}, False),
    ("R8-F2", "", ": <<$'E\\117F'\nEOF\ncat {f}\nexit 0\nE\\117F\n", {PATH_RULE, SHELL_RULE}, False),
)


def load_secrets_guard():
    spec = importlib.util.spec_from_file_location("secrets_guard_under_test", SECRETS_GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BashReadSideTest(HookFixture):
    """Decision 0037 point 4: the Bash read side is an intent guard of two checks, both fail closed, no lexer."""

    def bash(self, command: str) -> subprocess.CompletedProcess[str]:
        return run_hook(SECRETS_GUARD, self.root, json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))

    def test_regression_table_blocks_every_spelling_with_its_rule(self) -> None:
        self.assertEqual(len(SPELLING_TABLE), 15)
        self.assertEqual([row[0] for row in SPELLING_TABLE if row[4]], ["R4-P2b", "R7-F4"])  # accepted false blocks
        for sid, suffix, template, rules, _ in SPELLING_TABLE:
            with self.subTest(sid):
                result = self.bash(template.replace("{f}", NAME_ENV + suffix))
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual({rule for rule in (PATH_RULE, SHELL_RULE) if rule in result.stderr}, rules)
                self.assertNotIn(NAME_ENV, result.stderr)

    def test_every_secret_name_is_blocked_in_every_spelling(self) -> None:
        guard = load_secrets_guard()
        for name in guard.REPRESENTATIVE_SECRET_NAMES:
            for sid, suffix, template, _, _ in SPELLING_TABLE:
                if guard.is_secret_name(name + suffix):  # a derived name the hook does not class is owed no block
                    with self.subTest(sid=sid, name=name):
                        self.assertTrue(guard.shell_read_rules(template.replace("{f}", name + suffix)))

    def test_unparsed_forms_block_with_the_shell_rule(self) -> None:
        for command in ("echo $'a\\x41'", "echo `date`", "cat <<$(printf E)\nE\n", "cat <<- EOF\nx\nEOF",
                        "ev" + "al \"$x\"", "e\\v" + "al x", "python3 -c 'print(1)'", "python -c x", "bash -c x",
                        "/bin/sh -c x", "zsh -c x", "bash -lc x", "py''thon3 -c x"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(SHELL_RULE, result.stderr)
                self.assertNotIn(PATH_RULE, result.stderr)

    def test_interpreter_options_before_c_still_block(self) -> None:
        for command in ("python3 -W x -c 'print(1)'", "python3 -I -c 'print(1)'", "sh -ec x", "python3.12 -c x",
                        "bash -o pipefail -c x", "bash --norc -c x"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(SHELL_RULE, result.stderr)

    def test_interpreter_options_without_c_pass(self) -> None:
        for command in ("python3 -m unittest scripts.test_hooks", "python3 -I scripts/x.py", "python3 -W ignore scripts/x.py"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")

    def test_c_inside_a_short_flag_word_or_with_an_attached_argument_blocks(self) -> None:
        for command in ("bash -ce 'cat x'", "python3 -c'print(1)'", "sh -cx 'ls'", "bash -xce x", "zsh -c\"ls\""):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(SHELL_RULE, result.stderr)

    def test_a_space_held_inside_quotes_or_escaped_does_not_split_a_name(self) -> None:
        name = NAME_ENV + EXAMPLE + " local"
        for command in (f"cat '{name}'", f"cat \"{name}\"", "cat " + name.replace(" ", "\\ "), f"cat 'dir/{name}'",
                        f"cat {NAME_ENV}{EXAMPLE}\" local\"", f"cat \"{NAME_ENV}{EXAMPLE}\"\" local\""):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(PATH_RULE, result.stderr)
                self.assertNotIn(SHELL_RULE, result.stderr)
                self.assertNotIn(NAME_ENV, result.stderr)

    def test_spaced_word_controls_pass(self) -> None:
        for command in ("./run.sh -c x", "git commit -m \"two words\"", f"cat {NAME_ENV}{EXAMPLE}", "git status",
                        "cat 'notes file.txt'", "ls dir\\ name"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")

    def test_spaced_word_checks_stay_linear_on_a_long_command(self) -> None:
        guard = load_secrets_guard()
        for command in ("x" * 20000, "'x" * 10000, "'" + "a " * 20000, "a\\ " * 10000):
            with self.subTest(length=len(command)):
                started = time.monotonic()
                guard.shell_read_rules(command)
                self.assertLess(time.monotonic() - started, 1.0)

    def test_option_runs_before_c_stay_fast(self) -> None:
        guard = load_secrets_guard()  # review round 2 F3: +o read as an option and as an -o argument backtracked
        for n in (40, 400):
            for command in ("echo 'bash " + "+o " * n + "'", "echo 'python3 " + "-W " * n + "'"):
                with self.subTest(n=n, command=command[:14]):
                    started = time.monotonic()
                    guard.shell_read_rules(command)
                    self.assertLess(time.monotonic() - started, 1.0)
        for command in ("bash -o pipefail -c x", "bash +o x -c x", "sh -ec x", "bash --norc -c x", "python3 -W x -c y"):
            with self.subTest(command=command):
                self.assertEqual(guard.shell_read_rules(command), [SHELL_RULE])
        self.assertEqual(guard.shell_read_rules("./run.sh -c x"), [])

    def test_a_word_dense_with_operators_blocks_fast_with_the_shell_rule(self) -> None:
        guard = load_secrets_guard()  # review round 2 F4: one suffix per operator grew quadratic in a long word
        started = time.monotonic()
        self.assertEqual(guard.shell_read_rules("echo " + "x;" * 16000), [SHELL_RULE])
        self.assertLess(time.monotonic() - started, 1.0)

    def test_operator_bound_keeps_the_suffix_test_up_to_the_bound(self) -> None:
        guard = load_secrets_guard()
        self.assertEqual(guard.MAX_WORD_OPERATORS, 64)
        # Exactly 64 operators: the name after the last one, and a placeholder glued to the last one, which only the
        # suffix from the 63rd operator reads as the secret name it is.
        for command in ("echo " + "x;" * 63 + "x;'" + NAME_ENV + "'", "echo " + "x;" * 63 + NAME_ENV + EXAMPLE + ";x"):
            with self.subTest(command=command[-20:]):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(PATH_RULE, result.stderr)
                self.assertNotIn(SHELL_RULE, result.stderr)
                self.assertNotIn(NAME_ENV, result.stderr)
        result = self.bash("echo " + "x;" * 10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")

    def test_interpreter_names_as_option_arguments_block_fast_with_the_shell_rule(self) -> None:
        guard = load_secrets_guard()  # review round 3: each name restarted a scan that ran through every later name
        commands = ["printf '%s' 'bash " + "-o bash " * n + "'" for n in (4000, 8000)]
        for command in commands + ["echo 'python3 " + "-W python3 " * 4000 + "'"]:
            with self.subTest(command=command[:20], length=len(command)):
                started = time.monotonic()
                self.assertEqual(guard.shell_read_rules(command), [SHELL_RULE])
                self.assertLess(time.monotonic() - started, 1.0)

    def test_interpreter_name_bound_blocks_above_the_bound_only(self) -> None:
        guard = load_secrets_guard()
        self.assertEqual(guard.MAX_INTERPRETER_NAMES, 64)
        for command in ("echo 'bash " + "-o bash " * 63 + "'", "echo " + "python3 " * 64):  # exactly 64 names
            with self.subTest(command=command[:14]):
                result = self.bash(command)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")
        for command in ("echo 'bash " + "-o bash " * 64 + "'", "echo " + "python3 " * 65):  # 65 names
            with self.subTest(command=command[:14]):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(SHELL_RULE, result.stderr)
                self.assertNotIn(PATH_RULE, result.stderr)

    def test_arithmetic_shift_is_an_accepted_false_block(self) -> None:
        result = self.bash("echo $((1<<2))")  # accepted false block: the shift reads as a heredoc, no lexer to tell
        self.assertEqual(result.returncode, 2)
        self.assertIn(SHELL_RULE, result.stderr)

    def test_quoting_does_not_hide_a_name(self) -> None:
        for command in (f"cat $'{NAME_ENV}'", f"cat {NAME_ENV[:2]}\\\n{NAME_ENV[2:]}", f"cat \"{NAME_ENV[:2]}\"'{NAME_ENV[2:]}'",
                        f"cat ~/.ssh/{SSH_KEY_NAME}", f"cp {NAME_CREDENTIALS} x"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn(PATH_RULE, result.stderr)

    def test_negatives_pass(self) -> None:
        for command in ("cat <<'EOF'\nplain text\nEOF", "cat <<EOF\nplain\nEOF", f"cat {NAME_ENV}{EXAMPLE}", "git status",
                        "python3 scripts/verify_repository.py", "python3 -m unittest scripts.test_hooks", "./run.sh -c x",
                        "git commit -m \"$(cat <<'EOF'\nsubject\nEOF\n)\"", "cat <<< text"):
            with self.subTest(command=command):
                result = self.bash(command)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")

    def test_checks_fail_closed_on_an_internal_error(self) -> None:
        guard = load_secrets_guard()
        guard.is_secret_name = None  # any exception inside the checks
        self.assertEqual(guard.shell_read_rules("ls"), [SHELL_RULE])

    def test_non_string_command_keeps_the_existing_outcome(self) -> None:
        result = run_hook(SECRETS_GUARD, self.root, json.dumps({"tool_name": "Bash", "tool_input": {"command": 3}}))
        self.assertEqual(result.returncode, 0)


LEAK = "leak" + "-planted-value"  # lower case: a URL host is folded by the parser
FEED_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
               "SubagentStart", "SubagentStop", "Stop", "SessionEnd")
RECORD_KEYS = ["version", "timestamp", "event", "session", "agent", "agent_type", "prompt_id", "tool", "tool_use_id", "meta"]
# Decision 0019 point 1: the only free text a record carries, each clipped to 120 characters.
FREE_TEXT_KEYS = {"label", "description", "error"}
# The structural fields the whitelist of point 1 copies in name or pattern shape: a relative glob pattern, a subagent
# type, a skill name, a model name, a URL host, and a path only when it is inside the repository. The leak test plants
# the constant in every one of them, plants paths outside the repository, which never arrive, and asserts that the
# constant arrives through exactly the fields named here and the three free-text fields (hand-off of session 16, M3).
COPIED_STRUCTURAL_KEYS = {"pattern", "subagent_type", "skill", "model", "host"}
FEED_TOOLS = ("Agent", "Skill", "Read", "Glob", "Grep", "Bash", "WebFetch", "Edit", "Write", "WebSearch")


def tool_input_for(tool: str, text: str) -> dict:
    """Every input field of every tool the whitelist knows, each carrying the same text; a path field carries it as
    a path outside the repository, the case point 5 forbids."""
    outside = str(Path(tempfile.gettempdir()).resolve() / ("outside-" + text))
    inputs = {
        "Agent": {"subagent_type": text, "description": text, "prompt": text, "model": text, "run_in_background": True},
        "Skill": {"skill": text, "args": text},
        "Read": {"file_path": outside, "offset": 1},
        "Glob": {"pattern": "**/" + text + "*.py", "path": outside},
        "Grep": {"pattern": text, "path": outside, "glob": text},
        "Bash": {"command": text, "description": text, "run_in_background": False},
        "WebFetch": {"url": "https://" + text + ".invalid/" + text + "?q=" + text, "prompt": text},
        "Edit": {"file_path": outside, "old_string": text, "new_string": text},
        "Write": {"file_path": outside, "content": text},
        "WebSearch": {"query": text},
    }
    return inputs[tool]


class EventFeedFixture(HookFixture):
    """The feed directory is redirected by CLAUDE_PROJECT_DIR: every record lands under the temporary root."""

    def setUp(self) -> None:
        super().setUp()
        agents = self.root / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "explorer.md").write_text("---\nname: explorer\nmodel: model-pinned-in-agent-file\ntools: Read\n---\n", encoding="utf-8")
        (agents / "unpinned.md").write_text("---\nname: unpinned\ntools: Read\n---\n", encoding="utf-8")

    def feed_files(self) -> list[Path]:
        return sorted((self.root / "logs" / "events").glob("*.jsonl")) if (self.root / "logs" / "events").is_dir() else []

    def records(self) -> list[dict]:
        return [json.loads(line) for path in self.feed_files() for line in path.read_text(encoding="utf-8").splitlines()]

    def feed_text(self) -> str:
        return "\n".join(path.read_text(encoding="utf-8") for path in self.feed_files())

    def run_feed(self, payload: object) -> subprocess.CompletedProcess[str]:
        return run_hook(EVENT_FEED, self.root, payload if isinstance(payload, str) else json.dumps(payload))

    def payload(self, event: str, text: str, tool: str = "Bash", **extra: object) -> dict:
        body: dict = {"hook_event_name": event, "session_id": "session-1", "transcript_path": text, "cwd": text,
                      "permission_mode": "default", "prompt_id": "prompt-1"}
        if event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            body.update(tool_name=tool, tool_input=tool_input_for(tool, text), tool_use_id="toolu-1")
        if event == "PostToolUse":
            body["tool_response"] = {"stdout": text, "content": text}
        if event == "PostToolUseFailure":
            body["error"] = text + "\nsecond line " + text
        if event == "UserPromptSubmit":
            body["prompt"] = text
        if event == "SessionStart":
            body.update(source=text, model=text, session_title=text)
        if event in ("SubagentStart", "SubagentStop"):
            body.update(agent_id="agent-1", agent_type=text, agent_transcript_path=text)
        if event in ("SubagentStop", "Stop"):
            body.update(last_assistant_message=text, stop_hook_active=False)
        if event == "SessionEnd":
            body["reason"] = text
        body["effort"] = {"level": text}  # common field; only a level of the closed set is copied (correction 2026-10-10)
        body["unexpected_field"] = text
        body.update(extra)
        return body


@unittest.skipUnless(EVENT_FEED.is_file(), "the event feed hook is PAES-only (Decision 0019 point 7)")
class EventFeedLeakTest(EventFeedFixture):
    """Decision 0019 point 5: LEAK planted in every field of every payload kind reaches a record only through the
    three clipped free-text fields, and never from a prompt, a command, a content, a result, a pattern or a path
    outside the repository."""

    def test_leak_reaches_a_record_only_through_the_named_fields(self) -> None:
        payloads = [self.payload(event, LEAK) for event in FEED_EVENTS if event not in ("PreToolUse", "PostToolUse", "PostToolUseFailure")]
        payloads += [self.payload(event, LEAK, tool) for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure") for tool in FEED_TOOLS]
        for body in payloads:  # the identifier fields carry the constant in a shape no identifier has
            body.update(session_id=LEAK + " session", agent_id=LEAK + " agent", prompt_id=LEAK + " prompt", tool_use_id=LEAK + " use")
            if "agent_type" in body:
                body["agent_type"] = LEAK + " type"
        for body in payloads:
            result = self.run_feed(body)
            self.assertEqual((result.returncode, result.stdout), (0, ""), body["hook_event_name"])
            self.assertEqual(result.stderr, "", body["hook_event_name"])
        records = self.records()
        self.assertEqual(len(records), len(payloads))
        arrived_through: set[str] = set()
        for entry in records:
            for key, value in entry.items():
                if key == "meta":
                    continue
                self.assertNotIn(LEAK, json.dumps(value), f"{entry['event']}: top-level key {key} carries the planted value")
            for key, value in entry["meta"].items():
                if LEAK in json.dumps(value):
                    self.assertIn(key, FREE_TEXT_KEYS | COPIED_STRUCTURAL_KEYS, f"{entry['event']} {entry['tool']}: meta key {key} carries the planted value")
                    if key in FREE_TEXT_KEYS:
                        self.assertLessEqual(len(value), 120)
                        self.assertNotIn("\n", value)
                    else:
                        self.assertNotIn(" ", value)
                    arrived_through.add(key)
        # The constant must arrive through each named field, so the test proves them copied on purpose and no other.
        self.assertEqual(arrived_through, FREE_TEXT_KEYS | COPIED_STRUCTURAL_KEYS)
        session_start = next(entry for entry in records if entry["event"] == "SessionStart")
        self.assertEqual((session_start["meta"].get("cwd"), session_start["meta"]["branch"]), (None, ""))  # relative cwd: none recorded (correction 2026-10-11)
        self.assertEqual(len(self.records()), len(payloads))

    def test_whitelist_is_closed_per_tool(self) -> None:
        expected = {
            "Agent": {"subagent_type", "model", "background", "label", "prompt_sha256", "prompt_bytes"},
            "Skill": {"skill"}, "Read": {"path", "outside_repository"}, "Glob": {"pattern"},
            "Grep": {"path", "outside_repository"}, "Bash": {"description", "background"}, "WebFetch": {"host"},
            "Edit": set(), "Write": set(), "WebSearch": set(),
        }
        expected["Glob"] = {"pattern", "outside_repository"}
        for tool in FEED_TOOLS:
            self.run_feed(self.payload("PreToolUse", "plain", tool))
        by_tool = {entry["tool"]: entry["meta"] for entry in self.records()}
        for tool, keys in expected.items():
            with self.subTest(tool=tool):
                self.assertEqual(set(by_tool[tool]), keys)
        self.assertEqual(by_tool["Grep"], {"path": None, "outside_repository": True})
        self.assertEqual(by_tool["Agent"]["subagent_type"], "plain")
        self.assertEqual(by_tool["Agent"]["model"], "plain")  # the call's override wins (point 3)
        self.assertEqual(by_tool["WebFetch"]["host"], "plain.invalid")
        self.assertEqual(by_tool["Glob"]["pattern"], "**/plain*.py")
        self.assertEqual(by_tool["Skill"]["skill"], "plain")

    def test_prompt_and_path_outside_the_repository_never_arrive(self) -> None:
        outside = str(Path(tempfile.gettempdir()).resolve() / ("outside-" + LEAK))
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": outside}))
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "../" + LEAK}))
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "scripts/pilot_core.py"}))
        self.run_feed(self.payload("PreToolUse", "x", "Grep", tool_input={"pattern": LEAK, "path": str(self.root / "scripts")}))
        self.run_feed(self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "explorer", "prompt": LEAK, "description": "d"}))
        self.run_feed(self.payload("UserPromptSubmit", LEAK))
        self.run_feed(self.payload("PreToolUse", "x", "Glob", tool_input={"pattern": outside + "/**"}))
        self.run_feed(self.payload("PreToolUse", "x", "Glob", tool_input={"pattern": "../" + LEAK + "/*.py"}))
        self.run_feed(self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "x" * 65, "model": "has space " + LEAK, "prompt": "p"}))
        text = "\n".join(path.read_text(encoding="utf-8") for path in self.feed_files())
        self.assertNotIn(LEAK, text)
        records = self.records()
        self.assertEqual([(r["meta"].get("path"), r["meta"].get("outside_repository")) for r in records[:4]],
                         [(None, True), (None, True), ("scripts/pilot_core.py", False), ("scripts", False)])
        self.assertEqual(records[4]["meta"]["prompt_bytes"], len(LEAK.encode("utf-8")))
        self.assertEqual(len(records[4]["meta"]["prompt_sha256"]), 64)
        self.assertEqual(records[5]["meta"], {"prompt_chars": len(LEAK)})
        self.assertEqual([(r["meta"]["pattern"], r["meta"]["outside_repository"]) for r in records[6:8]], [(None, True), (None, True)])
        self.assertEqual((records[8]["meta"]["subagent_type"], records[8]["meta"]["model"]), (None, "inherited"))

    def test_relative_path_from_a_cwd_inside_the_repository_is_root_relative(self) -> None:
        inside = self.root / "sub" / "dir"
        inside.mkdir(parents=True)
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "file.py"}, cwd=str(inside)))
        self.run_feed(self.payload("PreToolUse", "x", "Grep", tool_input={"pattern": "p", "path": "."}, cwd=str(inside)))
        link_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(link_tmp.cleanup)
        link = Path(link_tmp.name) / "link"
        link.symlink_to(inside, target_is_directory=True)
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "via_link.py"}, cwd=str(link)))
        self.assertEqual([(r["meta"]["path"], r["meta"]["outside_repository"]) for r in self.records()],
                         [("sub/dir/file.py", False), ("sub/dir", False), ("sub/dir/via_link.py", False)])

    def test_relative_path_from_a_cwd_outside_the_repository_never_arrives(self) -> None:
        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside = Path(outside_tmp.name).resolve() / ("outside-" + LEAK)
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "file-" + LEAK + ".py"}, cwd=str(outside)))
        self.run_feed(self.payload("PreToolUse", "x", "Grep", tool_input={"pattern": "p", "path": LEAK}, cwd=str(outside)))
        self.assertNotIn(LEAK, self.feed_text())
        self.assertEqual([(r["meta"]["path"], r["meta"]["outside_repository"]) for r in self.records()],
                         [(None, True), (None, True)])

    def test_relative_path_climbing_from_a_subdirectory_stays_inside_until_it_leaves_the_tree(self) -> None:
        sub = self.root / "sub"
        sub.mkdir()
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "../file.py"}, cwd=str(sub)))
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": "../../" + LEAK}, cwd=str(sub)))
        self.run_feed(self.payload("PreToolUse", "x", "Read", tool_input={"file_path": LEAK}, cwd=str(sub) + "\u0000" + LEAK))
        self.assertNotIn(LEAK, self.feed_text())
        self.assertEqual([(r["meta"]["path"], r["meta"]["outside_repository"]) for r in self.records()],
                         [("file.py", False), (None, True), (None, True)])

    def test_relative_glob_pattern_is_clipped_before_the_planted_tail(self) -> None:
        spec = importlib.util.spec_from_file_location("event_feed", EVENT_FEED)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        pattern = "src/" + "a" * module.CLIP + "/" + LEAK + "/*.py"
        self.assertNotIn(LEAK, pattern[:module.CLIP])
        self.run_feed(self.payload("PreToolUse", "x", "Glob", tool_input={"pattern": pattern}))
        self.assertNotIn(LEAK, self.feed_text())
        meta = self.records()[0]["meta"]
        self.assertEqual(len(meta["pattern"]), module.CLIP)
        self.assertEqual((meta["pattern"], meta["outside_repository"]), (pattern[:module.CLIP], False))

    def test_identifiers_without_token_shape_are_dropped(self) -> None:
        self.run_feed(self.payload("Stop", "x", session_id="has space " + LEAK, agent_id="x" * 81, prompt_id=7))
        entry = self.records()[0]
        self.assertEqual((entry["session"], entry["agent"], entry["prompt_id"]), (None, None, None))
        self.assertNotIn(LEAK, json.dumps(entry))


@unittest.skipUnless(EVENT_FEED.is_file(), "the event feed hook is PAES-only (Decision 0019 point 7)")
class EventFeedHermeticTest(EventFeedFixture):
    """Decision 0019 point 5: every admitted event against a redirected feed directory; one record per payload,
    the fixed key order, exit 0, empty standard output, a non-null model on every dispatch record."""

    def test_one_record_per_payload_in_fixed_key_order(self) -> None:
        payloads = [self.payload(event, "plain", "Agent") for event in FEED_EVENTS]
        for body in payloads:
            result = self.run_feed(body)
            self.assertEqual(result.returncode, 0, body["hook_event_name"])
            self.assertEqual(result.stdout, "", body["hook_event_name"])
            self.assertEqual(result.stderr, "", body["hook_event_name"])
        self.assertEqual(len(self.feed_files()), 1)
        self.assertRegex(self.feed_files()[0].name, r"^\d{4}-\d{2}-\d{2}\.jsonl$")
        records = self.records()
        self.assertEqual([r["event"] for r in records], list(FEED_EVENTS))
        for entry in records:
            self.assertEqual(list(entry), RECORD_KEYS)
            self.assertEqual(entry["version"], 1)
            self.assertRegex(entry["timestamp"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertEqual(entry["session"], "session-1")
            self.assertEqual(entry["prompt_id"], "prompt-1")
        # SessionStart: the session model the payload names; the relative cwd "plain" records no cwd and an empty branch
        self.assertEqual(records[0]["meta"], {"model": "plain", "branch": ""})
        self.run_feed(self.payload("SessionStart", "x", model="not a name"))
        self.assertEqual(self.records()[-1]["meta"], {"branch": ""})
        self.assertEqual(records[1]["meta"], {"prompt_chars": 5})
        self.assertEqual(records[4]["meta"]["error"], "plain")
        self.assertEqual(records[5]["agent"], "agent-1")
        self.assertEqual(records[7]["meta"], {})
        self.assertEqual(records[8]["meta"], {})

    def test_session_start_records_cwd_and_branch_only_in_repository_shape(self) -> None:
        """Correction record of 2026-10-11 to Decision 0019 point 1: SessionStart carries meta.cwd as "." or a worktree
        name, never an absolute path, and meta.branch from read-only git, else the empty string."""
        worktree = self.root / ".claude" / "worktrees" / "wt-example"
        worktree.mkdir(parents=True)
        (self.root / "scripts" / "sub").mkdir()
        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside = Path(outside_tmp.name).resolve() / ("outside-" + LEAK)
        outside.mkdir()
        cases = (
            (str(self.root), {"model": "m", "cwd": ".", "branch": "main"}),
            (str(self.root / "scripts" / "sub"), {"model": "m", "cwd": ".", "branch": "main"}),
            (str(worktree), {"model": "m", "cwd": "wt-example", "branch": "main"}),
            (str(self.root / ".claude" / "worktrees" / "has space"), {"model": "m", "branch": ""}),
            (str(outside), {"model": "m", "branch": ""}),
            ("scripts", {"model": "m", "branch": ""}),
            (None, {"model": "m", "branch": ""}),
            (7, {"model": "m", "branch": ""}),
        )
        for cwd, _ in cases:
            self.assertEqual(self.run_feed(self.payload("SessionStart", "x", model="m", cwd=cwd, effort=None)).returncode, 0, cwd)
        records = self.records()
        self.assertEqual([entry["meta"] for entry in records], [expected for _, expected in cases])
        self.assertEqual(list(records[0]["meta"]), ["model", "cwd", "branch"])
        self.run_feed(self.payload("SessionStart", "x", model="m", cwd=str(self.root), effort={"level": "high"}))
        self.assertEqual(list(self.records()[-1]["meta"]), ["model", "cwd", "branch", "effort"])
        # git not found: PATH names an empty directory, so the branch is the empty string and the hook still exits 0
        empty_path = tempfile.TemporaryDirectory()
        self.addCleanup(empty_path.cleanup)
        env = {**GIT_ENV, "CLAUDE_PROJECT_DIR": str(self.root), "PATH": empty_path.name}
        result = subprocess.run([sys.executable, str(EVENT_FEED)], input=json.dumps(self.payload("SessionStart", "x", cwd=str(self.root), effort=None)),
                                cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.records()[-1]["meta"], {"model": "x", "cwd": ".", "branch": ""})
        # no other event carries cwd or branch, whatever cwd the payload names
        for event in ("PreToolUse", "Stop", "SubagentStart", "UserPromptSubmit"):
            self.run_feed(self.payload(event, "x", cwd=str(self.root)))
        for entry in self.records()[-4:]:
            self.assertNotIn("cwd", entry["meta"], entry["event"])
            self.assertNotIn("branch", entry["meta"], entry["event"])
        self.assertNotIn(LEAK, self.feed_text())
        self.assertNotIn(str(self.root), self.feed_text())

    def test_model_is_never_null_on_a_dispatch_record(self) -> None:
        cases = {
            "override": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "explorer", "model": "model-from-call-override", "prompt": "p"}), "model-from-call-override"),
            "agent-file-pin": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "explorer", "prompt": "p"}), "model-pinned-in-agent-file"),
            "session-model": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "unpinned", "prompt": "p"}, model="model-named-by-session"), "model-named-by-session"),
            "inherited": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "unpinned", "prompt": "p"}), "inherited"),
            "unknown-type": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "../explorer", "prompt": "p"}), "inherited"),
            "empty-override": (self.payload("PreToolUse", "x", "Agent", tool_input={"subagent_type": "explorer", "model": "", "prompt": "p"}), "model-pinned-in-agent-file"),
            "subagent-start": (self.payload("SubagentStart", "x", agent_type="explorer"), "model-pinned-in-agent-file"),
            "subagent-stop-unpinned": (self.payload("SubagentStop", "x", agent_type="unpinned"), "inherited"),
            "subagent-stop-no-type": (self.payload("SubagentStop", "x", agent_type=None), "inherited"),
            "post-tool-use": (self.payload("PostToolUse", "x", "Agent", tool_input={"subagent_type": "explorer", "prompt": "p"}), "model-pinned-in-agent-file"),
            "failure": (self.payload("PostToolUseFailure", "x", "Agent", tool_input={"subagent_type": "explorer", "prompt": "p"}), "model-pinned-in-agent-file"),
            "override-wins": (self.payload("PostToolUse", "x", "Agent"), "x"),
        }
        for label, (body, _) in cases.items():
            self.assertEqual(self.run_feed(body).returncode, 0, label)
        records = self.records()
        self.assertEqual(len(records), len(cases))
        for (label, (_, expected)), entry in zip(cases.items(), records):
            with self.subTest(label=label):
                self.assertIsInstance(entry["meta"].get("model"), str)
                self.assertTrue(entry["meta"]["model"])
                self.assertEqual(entry["meta"]["model"], expected)

    def test_effort_is_written_only_from_the_closed_set(self) -> None:
        """Correction record of 2026-10-10 to Decision 0019 point 1: meta.effort from the payload's effort.level, on
        any admitted event, only when the level is one of the closed set; any other value is dropped, never clipped."""
        levels = ("low", "medium", "high", "xhigh", "max")
        events = ("SessionStart", "PreToolUse", "PostToolUse", "SubagentStart", "Stop")
        for level, event in zip(levels, events):
            self.run_feed(self.payload(event, "x", "Bash", effort={"level": level}))
        dropped = ({"level": "High"}, {"level": "ultra"}, {"level": "high "}, {"level": ""}, {"level": None},
                   {"level": 3}, {"level": ["high"]}, {"level": {"high": True}}, {}, "high", ["high"], None,
                   {"level": LEAK}, {"high": "high"})
        for value in dropped:
            self.assertEqual(self.run_feed(self.payload("PreToolUse", "x", "Read", effort=value)).returncode, 0, value)
        self.run_feed(self.payload("Stop", "x", effort=None) | {"effort": {"level": "high"}, "hook_event_name": "Notification"})
        records = self.records()
        self.assertEqual(len(records), len(levels) + len(dropped) + 1)
        self.assertEqual([entry["meta"].get("effort") for entry in records[:len(levels)]], list(levels))
        for entry in records[len(levels):]:
            self.assertNotIn("effort", entry["meta"])
        self.assertEqual(records[-1]["meta"], {"unparsed": True})  # an event outside the nine copies nothing
        self.assertNotIn(LEAK, self.feed_text())
        spec = importlib.util.spec_from_file_location("event_feed", EVENT_FEED)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.EFFORT_LEVELS, frozenset(levels))

    def test_unparsed_payload_produces_one_record_without_content(self) -> None:
        for raw in ("{not json", json.dumps([LEAK]), json.dumps("x"), ""):
            result = self.run_feed(raw)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""), raw)
        unknown = self.run_feed({"hook_event_name": "Notification", "session_id": "s", "message": LEAK})
        self.assertEqual(unknown.returncode, 0)
        records = self.records()
        self.assertEqual(len(records), 5)
        for entry in records:
            self.assertEqual(list(entry), RECORD_KEYS)
            self.assertEqual(entry["meta"], {"unparsed": True})
            self.assertNotIn(LEAK, json.dumps(entry))
        self.assertEqual(records[4]["session"], "s")

    def test_hook_fails_open_when_the_feed_cannot_be_written(self) -> None:
        (self.root / "logs").write_text("a file where the directory should be\n", encoding="utf-8")
        result = self.run_feed(self.payload("Stop", "x"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("event feed skipped", result.stderr)

    def test_records_append_across_runs_and_the_feed_is_ignored_by_git(self) -> None:
        for _ in range(3):
            self.run_feed(self.payload("Stop", "x"))
        self.assertEqual(len(self.records()), 3)
        ignore = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("logs/", ignore)


@unittest.skipUnless(CONTEXT_GUARD.is_file(), "the context guard is PAES-only (Decision 0024)")
class ContextGuardTest(HookFixture):
    DENIED = ("Agent", "Task", "Edit", "Write", "MultiEdit", "NotebookEdit")

    def transcript(self, *usages: dict, extra: str = "") -> Path:
        path = self.root / "transcript.jsonl"
        lines = [json.dumps({"type": "user", "message": {"content": "hello"}})]
        for usage in usages:
            lines.append(json.dumps({"type": "assistant", "message": {"usage": usage}}))
            lines.append(json.dumps({"type": "user", "message": {"content": "tool result"}}))
        path.write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")
        return path

    def window(self, total: int) -> Path:
        return self.transcript({"input_tokens": 10, "cache_read_input_tokens": total - 1010, "cache_creation_input_tokens": 1000})

    def guard(self, transcript: Path | None, tool: str, tool_input: dict | None = None,
              cwd: Path | None = None, extra: dict | None = None) -> subprocess.CompletedProcess[str]:
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input or {}, **(extra or {})}
        if transcript is not None:
            payload["transcript_path"] = str(transcript)
        if cwd is not None:
            payload["cwd"] = str(cwd)
        return run_hook(CONTEXT_GUARD, self.root, json.dumps(payload))

    def decision(self, result: subprocess.CompletedProcess[str]) -> dict:
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        return output

    @staticmethod
    def input_for(tool: str, target: str) -> dict:
        return {"notebook_path": target} if tool == "NotebookEdit" else {"file_path": target, "content": "x"}

    def test_sum_is_taken_from_the_last_assistant_usage_and_below_warn_prints_nothing(self) -> None:
        early = {"input_tokens": 350_000, "cache_read_input_tokens": 50_000, "cache_creation_input_tokens": 1}
        last = {"input_tokens": 3, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 19_000, "output_tokens": 999_999}
        result = self.guard(self.transcript(early, last), "Write", {"file_path": "README.md"})
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        last["cache_creation_input_tokens"] = 20_000  # 120,003: now above the warning, and the figure is the last sum
        output = self.decision(self.guard(self.transcript(early, last), "Read", {"file_path": "README.md"}))
        self.assertIn("120,003 tokens", output["additionalContext"])

    def test_top_level_usage_is_accepted(self) -> None:
        path = self.root / "transcript.jsonl"
        path.write_text(json.dumps({"type": "assistant", "usage": {"input_tokens": 320_000}}) + "\n", encoding="utf-8")
        self.assertIn("320,000 tokens", self.decision(self.guard(path, "Bash"))["additionalContext"])

    def test_above_warn_returns_additional_context_with_the_figure(self) -> None:
        for tool in self.DENIED + ("Bash", "Read"):
            with self.subTest(tool=tool):
                output = self.decision(self.guard(self.window(130_500), tool, self.input_for(tool, "src/app.py")))
                self.assertNotIn("permissionDecision", output)
                self.assertIn("context guard: 130,500 tokens in the window, above 120,000", output["additionalContext"])
                self.assertIn("Decision 0024", output["additionalContext"])
                self.assertIn("Decision 0032", output["additionalContext"])

    def test_the_old_figures_pass_and_just_below_hard_only_warns(self) -> None:
        # Decision 0032: the control room's former figures of Decision 0027 are gone; 119,999 is quiet, 139,999 only warns.
        for total in (110_000, 119_999):
            with self.subTest(total=total):
                result = self.guard(self.window(total), "Write", {"file_path": "src/app.py"})
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        output = self.decision(self.guard(self.window(139_999), "Write", {"file_path": "src/app.py"}))
        self.assertNotIn("permissionDecision", output)
        self.assertIn("139,999 tokens in the window, above 120,000", output["additionalContext"])

    def test_above_hard_denies_write_and_spawn_tools_only(self) -> None:
        transcript = self.window(410_000)
        for tool in self.DENIED:
            with self.subTest(tool=tool):
                output = self.decision(self.guard(transcript, tool, self.input_for(tool, "src/app.py")))
                self.assertEqual(output["permissionDecision"], "deny")
                self.assertIn("410,000 tokens in the window, above 140,000", output["permissionDecisionReason"])
                self.assertIn("python3 scripts/push_increment.py", output["permissionDecisionReason"])
                self.assertIn("Decision 0032", output["permissionDecisionReason"])
        for tool, tool_input in (("Bash", {"command": "python3 scripts/verify_repository.py"}), ("Read", {"file_path": "src/app.py"})):
            with self.subTest(tool=tool):
                output = self.decision(self.guard(transcript, tool, tool_input))
                self.assertNotIn("permissionDecision", output)
                self.assertIn("410,000 tokens", output["additionalContext"])

    def test_above_hard_the_handoff_agents_md_and_a_brief_stay_writable_and_agent_does_not(self) -> None:
        transcript = self.window(450_000)
        for relative in ("HANDOFF.md", "docs/SESSION_HANDOFF_2026-10-07_X.md", "AGENTS.md", "tasks/x.json"):
            for target in (relative, str(self.root / relative)):
                for tool in ("Write", "Edit", "MultiEdit"):
                    with self.subTest(target=target, tool=tool):
                        output = self.decision(self.guard(transcript, tool, {"file_path": target}))
                        self.assertNotIn("permissionDecision", output)
                        self.assertIn("450,000 tokens", output["additionalContext"])
        for target in ("docs/SESSION_HANDOFF_X.txt", "docs/old/SESSION_HANDOFF_X.md", "tasks/sub/x.json", "sub/AGENTS.md",
                       "../AGENTS.md", "/elsewhere/AGENTS.md", "tasks/x.json.bak", "docs/HANDOFF.md", "sub/HANDOFF.md",
                       "HANDOFF.md.bak", "../HANDOFF.md"):
            with self.subTest(target=target):
                self.assertEqual(self.decision(self.guard(transcript, "Write", {"file_path": target}))["permissionDecision"], "deny")
        agent = self.decision(self.guard(transcript, "Agent", {"file_path": "AGENTS.md", "prompt": "x"}))
        self.assertEqual(agent["permissionDecision"], "deny")

    def test_a_symbolic_link_named_like_an_exempt_file_is_judged_by_its_target(self) -> None:
        transcript = self.window(410_000)
        (self.root / "tasks").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "scripts/x.py").write_text("x = 1\n", encoding="utf-8")
        outside = Path(self._tmp.name + "-outside.md")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        outside.write_text("outside\n", encoding="utf-8")
        (self.root / "tasks/brief.json").symlink_to(self.root / "scripts/x.py")
        (self.root / "docs/SESSION_HANDOFF_link.md").symlink_to(outside)
        for target in ("tasks/brief.json", str(self.root / "tasks/brief.json"),
                       "docs/SESSION_HANDOFF_link.md", str(self.root / "docs/SESSION_HANDOFF_link.md")):
            with self.subTest(target=target):
                self.assertEqual(self.decision(self.guard(transcript, "Write", {"file_path": target}))["permissionDecision"], "deny")
        (self.root / "tasks/real.json").write_text("{}\n", encoding="utf-8")
        for target in ("tasks/real.json", "docs/SESSION_HANDOFF_new.md"):
            with self.subTest(target=target):
                self.assertNotIn("permissionDecision", self.decision(self.guard(transcript, "Edit", {"file_path": target})))

    def test_handoff_md_is_exempt_whether_absent_or_present_and_a_link_is_judged_by_its_target(self) -> None:
        # PAES-098 (Decision 0049 point 2): the current hand-off HANDOFF.md at the checkout root stays writable above
        # the hard figure, both when it does not exist yet and when it does; a symbolic link of that name is not.
        transcript = self.window(410_000)
        self.assertFalse((self.root / "HANDOFF.md").exists())
        for target in ("HANDOFF.md", str(self.root / "HANDOFF.md")):
            with self.subTest(target=target, state="missing"):
                self.assertNotIn("permissionDecision", self.decision(self.guard(transcript, "Write", {"file_path": target})))
        (self.root / "HANDOFF.md").write_text("# Hand-off\n", encoding="utf-8")
        with self.subTest(state="present"):
            self.assertNotIn("permissionDecision", self.decision(self.guard(transcript, "Edit", {"file_path": "HANDOFF.md"})))
        (self.root / "HANDOFF.md").unlink()
        (self.root / "scripts/x.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "HANDOFF.md").symlink_to(self.root / "scripts/x.py")
        with self.subTest(state="link"):
            self.assertEqual(self.decision(self.guard(transcript, "Write", {"file_path": "HANDOFF.md"}))["permissionDecision"], "deny")

    def child(self, *parts: str) -> Path:
        checkout = self.root.joinpath(".claude", "worktrees", "slug", *parts)
        checkout.mkdir(parents=True)
        return checkout

    def test_a_child_checkout_has_the_same_figures_and_its_own_relay(self) -> None:
        # Decision 0032: a session whose cwd is under .claude/worktrees/ is a child; like the control room it warns at
        # 120,000 and denies at 140,000, and its deny reason names the child's relay. Below 120,000 it has the 110,000
        # nudge of Decision 0045 (test_a_worker_is_nudged_at_110000_and_the_control_room_is_not), so 109,999 is quiet.
        child = self.child()
        quiet = self.guard(self.window(109_999), "Write", {"file_path": "src/app.py"}, cwd=child)
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))
        warned = self.decision(self.guard(self.window(120_000), "Write", {"file_path": "src/app.py"}, cwd=child))
        self.assertNotIn("permissionDecision", warned)
        self.assertIn("120,000 tokens in the window, above 120,000 for a child session", warned["additionalContext"])
        allowed = self.decision(self.guard(self.window(139_999), "Write", {"file_path": "src/app.py"}, cwd=child))
        self.assertNotIn("permissionDecision", allowed)
        self.assertIn("139,999 tokens in the window, above 120,000 for a child session", allowed["additionalContext"])
        for tool in self.DENIED:
            with self.subTest(tool=tool):
                output = self.decision(self.guard(self.window(140_000), tool, self.input_for(tool, "src/app.py"), cwd=child))
                self.assertEqual(output["permissionDecision"], "deny")
                reason = output["permissionDecisionReason"]
                self.assertIn("140,000 tokens in the window, above 140,000 for a child session", reason)
                self.assertIn("start_session", reason)
                self.assertIn("never a fork", reason)
                self.assertIn("control room", reason)

    def test_the_control_room_has_the_same_figures_and_names_its_role(self) -> None:
        # Decision 0032: the control room no longer has figures of its own; 300,000 and 400,000 are retired.
        quiet = self.guard(self.window(119_999), "Write", {"file_path": "src/app.py"}, cwd=self.root)
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))
        warned = self.decision(self.guard(self.window(120_000), "Write", {"file_path": "src/app.py"}, cwd=self.root))
        self.assertNotIn("permissionDecision", warned)
        self.assertIn("above 120,000 for the control room", warned["additionalContext"])
        allowed = self.decision(self.guard(self.window(139_999), "Write", {"file_path": "src/app.py"}, cwd=self.root))
        self.assertNotIn("permissionDecision", allowed)
        denied = self.decision(self.guard(self.window(140_000), "Write", {"file_path": "src/app.py"}, cwd=self.root))
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("above 140,000 for the control room", denied["permissionDecisionReason"])
        self.assertIn("python3 scripts/push_increment.py", denied["permissionDecisionReason"])

    def test_a_worker_is_nudged_at_110000_and_the_control_room_is_not(self) -> None:
        # PAES-079 (Decision 0045 point 1): a child session and an Agent-tool subagent get additionalContext at or above
        # 110,000 and below 120,000; it denies nothing, and the control room stays quiet until 120,000.
        child = self.child()
        workers = {"a child session": ({"cwd": child}, "prepare the successor note docs/handoffs/SUCCESSOR_<slug>.md"),
                   "an Agent-tool subagent": ({"extra": {"agent_id": self.AGENT}}, "prepare to hand back")}
        for role, (where, instruction) in workers.items():
            for tool in self.DENIED + ("Bash", "Read"):
                with self.subTest(role=role, tool=tool):
                    quiet = self.guard(self.parent_and_subagent(109_999, 109_999), tool,
                                       self.input_for(tool, "src/app.py"), **where)
                    self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))
                    for total in (110_000, 119_999):
                        output = self.decision(self.guard(self.parent_and_subagent(total, total), tool,
                                                          self.input_for(tool, "src/app.py"), **where))
                        self.assertNotIn("permissionDecision", output)
                        context = output["additionalContext"]
                        self.assertIn(f"context guard: {total:,} tokens in the window, above 110,000 for {role}", context)
                        self.assertIn(instruction, context)
                        self.assertIn("Decision 0045", context)
                    warned = self.decision(self.guard(self.parent_and_subagent(120_000, 120_000), tool,
                                                      self.input_for(tool, "src/app.py"), **where))
                    self.assertIn(f"above 120,000 for {role}", warned["additionalContext"])
                    self.assertNotIn("Decision 0045", warned["additionalContext"])
        for total in (110_000, 119_999):
            for cwd in (self.root, None):
                with self.subTest(control=cwd, total=total):
                    quiet = self.guard(self.window(total), "Write", {"file_path": "src/app.py"}, cwd=cwd)
                    self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))

    def test_the_role_is_read_from_whole_path_components(self) -> None:
        transcript = self.window(160_000)
        for parts in ((), ("sub", "dir")):  # .claude/worktrees in the middle of a deeper cwd is still a child
            with self.subTest(child=parts):
                cwd = self.child(*parts) if parts else self.root / ".claude/worktrees/slug"
                cwd.mkdir(parents=True, exist_ok=True)
                reason = self.decision(self.guard(transcript, "Write", {"file_path": "x.py"}, cwd=cwd))["permissionDecisionReason"]
                self.assertIn("for a child session", reason)
        for relative in (".claude/worktrees", "x.claude/worktrees/slug", ".claude/worktrees-old/slug", "claude/worktrees/slug"):
            with self.subTest(control=relative):
                cwd = self.root / relative
                cwd.mkdir(parents=True, exist_ok=True)
                reason = self.decision(self.guard(transcript, "Write", {"file_path": "x.py"}, cwd=cwd))["permissionDecisionReason"]
                self.assertIn("for the control room", reason)
        for cwd in ("", "relative/.claude/worktrees/slug"):  # not an absolute path: the project directory decides
            with self.subTest(cwd=cwd):
                payload = {"tool_name": "Write", "tool_input": {"file_path": "x.py"}, "transcript_path": str(transcript), "cwd": cwd}
                result = run_hook(CONTEXT_GUARD, self.root, json.dumps(payload))
                self.assertIn("for the control room", self.decision(result)["permissionDecisionReason"])

    def test_a_child_at_its_hard_limit_writes_its_own_hand_off_and_brief(self) -> None:
        child = self.child()
        transcript = self.window(160_000)
        for relative in ("HANDOFF.md", "docs/SESSION_HANDOFF_2026-10-10_X.md", "AGENTS.md", "tasks/x.json"):
            for target in (relative, str(child / relative)):
                with self.subTest(target=target):
                    self.assertNotIn("permissionDecision", self.decision(self.guard(transcript, "Write", {"file_path": target}, cwd=child)))
        for target in (str(child / "src/app.py"), str(self.root / "src/app.py")):
            with self.subTest(target=target):
                self.assertEqual(self.decision(self.guard(transcript, "Write", {"file_path": target}, cwd=child))["permissionDecision"], "deny")

    def test_a_child_cwd_at_its_hard_limit_writes_the_hand_off_under_the_primary_checkout(self) -> None:
        # PAES-042: a session classed as a child from its cwd still writes its hand-off, AGENTS.md or a brief to main.
        child = self.child("sub")
        transcript = self.window(140_544)
        for relative in ("HANDOFF.md", "docs/handoffs/x.md", "docs/SESSION_HANDOFF_2026-10-28_X.md", "AGENTS.md", "tasks/x.json"):
            for tool in ("Write", "Edit"):
                with self.subTest(target=relative, tool=tool):
                    output = self.decision(self.guard(transcript, tool, {"file_path": str(self.root / relative)}, cwd=child))
                    self.assertNotIn("permissionDecision", output)
                    self.assertIn("140,544 tokens", output["additionalContext"])

    def test_a_non_exempt_path_under_either_checkout_is_still_denied_from_a_child_cwd(self) -> None:
        child = self.child()
        transcript = self.window(140_000)
        outside = Path(self._tmp.name + "-outside-root.md")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        outside.write_text("outside\n", encoding="utf-8")
        (self.root / "docs/handoffs").mkdir(parents=True)
        (self.root / "docs/handoffs/link.md").symlink_to(outside)
        (self.root / "tasks").mkdir()
        (self.root / "tasks/brief.json").symlink_to(self.root / "scripts/pilot_core.py")
        for checkout in (self.root, child):
            for relative in ("src/app.py", "docs/handoffs/sub/x.md", "docs/handoffs/x.txt", "sub/AGENTS.md", "tasks/sub/x.json"):
                with self.subTest(checkout=checkout, target=relative):
                    output = self.decision(self.guard(transcript, "Write", {"file_path": str(checkout / relative)}, cwd=child))
                    self.assertEqual(output["permissionDecision"], "deny")
                    self.assertIn("for a child session", output["permissionDecisionReason"])
        for target in (str(self.root / "docs/handoffs/link.md"), str(self.root / "tasks/brief.json"),
                       "../AGENTS.md", "../../../../AGENTS.md", str(self.root.parent / "AGENTS.md")):
            with self.subTest(target=target):
                self.assertEqual(self.decision(self.guard(transcript, "Write", {"file_path": target}, cwd=child))["permissionDecision"], "deny")

    def test_a_child_above_its_hard_limit_writes_its_successor_note_and_nothing_else(self) -> None:
        # PAES-079 (WP11 P1): policies/child-session.md rule 3 fixes the successor note at
        # docs/handoffs/SUCCESSOR_<slug>.md in the child's worktree; in session 230 a note written elsewhere was denied.
        child = self.child()
        for total in (140_000, 152_000):
            transcript = self.window(total)
            for target in ("docs/handoffs/SUCCESSOR_paes-079.md", str(child / "docs/handoffs/SUCCESSOR_paes-079.md")):
                for tool in ("Write", "Edit"):
                    with self.subTest(total=total, target=target, tool=tool):
                        output = self.decision(self.guard(transcript, tool, {"file_path": target, "content": "x"}, cwd=child))
                        self.assertNotIn("permissionDecision", output)
                        self.assertIn(f"{total:,} tokens in the window, above 120,000 for a child session",
                                      output["additionalContext"])
            for target in ("src/app.py", "docs/SUCCESSOR_paes-079.md", "docs/handoffs/SUCCESSOR_paes-079.txt",
                           "docs/handoffs/sub/SUCCESSOR_paes-079.md", str(child / "scripts/hooks/context_guard.py")):
                with self.subTest(total=total, target=target):
                    output = self.decision(self.guard(transcript, "Write", {"file_path": target, "content": "x"}, cwd=child))
                    self.assertEqual(output["permissionDecision"], "deny")
                    self.assertIn(f"{total:,} tokens in the window, above 140,000 for a child session",
                                  output["permissionDecisionReason"])

    def assert_fails_open(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertTrue(lines[0].startswith("context guard:"))
        self.assertNotIn(MARKER, result.stderr)

    def test_fails_open_with_one_stderr_line(self) -> None:
        cases = {
            "missing transcript_path": self.guard(None, "Write", {"file_path": MARKER}),
            "nonexistent file": self.guard(self.root / "absent.jsonl", "Write", {"file_path": MARKER}),
        }
        cases["malformed line"] = self.guard(self.transcript({"input_tokens": 450_000}, extra=MARKER + " {not json\n"),
                                             "Write", {"file_path": MARKER})
        no_usage = self.root / "no-usage.jsonl"
        no_usage.write_text(json.dumps({"type": "assistant", "message": {"content": MARKER}}) + "\n", encoding="utf-8")
        cases["no usage"] = self.guard(no_usage, "Write", {"file_path": MARKER})
        cases["malformed stdin"] = run_hook(CONTEXT_GUARD, self.root, "{" + MARKER)
        cases["stdin not an object"] = run_hook(CONTEXT_GUARD, self.root, json.dumps([MARKER]))
        for name, result in cases.items():
            with self.subTest(case=name):
                self.assert_fails_open(result)

    # PAES-038: an Agent-tool subagent's payload carries agent_id and the parent's transcript_path; the guard reads
    # <transcript_path minus .jsonl>/subagents/agent-<agent_id>.jsonl, the ids on disk being 17 lowercase hex characters.
    AGENT = "a1b2c3d4e5f607189"

    @staticmethod
    def write_window(path: Path, total: int) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        usage = {"input_tokens": 10, "cache_read_input_tokens": total - 1010, "cache_creation_input_tokens": 1000}
        path.write_text(json.dumps({"type": "user", "message": {"content": "hello"}}) + "\n"
                        + json.dumps({"type": "assistant", "message": {"usage": usage}}) + "\n", encoding="utf-8")
        return path

    def parent_and_subagent(self, parent_total: int, subagent_total: int | None) -> Path:
        parent = self.write_window(self.root / "projects/session.jsonl", parent_total)
        if subagent_total is not None:
            self.write_window(self.root / f"projects/session/subagents/agent-{self.AGENT}.jsonl", subagent_total)
        return parent

    def test_a_payload_with_agent_id_measures_the_subagent_transcript_with_the_subagent_relay(self) -> None:
        quiet = self.guard(self.parent_and_subagent(450_000, 10_000), "Write", {"file_path": "x.py"}, extra={"agent_id": self.AGENT})
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))  # the parent's 450,000 is not read
        parent = self.parent_and_subagent(20_000, 130_500)
        warned = self.decision(self.guard(parent, "Write", {"file_path": "x.py"}, extra={"agent_id": self.AGENT}))
        self.assertNotIn("permissionDecision", warned)
        self.assertIn("130,500 tokens in the window, above 120,000 for an Agent-tool subagent", warned["additionalContext"])
        self.assertIn("hand back", warned["additionalContext"])
        self.assertIn("no hand-off file", warned["additionalContext"])
        parent = self.parent_and_subagent(20_000, 150_000)
        for cwd in (None, self.child()):  # the subagent role wins over a worktree cwd
            for tool in self.DENIED:
                with self.subTest(cwd=cwd, tool=tool):
                    output = self.decision(self.guard(parent, tool, self.input_for(tool, "src/app.py"), cwd=cwd,
                                                      extra={"agent_id": self.AGENT}))
                    self.assertEqual(output["permissionDecision"], "deny")
                    reason = output["permissionDecisionReason"]
                    self.assertIn("150,000 tokens in the window, above 140,000 for an Agent-tool subagent", reason)
                    self.assertIn("hand back to the session that spawned you", reason)
                    self.assertIn("no hand-off file", reason)
                    self.assertNotIn("start_session", reason)
                    self.assertNotIn("push_increment", reason)

    def test_without_agent_id_a_worktree_child_reads_transcript_path_with_the_child_relay(self) -> None:
        parent = self.parent_and_subagent(150_000, 10_000)  # a subagent file beside it is not read without agent_id
        child = self.child()
        for extra in ({}, {"agent_id": None}):
            with self.subTest(extra=extra):
                reason = self.decision(self.guard(parent, "Write", {"file_path": "x.py"}, cwd=child, extra=extra))["permissionDecisionReason"]
                self.assertIn("150,000 tokens in the window, above 140,000 for a child session", reason)
                self.assertIn("start_session", reason)
                reason = self.decision(self.guard(parent, "Write", {"file_path": "x.py"}, cwd=self.root, extra=extra))["permissionDecisionReason"]
                self.assertIn("150,000 tokens in the window, above 140,000 for the control room", reason)
                self.assertIn("python3 scripts/push_increment.py", reason)

    # PAES-050 (Decision 0041): an agent payload whose transcript cannot be measured denies every DENIED_TOOLS member
    # through the JSON output, naming the cause class only; Bash, the read tools and an exempt write are allowed with one
    # stderr line. The root payload keeps fail-open (test_fails_open_with_one_stderr_line above).
    ALL_DENIED = DENIED + ("Workflow",)

    def assert_denies_unmeasured(self, transcript: Path | None, agent_id: object, cause: str,
                                 cwd: Path | None = None) -> None:
        for tool in self.ALL_DENIED:
            with self.subTest(tool=tool, agent_id=agent_id):
                output = self.decision(self.guard(transcript, tool, self.input_for(tool, MARKER), cwd=cwd,
                                                  extra={"agent_id": agent_id}))
                self.assertEqual(output["permissionDecision"], "deny")
                reason = output["permissionDecisionReason"]
                self.assertTrue(reason.startswith("context guard: "), reason)
                self.assertIn("cannot be measured, " + cause, reason)
                self.assertIn("Decision 0041", reason)
                self.assertNotIn("tokens in the window", reason)  # nothing was measured, so no figure is given
                for value in (MARKER, str(self.root), self._tmp.name, "agent-"):
                    self.assertNotIn(value, reason)
                if isinstance(agent_id, str) and len(agent_id) > 2:
                    self.assertNotIn(agent_id, reason)

    def assert_allows_unmeasured(self, transcript: Path | None, agent_id: object, cause: str) -> None:
        calls = [("Bash", {"command": "git status"}), ("Read", {"file_path": MARKER}), ("Grep", {"pattern": MARKER}),
                 ("Glob", {"pattern": "*.py"})]
        calls += [(tool, self.input_for(tool, target)) for tool in ("Write", "Edit")
                  for target in ("HANDOFF.md", "docs/handoffs/SESSION_HANDOFF_X.md", "AGENTS.md", "tasks/paes-x.json")]
        for tool, tool_input in calls:
            with self.subTest(tool=tool, tool_input=tool_input, agent_id=agent_id):
                result = self.guard(transcript, tool, tool_input, extra={"agent_id": agent_id})
                self.assert_fails_open(result)
                self.assertIn(cause, result.stderr)

    def test_a_missing_subagent_transcript_denies_the_write_and_spawn_tools(self) -> None:
        parent = self.parent_and_subagent(450_000, None)
        self.assert_denies_unmeasured(parent, self.AGENT, "no subagent transcript exists")
        self.assert_denies_unmeasured(parent, self.AGENT, "no subagent transcript exists", cwd=self.child())
        (parent.parent / "session/subagents").mkdir(parents=True)
        self.assert_denies_unmeasured(parent, self.AGENT, "no subagent transcript exists")
        self.assert_denies_unmeasured(None, self.AGENT, "the transcript_path is missing")

    def test_an_agent_id_that_is_not_lowercase_hex_denies_without_reading(self) -> None:
        parent = self.parent_and_subagent(450_000, 450_000)
        subagents = parent.parent / "session/subagents"
        for agent_id in (self.AGENT.upper(), "A1b2c3d4e5f607189"):  # a file under that exact name exists and is not read
            self.write_window(subagents / f"agent-{agent_id}.jsonl", 450_000)
        for agent_id in (self.AGENT.upper(), "A1b2c3d4e5f607189", "", "a1b2-c3d4", "g1b2c3d4e5f607189", "../../agent-x",
                         "../" + self.AGENT, self.AGENT + "\n", "a" * 65, 17, ["a1"], {"id": self.AGENT}, True):
            self.assert_denies_unmeasured(parent, agent_id, "the agent_id is not lowercase hex")

    def test_a_subagent_path_outside_the_parent_directory_denies_without_reading(self) -> None:
        outside = Path(self._tmp.name + "-outside")
        self.addCleanup(shutil.rmtree, outside, True)
        self.write_window(outside / f"agent-{self.AGENT}.jsonl", 450_000)
        parent = self.parent_and_subagent(20_000, None)
        subagents = parent.parent / "session/subagents"
        subagents.parent.mkdir(parents=True)
        subagents.symlink_to(outside)  # a linked directory that leaves the parent's directory
        self.assert_denies_unmeasured(parent, self.AGENT, "a subagent path lies outside the parent's directory")
        subagents.unlink()
        subagents.mkdir()
        (subagents / f"agent-{self.AGENT}.jsonl").symlink_to(outside / f"agent-{self.AGENT}.jsonl")  # a linked file
        self.assert_denies_unmeasured(parent, self.AGENT, "a subagent path lies outside the parent's directory")
        not_jsonl = self.write_window(self.root / "projects/session.txt", 20_000)
        self.assert_denies_unmeasured(not_jsonl, self.AGENT, "the transcript_path does not end in .jsonl")
        (subagents / f"agent-{self.AGENT}.jsonl").unlink()  # a linked file that stays inside the directory is measured
        (subagents / f"agent-{self.AGENT}.jsonl").symlink_to(self.write_window(parent.parent / "inside.jsonl", 150_000))
        reason = self.decision(self.guard(parent, "Write", {"file_path": "x.py"}, extra={"agent_id": self.AGENT}))
        self.assertIn("150,000 tokens in the window, above 140,000 for an Agent-tool subagent", reason["permissionDecisionReason"])

    def test_an_unreadable_subagent_transcript_denies_the_write_and_spawn_tools(self) -> None:
        parent = self.parent_and_subagent(20_000, None)
        subagent = parent.parent / f"session/subagents/agent-{self.AGENT}.jsonl"
        subagent.parent.mkdir(parents=True)
        subagent.write_text(MARKER + " {not json\n", encoding="utf-8")
        self.assert_denies_unmeasured(parent, self.AGENT, "the subagent transcript is unreadable")
        subagent.write_bytes(b"\xff\xfe" + MARKER.encode() + b"\n")  # not UTF-8
        self.assert_denies_unmeasured(parent, self.AGENT, "the subagent transcript is unreadable")
        subagent.unlink()
        subagent.mkdir()  # a directory under the transcript's name exists and cannot be read as a file
        self.assert_denies_unmeasured(parent, self.AGENT, "the subagent transcript is unreadable")

    def test_a_subagent_transcript_without_a_usage_entry_denies_the_write_and_spawn_tools(self) -> None:
        parent = self.parent_and_subagent(450_000, None)
        subagent = parent.parent / f"session/subagents/agent-{self.AGENT}.jsonl"
        subagent.parent.mkdir(parents=True)
        subagent.write_text(json.dumps({"type": "assistant", "message": {"content": MARKER}}) + "\n"
                            + json.dumps({"type": "user", "usage": {"input_tokens": 450_000}}) + "\n", encoding="utf-8")
        self.assert_denies_unmeasured(parent, self.AGENT, "the subagent transcript has no usage entry")

    def test_an_unmeasured_agent_payload_allows_bash_the_read_tools_and_the_exempt_writes(self) -> None:
        parent = self.parent_and_subagent(450_000, None)
        self.assert_allows_unmeasured(parent, self.AGENT, "no subagent transcript exists")
        self.assert_allows_unmeasured(None, self.AGENT, "the transcript_path is missing")
        for agent_id in (self.AGENT.upper(), "../" + self.AGENT, 17):
            self.assert_allows_unmeasured(parent, agent_id, "the agent_id is not lowercase hex")
        subagent = parent.parent / f"session/subagents/agent-{self.AGENT}.jsonl"
        subagent.parent.mkdir(parents=True)
        subagent.write_text(json.dumps({"type": "assistant", "message": {"content": MARKER}}) + "\n", encoding="utf-8")
        self.assert_allows_unmeasured(parent, self.AGENT, "the subagent transcript has no usage entry")
        subagent.write_text(MARKER + " {not json\n", encoding="utf-8")
        self.assert_allows_unmeasured(parent, self.AGENT, "the subagent transcript is unreadable")
        result = self.guard(parent, "Write", {"file_path": "docs/handoffs/../../" + MARKER + ".md"}, extra={"agent_id": self.AGENT})
        self.assertEqual(self.decision(result)["permissionDecision"], "deny")  # an escaping target is not exempt

    def test_an_unmeasured_agent_payload_with_a_malformed_tool_name_is_allowed(self) -> None:
        parent = self.parent_and_subagent(450_000, None)
        for value in (["Edit"], {"name": "Edit"}, None):
            with self.subTest(tool_name=value):
                result = self.guard(parent, "Edit", {"file_path": MARKER}, extra={"agent_id": self.AGENT, "tool_name": value})
                self.assert_fails_open(result)
                self.assertIn("no subagent transcript exists", result.stderr)
        payload = {"hook_event_name": "PreToolUse", "tool_input": {"file_path": MARKER}, "agent_id": self.AGENT,
                   "transcript_path": str(parent)}
        with self.subTest(tool_name="missing"):
            result = run_hook(CONTEXT_GUARD, self.root, json.dumps(payload))
            self.assert_fails_open(result)
            self.assertIn("no subagent transcript exists", result.stderr)
        root = self.guard(parent, "Edit", {"file_path": MARKER}, extra={"tool_name": ["Edit"]})
        self.assertEqual((root.returncode, root.stdout), (0, ""))  # the root payload keeps its fail-open path

if __name__ == "__main__":
    unittest.main()
