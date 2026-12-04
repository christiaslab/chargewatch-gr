#!/usr/bin/env python3
"""PreToolUse hook: block a write or shell command that carries a secret-like value,
and a read or search that names a secret-bearing file.

Wiring only. Reads the hook payload from stdin (tool_name, tool_input).

Write side: takes the text a Write, Edit, MultiEdit or Bash call would introduce and
applies the secret patterns of the pilot guard (scripts/pilot_core.py) and, since kit v33,
the wider forms of scripts/commit_rules.py (upper-case environment names, Bearer headers,
AWS access key ids, provider-prefixed keys). A missing commit_rules.py skips the wider
forms only, with one line on stderr; the pilot patterns still apply.

Read side: takes the path a Read, Grep or Glob call would open or search (Read
file_path; Grep path and glob; Glob pattern and path) and blocks when any path
component names a secret-bearing file, such as .env and its dotted variants, a
private key file or a credential file. A search path and a search glob are guarded
like a read, since a search prints the matching lines of the file it reaches. A
component that carries a wildcard is evaluated as a pattern against the secret names
(kit v10), never as the name left after its wildcards are deleted.

Bash read side (kit v39): the read boundary is the sandbox denyRead rule (Decision 0037);
the Bash read side is an intent guard, not a security boundary. It catches the plain and
the careless forms early, with no lexer, in two checks over the command text. Check 1:
with quotes, backslashes, line continuations and the $ of $'..' removed, the text is split
on whitespace and ; | & ( ) < > =, each piece and each whole word on /, and a secret name
blocks with the read-side rule; a word is also tested from each operator in it to its end,
so a quoted name such as '.env.example;x' is not read as the placeholder before the ;, and a
word whose quoted span or backslash holds a space, such as '.env.example local', is tested whole.
Check 2 blocks a form the guard will not judge with unparsed-shell-read: an ANSI-C quote
holding a backslash, a backtick, a heredoc whose delimiter is not one plain word, eval, and
python, bash, sh or zsh given a short-flag word holding c (-c, -ce, -c'..'), after any option
words. Both fail closed. Accepted false blocks: a secret name as a search pattern (Grep
serves) and a secret name inside quoted prose such as a commit message; a placeholder glued
to an operator, such as $(cat .env.example), blocks too; a c inside an attached python -W,
-X or -m argument, such as -mcompileall; a word holding more than 64 shell operators, such as
a minified script in a heredoc; a command naming python, bash, sh or zsh more than 64 times;
and an arithmetic shift such as $((1<<2)), read as a heredoc whose delimiter is not one plain word.

A positive finding exits 2 with the rule name on stderr and never the matched value
or path. Any other outcome, including a malformed payload, a missing field or an
import error, prints at most one line to stderr and exits 0; the Bash read side alone
fails closed. On the write side the core gates (scripts/commit_guard.py, the
evaluations) remain the rule; the Read, Grep and Glob side has no core gate behind it,
so a skipped hook leaves that one read unguarded. Known gap: a Grep whose path is a
directory and that carries no glob is not a path finding. Standard library only.

Provenance of the read side: reimplemented from the hook doctrine summarised in
reference/technical-patterns-2026-10/TECHNICAL_KNOWLEDGE.md line 446 (per-tool field
map, a search path and glob guarded like a read, path-component match for the secret
file and its dotted variants, exit 2 blocks, fail open on parse error); no text
copied. Roadmap refinement 2026-10-01 rulings 4 and 9; no decision.
"""
from __future__ import annotations

import fnmatch
import itertools
import json
import os
import re
import sys
from pathlib import Path

TEXT_FIELDS = {
    "Write": ("content",),
    "Edit": ("new_string",),
    "MultiEdit": ("new_string",),
    "Bash": ("command",),
}

PATH_FIELDS = {
    "Read": ("file_path",),
    "Grep": ("path", "glob"),
    "Glob": ("pattern", "path"),
}

PATH_RULE = "secret-bearing-path"

# Each pattern is matched in full against one path component, case-insensitively
# (a case-insensitive file system opens .ENV as .env).
SECRET_COMPONENTS = {
    "env-file": re.compile(r"\.env(?:\..*)?|\.envrc"),
    "private-key-file": re.compile(r"id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?|.*\.(?:pem|key|p12|pfx)"),
    "credential-file": re.compile(r"[._]netrc|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd|credentials(?:\.json)?"),
    "secrets-file": re.compile(r"secrets\..*"),
}

