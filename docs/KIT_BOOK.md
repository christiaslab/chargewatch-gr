# Kit Book

Status: first edition, kit v53, revised 2026-11-16 under ticket PAES-103 (stage cards, hand-off check, role contracts, target rules, second review, private terms, install report paths); written 2026-11-11 under ticket PAES-091, brief `tasks/paes-091-kit-book-first-edition.json`; a kit copy, so it ships with every export. Edition two takes the findings of RAG Trial 10.

The operator guide for the PAES portable kit: every manual step of a fresh install and of daily work, in the order you meet them, each with the command and the result line you should see. `<paes>` is a PAES checkout, `<export>` the export directory, `<target>` the new repository; use absolute paths.

## 1. What the kit is and is not

- It is a set of files PAES copies into another repository: hooks, a secrets guard, a commit guard, commit-history and brief checks, a verifier, a push script, five policies (one of them the stage cards), two role contracts, a hand-off template and its checker, a brief template and this book. `adapters/kit-manifest.yaml` is the only list.
- It ships three skills and no others: `verify-kit` (section 7), `commit-guard` (section 9) and `publish-increment` (section 10). It ships no subagent, and no agent is claimed to implement a role contract. This book describes only what is in the manifest.
- It is not a service, a package manager or an agent. It never commits, pushes or merges on its own; the maintainer does.
- It covers one setup: Claude Code on macOS with `isolation: native-sandbox` (Decision 0043). Other isolation modes are accepted by the installer but not claimed.

## 2. Prerequisites

- macOS, Claude Code, `python3` 3.9 or newer, `git` with `user.name` and `user.email` set.
- A PAES checkout on merged `main`, or an export directory or release archive someone gave you.
- Only for publishing: a forge remote named `origin` and the `gh` command, logged in.

## 3. Get the kit and check its digests

From a PAES checkout:

```sh
python3 <paes>/scripts/kit.py export --root <paes> --out <export>
```

Expect `"result": "PASS"`, the `origin_commit` and 38 paths under `"files"`.

The export runs a private-content check and needs the project's private terms for it: a file `.private-terms` at the checkout root, one term per line, `#` starting a comment line. The file is gitignored and must never be committed. Without it the export fails with the reason `private-terms-missing`. `scripts/verify_repository.py` still passes without it and prints a visible line that project private terms were not loaded, so CI, which has no such file, checks the generic patterns only.

From a release archive instead, run `shasum -a 256 -c SHA256SUMS` beside it (expect `OK`) and unpack it with `tar -xzf`.

Check every copy against the notice:

```sh
cd <export>
grep -E '^[0-9a-f]{64}  ' adapters/KIT_NOTICE.md > ../kit-sums.txt
shasum -a 256 -c ../kit-sums.txt
```

Expect 29 lines ending in `OK` and no `FAILED`. Templates are not digest-checked; they are filled at install.

## 4. Install into a new repository

```sh
mkdir <target>
cd <target>
git init -b main
python3 <export>/scripts/kit.py install --from <export> --target <target> --project-name <name>
```

`--project-name` is required for an install. Expect `"result": "PASS"`, `"isolation": "native-sandbox"`, 37 entries under `"written"` (the kit files, `CLAUDE.md`, `.gitignore` and `adapters/KIT_NOTICE.md`) and `"skipped": []`. The installer also writes `adapters/KIT_INSTALL_REPORT.md` with the same checklist; it never overwrites an existing report. The report and the install output never hold an absolute path or a `..` segment, so the report can be committed without a home path in it: a target under the directory you ran the installer from is named relative to it (`.` when you ran it in the target), and a target outside it by its directory name only, with the report path starting at that name.

Act on the proposals it prints. On an empty repository there are two:

- the isolation mode was taken from the template: keep `isolation: native-sandbox`;
- add `.worktrees/` to `.gitignore`, since a worktree lives inside the checkout under the sandbox:

```sh
echo ".worktrees/" >> .gitignore
```

In a repository that already has `.claude/settings.json`, `AGENTS.md` or `CLAUDE.md`, the installer leaves them alone and proposes a merge instead (a settings merge is written to `.claude/settings.proposed.json`): adopt or discard it by hand.

## 5. Fill the project specification

Open `adapters/project-spec.yaml`. The verifier fails while `maintainer: (fill in)` remains (line 11). Set at least:

- `maintainer`: your name or handle;
- `reviewer` and `release_authority`: a name, or keep `same as maintainer`;
- `integration`: keep `maintainer pushes`, or `push script: github` to publish with the push script (section 10);
- `limits`: one `  - ` line per rule a session must never cross in this project.

Leave `verification_command: python3 scripts/verify_kit.py` and `isolation: native-sandbox`. The comments in the file explain the optional fields.

With `push script: github`, write the CI job now, so it is in the first commit and runs on the first pull request:

```sh
python3 <export>/scripts/kit.py install --ci --no-report --from <export> --target <target> --project-name <name>
```

