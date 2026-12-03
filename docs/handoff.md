# Session hand-off

*Written 2026-12-03 at the end of the repository consolidation session. Pick up from a
laptop: step 1 needs a terminal with push rights, which a cloud session does not have.
Delete this file and reset the hand-off row in `AGENTS.md` once every item below is closed.*

## Done in this session

- Docs consolidated for public readers (#33); kit-trial installer reports removed (#35).
- Live dashboard of stale charge-point status per operator (#34, #36, #37), deployed on
  Streamlit Community Cloud at <https://chargewatch-gr.streamlit.app>, redeployed on every
  push to `main`. First live run: 36.1% of 10,223 charge points stale for over a day.
- Dependabot #31 (`opentelemetry-api` 1.45.2, fixes a medium DoS advisory) and #32
  (`setup-uv` 10.4.0) merged.
- Prepared, not applied: a consolidated history (branch `chore/history-consolidation`) and a
  dashboard redesign (branch `feat/dashboard-design`).

## Open items, in order

### 1. Replace `main` with the consolidated history

Branch `chore/history-consolidation` holds the same final tree as `main` in fewer commits.
The PAES kit install, its nine upgrades and their follow-up fixes become one commit
(`chore(kit): install the PAES guardrail kit, version 25`). The CODEOWNERS add/remove pair
is dropped. All other messages, authors (Claude and Dependabot included) and author dates
are kept. `python3 scripts/verify_kit.py` passes on it.

The maintainer runs these in a terminal. An assistant session cannot: the kit denies
`git push` to sessions, and the `protect-main` ruleset blocks force pushes.

1. GitHub → Settings → Rules → Rulesets → `protect-main` → **Disable**.
2. Check that the branch still matches `main`. The command must print nothing. If it
   prints a diff, `main` has moved: rebuild the branch first (see the appendix).
   ```bash
   git fetch origin && git diff origin/main origin/chore/history-consolidation
   ```
3. Back up the current `main` as a tag, then replace it:
   ```bash
   git push origin origin/main:refs/tags/backup/main-pre-rewrite-2026-12-03
   ```
   ```bash
   git push --force-with-lease=main:$(git rev-parse origin/main) origin origin/chore/history-consolidation:main
   ```
4. Re-enable `protect-main`. Delete the branch `chore/history-consolidation`.
5. Reset the local checkout: `git checkout main && git reset --hard origin/main`.
6. If the Streamlit app does not pick up the new `main`, use **Manage app → Reboot app**.

Rollback, with the ruleset disabled:
`git push --force origin backup/main-pre-rewrite-2026-12-03:main`.

### 2. Merge the dashboard redesign

Branch `feat/dashboard-design` is built on the consolidated history, so its pull request
can only be opened after item 1. Open it with "Compare & pull request" on GitHub or
`python3 scripts/push_increment.py` from the branch. Wait for green CI, merge, then check the
live app on a phone in light and dark mode. It brings:

- the national share as the headline figure;
- ranked bars with a national reference line;
- operators under 20 charge points kept out of the chart but listed in the table;
- theme-aware colour tokens;
- a `view.py` module with tests;
- the `setup-uv` 10.4.0 bump for `dashboard.yml`, which #32 missed.

### 3. Redeploy the logger with the security fix

The merged `opentelemetry-api` 1.45.2 reaches Cloud Run only on the next deploy:
`scripts/deploy.sh` (see the README, *Deployment*). Afterwards, confirm that the Dependabot
alert for `opentelemetry-api` shows as closed under Security → Dependabot.

### 4. Make CV claim 2 verifiable from the repository

If the dead-man test has been done (pause the `chargewatch-logger-dynamic` Scheduler job,
receive the alert email, resume, the incident closes), tick it and the other completed items
in `docs/specs/m1-logger.md` §11.

### 5. Close this hand-off

Delete this file. Set the `AGENTS.md` row *Latest session hand-off and open items* back to
`(none yet)` and `handoff_pointer` in `adapters/project-spec.yaml` back to `none`.

## Appendix: rebuild the consolidated history

Only needed if step 1.2 prints a diff, because something landed on `main` after this
hand-off. The rewrite is deterministic: it reproduces the same commits and appends the new
ones. In a scratch clone, on `main`, save the script below as `rewrite_history.py` outside
the clone, then run:

```bash
git config user.name "Panagiotis Christias" && git config user.email pa.christias@gmail.com
```
```bash
python3 ../rewrite_history.py && python3 scripts/verify_kit.py
```
```bash
git push --force origin HEAD:chore/history-consolidation
```

It exits non-zero unless the final tree equals the old `main`.

<details><summary><code>rewrite_history.py</code></summary>

```python
#!/usr/bin/env python3
"""Consolidate the PAES kit trials in chargewatch-gr history. Run on a clean checkout of main.

- The kit install (v7), its nine upgrades to v25, the verify-workflow pin, the Dependabot
  sign-off exemption (later returned to the kit) and the two kit cleanups become ONE commit,
  at the install's place and date.
- The CODEOWNERS add/update pair is dropped (the file was deleted again); the docs tidy that
  removed it is folded into the contributor-guide commit.
- Everything else is replayed as is: authors (Claude and Dependabot included), author dates
  and messages. The final tree must equal the old main's; the script checks.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

KIT_FOLD = [
    "9c5c009",
    "cfd0c34",
    "2004112",
    "180a0c2",
    "4aaeba0",
    "ea2699d",
    "ca91efc",
    "441be58",
    "f8647db",
    "8deb410",
    "5b74648",
    "b04d07b",
    "773adda",
]
KIT_MSG = (
    "chore(kit): install the PAES guardrail kit, version 25\n\n"
    "Claude Code hooks, secrets and commit guards, the commit-history check and the\n"
    "verify workflow. Upgrade history from version 7 is in adapters/KIT_NOTICE.md.\n"
)
DOCS_FOLD = ["cf07d91"]
DOCS_MSG = "docs: add contributor guide and issue and PR templates\n"
DROP = {"13a2c04", "df55ad4"}
FOLDED = set(KIT_FOLD) | set(DOCS_FOLD)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def full(short: str) -> str:
    return git("rev-parse", "--verify", short + "^{commit}").strip()


def amend_with(path: Path) -> str:
    return f'exec GIT_COMMITTER_DATE="$(git log -1 --format=%aI)" git commit --amend -q -F {path}'


def build_todo(msgdir: Path) -> str:
    folded = {full(s) for s in FOLDED}
    drop = {full(s) for s in DROP}
    kit_head, docs_head = full("460f29d"), full("dc526a3")
    lines: list[str] = []
    for sha in git("log", "--reverse", "--format=%H", "HEAD").split():
        if sha in folded:
            continue
        if sha in drop:
            lines.append(f"drop {sha}")
            continue
        lines.append(f"pick {sha}")
        if sha == kit_head:
            lines += [f"fixup {full(s)}" for s in KIT_FOLD]
            (msgdir / "kit.txt").write_text(KIT_MSG)
            lines.append(amend_with(msgdir / "kit.txt"))
        elif sha == docs_head:
            lines += [f"fixup {full(s)}" for s in DOCS_FOLD]
            (msgdir / "docs.txt").write_text(DOCS_MSG)
            lines.append(amend_with(msgdir / "docs.txt"))
    return "\n".join(lines) + "\n"


def main() -> int:
    if git("status", "--porcelain"):
        sys.exit("working tree is not clean")
    old_tree = git("rev-parse", "HEAD^{tree}").strip()
    msgdir = Path(tempfile.mkdtemp(prefix="cw-rewrite-"))
    todo = msgdir / "todo.txt"
    todo.write_text(build_todo(msgdir))
    env = {**os.environ, "GIT_SEQUENCE_EDITOR": f"cp {todo}"}
    subprocess.run(
        ["git", "rebase", "-q", "-i", "--root", "--committer-date-is-author-date"],
        check=True,
        env=env,
    )
    new_tree = git("rev-parse", "HEAD^{tree}").strip()
    if new_tree != old_tree:
        sys.exit(f"tree changed: {old_tree} -> {new_tree}")
    print(f"OK: tree unchanged ({new_tree}); {git('rev-list', '--count', 'HEAD').strip()} commits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

</details>