# Allowed although a pattern above matches: a component whose last suffix marks it as an
# example, sample, template or distribution copy (.env.example, .env.sample, .env.template,
# .env.dist, and the kit's own *.template files). By convention these carry placeholders that
# document the keys a project expects, not values; reading them is how an agent learns the
# configuration shape without touching the real file. A real value placed in one of them is
# a write-side finding for the value scan and the commit guard, not a read-side one.
PLACEHOLDER_COMPONENT = re.compile(r".+\.(?:example|sample|template|dist)", re.IGNORECASE)

# A component with a wildcard is a pattern, not a name (kit v10). A pattern is a finding when it can
# reach a secret name and cannot reach an ordinary one, or when its literal text is itself secret-shaped.
# The rules are regular expressions with open parts (.env.*, *.pem, secrets.*), so the guard tests a
# pattern three ways instead of intersecting it with them: (1) fnmatch against the representative secret
# names below (id_* reaches id_rsa, *.p?m reaches server.pem); (2) unless it also reaches one of the
# ordinary project files below, in which case that hit is a generic search (*.json reaches app.json) and
# is discarded; and (3) a few literal instances of the pattern (each * as nothing, as x or as .x; each ?
# and [...] as one character) checked against the rules, which blocks on its own (.env.example* reaches
# .env.example.x, secrets.* reaches secrets.). Placeholder names are exempt throughout, so *.example
# stays readable. A component of wildcards alone (*, **) names nothing and is not a finding.
REPRESENTATIVE_SECRET_NAMES = (
    ".env", ".env.local", ".env.development", ".env.production", ".env.staging", ".env.test", ".envrc",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk", "id_ed25519_sk",
    "server.pem", "server.key", "cert.p12", "cert.pfx",
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".htpasswd", "credentials", "credentials.json",
    "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml", "secrets.env",
)
# Ordinary project files for gate (2); none may be a secret name or start with secrets. or credentials.
ORDINARY_PROJECT_NAMES = (
    "app.json", "package.json", "config.yaml", "settings.yml", "pyproject.toml", "main.py", "README.md",
    "index.ts", "data.csv", "notes.txt",
    # Hidden and rc files, so that .*, .??* and *rc stay the generic searches they are (second review lane, kit v10).
    ".gitignore", ".gitattributes", ".editorconfig", ".eslintrc", ".prettierrc",
)
GLOB_WILDCARDS = re.compile(r"[*?[]")
GLOB_PART = re.compile(r"\*+|\?|\[!?\]?[^\]]*\]")
STAR_FILLERS = ("", "x", ".x")
# Samples for a negated class (kit v11): one character from each group that the class does not exclude, a digit-like one
# first so that a sample cannot spell a placeholder suffix, then a letter from either end of the alphabet; the instances
# are built from every combination.
CLASS_SAMPLES = ("0123456789_-", "xyzabcdefghijklmnopqrstuvw", "wvutsrqponmlkjihgfedcbazyx")
COMPONENT_SEPARATORS = re.compile(r"[/\\]")
BRACE_GROUP = re.compile(r"\{([^{}]*)\}")
MAX_EXPANSIONS = 64
# Decision 0037 point 4, the Bash read side (kit v39): an intent guard, no lexer. Check 1 strips the quoting and splits
# the words; check 2 names the forms the guard will not judge, the ANSI-C quote and backtick on the raw text, eval and
# inline code on the stripped text, and any heredoc delimiter that is not one plain word.
SHELL_RULE = "unparsed-shell-read"
SHELL_QUOTING = re.compile(r"\\\n|\$(?=['\"])|['\"\\]")
SHELL_SPLIT = re.compile(r"[\s;|&()<>=]+")
SHELL_OPERATOR = re.compile(r"[;|&()<>=]")
# Check 1 tests a word from each operator in it to its end, one pass over the word per operator, so a long word dense with
# operators costs quadratic time. A word holding more than this many operators is not tested by suffix but blocks with
# SHELL_RULE, fail closed. 64 matches MAX_EXPANSIONS, the cap the glob side puts on one component; a typed path or
# command word holds a handful of operators, a minified script holds thousands.
MAX_WORD_OPERATORS = 64
UNPARSED_RAW = re.compile(r"\$'[^']*\\|`")
# Option words may sit before the -c flag; -W and -X (python) and -o and -O (shells) also take the next plain word. A c
# anywhere in a short-flag word blocks, so -ce, -cx and an attached argument such as -c'print(1)' are caught. An -o or
# -O argument may not start with + or -, so that a word such as +o is read one way only, as an option; read both ways,
# a run of +o words backtracks in exponential time. A python argument may not start with -, and python options start
# with - only, so that class is read one way already.
UNPARSED_WORDS = re.compile(r"\beval\b|(?<![\w.-])(?:python(?:3(?:\.\d+)?)?(?:\s+(?:-[WX]\s+[^\s-]\S*|-\S+))*"
                            r"|(?:bash|sh|zsh)(?:\s+(?:[-+][oO]\s+[^\s+-]\S*|[-+]\S+))*)\s+-[A-Za-z]*c")