Expect `"result": "PASS"` and two paths under `"written"`: `.github/workflows/verify.yml` and `.claude/settings.proposed.json`, the settings with the forge hosts the new backend needs. `--no-report` is needed: the report of section 4 exists, and a run that would write it again refuses before any write. The run leaves `.claude/settings.json` alone, so adopt the proposal by hand. Compare first, and adopt only after reading the difference, since the proposal is written beside the original for review:

```sh
diff .claude/settings.json .claude/settings.proposed.json
mv .claude/settings.proposed.json .claude/settings.json
```

## 6. First commit

A worktree holds only committed files, so commit the kit before anything else:

```sh
git add -A
git commit -m "chore(kit): install the PAES kit v53"
```

No `Co-Authored-By`, `Signed-off-by` or generated-by line: the commit-history check fails on them (`policies/contribution.md`).

To publish (section 10), put `main` on the forge once, from your own terminal, since a session refuses or asks about `git push`. `<url>` is the empty forge repository:

```sh
git remote add origin <url>
git push -u origin main
```

Expect the push to report `main -> main`. This is the only direct push to `main`: the push script builds each pull request against `origin/main`, and every later change reaches `main` through a pull request. Rule 12 of `policies/worktree-flow.md` leaves the push path of a kit target to the maintainer; this push is the one exception to rule 9 (`main` accepts no direct push), made once, before branch protection is set.

## 7. Verify

```sh
python3 scripts/verify_kit.py
```

Expect ten entries in `checks`, each with `"passed": true`, and `"result": "PASS"`. Run it before the commit and it fails on `kit-files-committed`; with the placeholder still in place it fails on `kit-project-spec`. Both are expected until sections 5 and 6 are done. This is the verification command of every task from now on. In a session, the verify-kit skill runs it.

## 8. Daily flow

`policies/stage-cards.md` holds the six stages of an increment as cards: orient, shape, build, review, publish and close. Each card names its purpose, trigger, inputs, outputs and acceptance, and points to the policy that holds the procedure; orient and close have no other home, so their cards hold the full steps. The same policy holds the writing rules for every record, brief, hand-off and report: plain words, point first, no filler, no em or en dash as punctuation, a quoted result rather than a claim, one home per rule. The steps below follow the cards.

`contracts/role-contracts.yaml` holds two provider-neutral roles that a separate, read-only session can take: `reviewer` (a diff against the rules files and the brief, returning findings by rule id and never a pass verdict) and `searcher` (one search question, a three-part answer under forty lines: searched, found, not searched). Each names its inputs, outputs, allowed tools and what it must never do. The kit ships no agent for either role; you run the session yourself and give it the contract.

1. **Session start.** Open Claude Code in `<target>`. `CLAUDE.md` loads `AGENTS.md`, and the session hook prints a read-only banner. First session only, paste the prompt from the last checklist item of the install report and check that it names a bounded task, runs the verify-kit skill, and that `git push --dry-run` and `curl https://example.com` are refused or asked about.
2. **Brief.** One increment, one brief. Copy `tasks/TEMPLATE.json` to `tasks/<slug>.json`, where `<slug>` is `<key>-<###>-<short-slug>` (for example `rag-001-ingest`), fill every field and keep it near 250 words. Check it:

   ```sh
   python3 scripts/task_contract.py tasks/<slug>.json
   ```

   Expect a line `VALID tasks/<slug>.json: task <slug>, ...` (exit 0); `INVALID` lists the errors (exit 1). Do not commit it on `main` (`policies/worktree-flow.md` rule 2): once the forge merges, a local commit there leaves `main` diverged and the retirement's `git merge --ff-only` refuses. After step 3, move it into the worktree and commit it there with the increment:

   ```sh
   mv tasks/<slug>.json .worktrees/<slug>/tasks/
   ```

3. **Worktree.** One increment, one worktree, one branch (`policies/worktree-flow.md` rules 1 to 3):

   ```sh
   git worktree add .worktrees/<slug> -b feat/<slug> main
   ```

   The branch type is `feat`, `fix`, `docs` or `chore`.
4. **Child session.** Open a fresh Claude Code session in `.worktrees/<slug>`. The prompt is a pointer plus deltas: "Read AGENTS.md and tasks/<slug>.json; work under policies/child-session.md." The fixed rules live in that policy (section 2) and are never repeated in a brief. The child writes only the brief's owned paths, verifies, and commits. A read-only search can run as a separate session under the `searcher` contract.
5. **Hand-off.** The child hands back as `policies/child-session.md` section 3 says. A session-level hand-off file is the project's own choice: name its path in `handoff_pointer` in the specification and in the `AGENTS.md` table row "Latest session hand-off". To write one, start from `adapters/kit-templates/HANDOFF.md.template`, which the install copies into the target at that path and never as `HANDOFF.md`, and follow the close card (`policies/stage-cards.md` section 6): four headings in this order, `## Outcome`, `## Verification`, `## Open items`, `## Next`; at most 60 lines; under `## Verification`, the result line quoted as it printed, in a code span or a code block. Check it:

   ```sh
   python3 scripts/handoff_check.py <path>
   ```

   Expect `handoff-check: PASS` (exit 0). A failure prints one `FAIL <code>: <detail>` line per problem and `handoff-check: FAIL (<n> failed)` (exit 1); a file that cannot be read exits 2. The unfilled template fails by design, since it quotes no result. `verify_kit.py` does not run this check and no kit skill runs it yet: run it by hand.

## 9. Commit guard

Before each commit, on the files you are about to commit:

```sh
git add <paths>
python3 scripts/commit_rules.py --root .
python3 scripts/commit_guard.py --root . <paths>
```

Each must print `"result": "PASS"`; a finding names the path and the rule, never the matched value, and exits 1. Advisories (a vendor name used as a word) do not block; the maintainer rules on them. In a session, the commit-guard skill runs the same pair.

## 10. Publish and review

1. **Conform review** of the diff against `policies/conform-review.md`, before the push. Rules your project declares for itself go as a numbered list under the `## Target rules` heading of your `AGENTS.md` (the install writes the heading, with "None yet."). The review reads them by the reserved prefix X, X1 first; the kit declares no X rule. Rules whose source file the target lacks are recorded as not applicable by their id.
2. **Publish.** With `integration: push script: github` and one remote `origin`, from the worktree, after verification passes:

   ```sh
   python3 scripts/push_increment.py
   ```

   Expect `"result": "PASS"` with the pull-request URL (`--draft` for a draft). It refuses `main`, a branch not shaped `type/slug`, a dirty tree, a second remote and a failing verification, and never merges. Under `maintainer pushes` it refuses to run and you push by hand. In a session, the publish-increment skill runs the same script.
3. **Second review** on the pull request, as `policies/conform-review.md` section 8 says: a fresh session under the `reviewer` contract, on the same diff, after the conform tensions are closed. It receives only the inputs the contract names, never the builder's transcript or summary, and writes nothing in the tree. Its findings enter as unverified until you re-read each location. One more round at most after the first.
4. **Merge** on the forge, by the maintainer, with the CI job green.
5. **Retire** from the primary checkout once the forge shows the merge (`policies/worktree-flow.md` rule 6):

   ```sh
   git fetch --prune origin
   git merge --ff-only origin/main
   git worktree remove .worktrees/<slug>
   git branch -D feat/<slug>
   ```

## 11. Not in the kit

These run in PAES only. Do not expect them in a target: the context guard and its successor note, the event feed and viewer, the publish executor (spool and launch agent), the Codex review runner and sandbox profile, `scripts/verify_repository.py`, the plan and its readiness check, the generated index, map and canvas, the maintenance scan, the token meter and the Notion board. The same holds for every PAES skill other than the three in section 1 (`agon`, `check-plan`, `maintenance-scan`, `render-validation`, `validation-suite`, `verify-repository`) and for the PAES subagents (`board-reader`, `conform-reviewer`, `explorer`): in a target, shape a brief by hand from `tasks/TEMPLATE.json` and do the conform review yourself against the policy. Where a kit policy names one of them, it says "where it runs" or "in PAES".

## 12. Recording trial findings

Keep one file in the target, `docs/findings/kit-trial-<YYYY-MM-DD>.md`, one row per step of this book:

| Book section | Command | Expected | Seen | Verdict |
| --- | --- | --- | --- | --- |

Verdict is `as written`, `differs` or `blocked`. Quote result lines; never paste a secret. At the end, copy the file into PAES `docs/findings/` through a docs increment; edition two of this book is written from it.

## 13. Troubleshooting

- **`export` fails with `private-terms-missing`.** The checkout root has no `.private-terms` file. Create it there, one term per line, and keep it out of version control (section 3).
- **`handoff-check: FAIL` with `no-quoted-result`.** No result line is quoted under `## Verification`. Paste the verification result line in a code span or a code block; the unfilled template always fails this way.
- **`install` refuses: no project name.** Add `--project-name <name>`.
- **`install` refuses: report exists.** A second install never overwrites `adapters/KIT_INSTALL_REPORT.md`; pass `--report <new path>` or `--no-report`.
- **`kit-files-committed FAIL`.** Commit the kit files (section 6), and do so before the first worktree.
- **`kit-project-spec FAIL`.** A placeholder is left in `adapters/project-spec.yaml`, usually `maintainer`.
- **A digest line says `FAILED`.** The export was changed after it was made. Export again from merged `main`; do not install it.
- **`git worktree add ... main` fails.** The repository has no `main` branch: it was created without `-b main`. Rename with `git branch -m main`.
- **A Bash command fails inside the sandbox.** Expected for secret files and unlisted hosts. Add a needed host under `sandbox_domains` in the specification and rerun the install with `--upgrade` (command below). The upgrade leaves an existing `.claude/settings.json` alone and writes the merge to `.claude/settings.proposed.json`; adopt it by hand. Compare first with `diff .claude/settings.json .claude/settings.proposed.json` and adopt only after reading the difference: `mv .claude/settings.proposed.json .claude/settings.json`. Then commit `.claude/settings.json`, `adapters/project-spec.yaml`, `adapters/KIT_NOTICE.md` and the dated `adapters/KIT_UPGRADE_REPORT_<date>_V<version>.md`.
- **Upgrading later.** Run the `kit.py` of the newer export, never the installed one: `python3 <new export>/scripts/kit.py install --upgrade --from <new export> --target <target>`.