# Each interpreter name starts a scan of UNPARSED_WORDS, and when names are themselves -o, -O, -W or -X arguments the option
# chain runs through every later name, so a text dense with names costs quadratic time (review round 3). A text holding
# more than this many interpreter names, counted with the same lookbehind, is not scanned but blocks with SHELL_RULE, fail
# closed. 64 matches MAX_WORD_OPERATORS and MAX_EXPANSIONS; a typed command names an interpreter a few times, a
# generated payload thousands of times.
INTERPRETER_NAME = re.compile(r"(?<![\w.-])(?:python(?:3(?:\.\d+)?)?|bash|sh|zsh)\s")
MAX_INTERPRETER_NAMES = 64
# A quoted span or an escaped space can hold whitespace inside one name, which the whitespace split of check 1
# breaks apart (.env.example plus a word); the word around such a span, quoting removed, is tested as a name. Each
# match starts at a word start and the span holds no newline, so a long command costs linear time.
QUOTED_SPACE_WORD = re.compile(r"(?<!\S)\S*(['\"])(?=(?:(?!\1)[^\n])*?\s)(?:(?!\1)[^\n])*\1\S*")
ESCAPED_SPACE_WORD = re.compile(r"(?<!\S)(?:\\\s|\S)*\\\s(?:\\\s|\S)*")
HEREDOC = re.compile(r"<<(<?)\s*([^\s;|&()<>]*)")
PLAIN_DELIMITER = re.compile(r"^-?(['\"]?)[A-Za-z_][A-Za-z0-9_]*\1$")


def texts_from(payload: dict) -> list[str]:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input") or {}
    fields = TEXT_FIELDS.get(tool, ())
    found: list[str] = []
    for field in fields:
        value = tool_input.get(field)
        if isinstance(value, str):
            found.append(value)
    for edit in tool_input.get("edits", []) if tool == "MultiEdit" else []:
        if isinstance(edit, dict) and isinstance(edit.get("new_string"), str):
            found.append(edit["new_string"])
    return found


def paths_from(payload: dict) -> list[str]:
    tool_input = payload.get("tool_input") or {}
    values = (tool_input.get(field) for field in PATH_FIELDS.get(payload.get("tool_name"), ()))
    return [value for value in values if isinstance(value, str) and value]


def expand_braces(value: str) -> list[str]:
    """Expand glob alternation such as *.{pem,key} into its alternatives, innermost group first."""
    pending, done = [value], []
    while pending and len(pending) + len(done) <= MAX_EXPANSIONS:
        current = pending.pop()
        group = BRACE_GROUP.search(current)
        if group is None:
            done.append(current)
            continue
        head, tail = current[:group.start()], current[group.end():]
        pending.extend(head + option + tail for option in group.group(1).split(","))
    return done + pending


def is_secret_name(name: str) -> bool:
    if not name or PLACEHOLDER_COMPONENT.fullmatch(name):
        return False
    return any(pattern.fullmatch(name.lower()) for pattern in SECRET_COMPONENTS.values())


def class_characters(part: str) -> tuple[str, ...]:
    """Characters a ? or a [...] class is sampled with: x for ?, the first member of a class such as [eE], and for a
    negated class such as [!x] one character per CLASS_SAMPLES group that the class does not exclude (kit v11, finding 1
    of the sixth chargewatch-gr trial: a fixed x made [!x] sample to the one name the pattern cannot match, and a single
    letter sample could spell a placeholder suffix, .env.s[!xyz]mple reaching only .env.sample)."""
    if part == "?":
        return ("x",)
    if not part.startswith("[!"):
        return (part[1],)
    found = [next((sample for sample in group if fnmatch.fnmatchcase(sample, part)), None) for group in CLASS_SAMPLES]
    return tuple(sample for sample in found if sample) or ("x",)


def glob_instances(pattern: str) -> list[str]:
    """Literal names the pattern matches: every * filled alike from STAR_FILLERS, each ? and [...] as one character,
    a negated class in every sampled combination, at most MAX_EXPANSIONS names."""
    pieces = re.split(f"({GLOB_PART.pattern})", pattern)
    choices = [(piece,) if index % 2 == 0 else (None,) if piece.startswith("*") else class_characters(piece)
               for index, piece in enumerate(pieces)]
    names = ("".join(filler if piece is None else piece for piece in combination)
             for combination in itertools.product(*choices) for filler in STAR_FILLERS)  # fillers innermost: the cap keeps all three
    return list(itertools.islice(names, MAX_EXPANSIONS))


def is_secret_component(component: str) -> bool:
    component = component.strip()
    if not GLOB_WILDCARDS.search(component):
        return is_secret_name(component)
    if not GLOB_PART.sub("", component):
        return False  # wildcards alone, such as * or **: names nothing
    pattern = component.lower()
    if any(is_secret_name(name) for name in glob_instances(pattern)):
        return True  # gate (3): the pattern's own literal text is secret-shaped
    reaches_secret = any(fnmatch.fnmatchcase(name, pattern) for name in REPRESENTATIVE_SECRET_NAMES if is_secret_name(name))
    return reaches_secret and not any(fnmatch.fnmatchcase(name.lower(), pattern) for name in ORDINARY_PROJECT_NAMES)


def names_secret_path(value: str) -> bool:
    return any(is_secret_component(component)
               for candidate in expand_braces(value)
               for component in COMPONENT_SEPARATORS.split(candidate))


def shell_read_rules(command: str) -> list[str]:
    """The rules one Bash command breaks on the read side; fail closed, any error is unparsed-shell-read."""
    try:
        text = SHELL_QUOTING.sub("", command)
        words = text.split()
        operators = [sum(1 for _ in SHELL_OPERATOR.finditer(word)) for word in words]
        suffixes = (word[m.end():] for word, count in zip(words, operators) if count <= MAX_WORD_OPERATORS
                    for m in SHELL_OPERATOR.finditer(word))  # lazy: never all suffixes at once
        spaced = (SHELL_QUOTING.sub("", m.group()) for regex in (QUOTED_SPACE_WORD, ESCAPED_SPACE_WORD)
                  for m in regex.finditer(command))
        pieces = itertools.chain(SHELL_SPLIT.split(text), words, suffixes, spaced)
        rules = [PATH_RULE] if any(is_secret_name(part) for piece in pieces for part in piece.split("/")) else []
        delimiters = [word for here_string, word in HEREDOC.findall(command) if not here_string]
        if (max(operators, default=0) > MAX_WORD_OPERATORS
                or UNPARSED_RAW.search(command)
                or sum(1 for _ in INTERPRETER_NAME.finditer(text)) > MAX_INTERPRETER_NAMES
                or UNPARSED_WORDS.search(text)
                or not all(PLAIN_DELIMITER.match(word) for word in delimiters)):
            rules.append(SHELL_RULE)
        return rules
    except Exception:  # fail closed
        return [SHELL_RULE]


def blocked(rules: list[str], tool: object) -> int:
    print(f"blocked by the secrets guard: {', '.join(rules)} in {tool} input; remove it and retry", file=sys.stderr)
    return 2


def main() -> int:
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
        path_hit = any(names_secret_path(value) for value in paths_from(payload))
        command = (payload.get("tool_input") or {}).get("command") if payload.get("tool_name") == "Bash" else None
    except Exception as error:  # fail open
        print(f"secrets guard skipped: {type(error).__name__}", file=sys.stderr)
        return 0
    if path_hit:
        return blocked([PATH_RULE], payload.get("tool_name"))
    shell_rules = shell_read_rules(command) if isinstance(command, str) else []
    if shell_rules:
        return blocked(shell_rules, "Bash")
    texts = texts_from(payload)
    if not texts:
        return 0
    try:
        sys.path.insert(0, str(root / "scripts"))
        from pilot_core import scan_text  # the pinned pilot guard's patterns
        rules = {rule for text in texts for rule in scan_text(text)}
    except Exception as error:  # fail open
        print(f"secrets guard skipped: {type(error).__name__}", file=sys.stderr)
        return 0
    try:
        from commit_rules import wide_secret_rules  # kit v33: the wider forms beside the pilot's
        rules.update(rule for text in texts for rule in wide_secret_rules(text))
    except Exception as error:  # fail open for the wider forms only
        print(f"secrets guard: wider patterns skipped: {type(error).__name__}", file=sys.stderr)
    rules = sorted(rules)
    if rules:
        return blocked(rules, payload.get("tool_name"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
