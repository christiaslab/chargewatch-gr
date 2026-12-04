# Child session policy

Status: added 2026-10-12 under ticket PAES-001 (brief `tasks/paes-001-brief-and-naming-policy.json`), section 4 under ticket PAES-008 (owner rulings, session 65), rule 6 of section 4 generalised to control rooms on 2026-10-15 (owner ruling, session 83); the Roles section, the child relay and the completion path aligned on 2026-10-20 under ticket PAES-026 (owner ruling 2026-10-19, session 93; [the 2026-10-20 correction of Decision 0032](../docs/decisions/0032-correction-2026-10-20-child-chain-and-relay.md)); the close table of section 4 rule 3 gained the `PR` cell and the metric set on 2026-10-26 under ticket PAES-037 ([orchestration audit](../docs/audits/orchestration-audit-2026-10-26.md), plan item 1); section 5, the Master's cost, added on 2026-10-27 under ticket PAES-039 (the same audit, plan items 3 and 5), with rule 9 of section 2 (plan item 4); rule 3 of section 2 gained the fixed successor note path and its template on 2026-11-09 under ticket PAES-079 (WP11 P1); documented guidance, except the context figures, which the context guard enforces where it runs

Provenance: PAES session 61 ruling 2 (the brief is a short file, the prompt a pointer plus deltas, the fixed rules stated once) and session 62 rulings 2 and 3 (ticket naming, forward only); written in this repository's own words.

A child session runs one bounded increment that a starting session hands over. This policy states, once, the rules every child follows, so neither the brief nor the prompt repeats them.

## Roles

- **The Master** is the control room, in the strong tier. It shapes briefs, starts children, reviews, relays and archives. It writes no code.
- **A child** runs in the tier its project binds to its kind of work: standard by default, strong for guards, hooks and kit work. It builds one increment inside its brief's owned paths and runs the whole completion path: verification, the conform review, the second review lane when its quota allows (rule 7), then the push.
- **A child never** starts a session of any kind, never writes a control-room rule or a hand-off that moves the `AGENTS.md` pointer, and never archives.
- **Read-only subagents** sit below either and spawn nothing.

## 1. The hand-over

- **The brief** is `tasks/<ticket>.json`, made from [tasks/TEMPLATE.json](../tasks/TEMPLATE.json), valid under [contracts/task-contract.yaml](../contracts/task-contract.yaml) and about 250 words.
- **The prompt** is a pointer plus deltas: the brief's path, then only what the repository does not hold yet, such as a branch name, a figure to report or a ruling made in the starting session. It never restates this policy, the brief or `AGENTS.md`.
- **The ticket** is named as [worktree-flow](worktree-flow.md) rule 3 says.

## 2. Fixed rules

1. **Own worktree, fresh context.** The child works in its own worktree and branch with a fresh context, never a fork. Every child starts in its own worktree, never in the primary checkout (on 2026-10-12 the PAES-007 child ran in the primary checkout, switched its branch and shared files with the control room). It reads `AGENTS.md`, then the brief, and validates the brief with `python3 scripts/task_contract.py` before any write. Above the hard limit the context guard exempts hand-off, `AGENTS.md` and brief writes under the primary checkout as well as under the child worktree, so a session whose cwd lies in a child worktree can still write its hand-off to the primary checkout (PAES-042). The Master never enters a child worktree to push; the child pushes from its own context, otherwise the owner terminal (PAES-042).
2. **Write scope.** Only the brief's owned paths. Work that grows beyond them stops and reports.
3. **Context.** The child measures its context window at open and at close (with the host's usage tool, such as `get_usage`) and quotes both figures in the hand-back. It hands off at about 140,000 tokens. Where the context guard runs (PAES, Decision 0024 and Decision 0032), every session, a child under `.claude/worktrees/` included, is warned above 120,000 and denied the write and spawn tools above 140,000; on the warning it commits, writes its successor note and stops. The note has one fixed path, `docs/handoffs/SUCCESSOR_<slug>.md` in the child's own worktree, where `<slug>` is the ticket key and number (`SUCCESSOR_paes-079.md`); the guard keeps that path writable above 140,000 because it matches `docs/handoffs/*.md`, and a test proves it (in session 230 a hand-back written to another path was denied). The note is worktree-local and untracked: it is never staged or committed and never reaches `main`. It follows this template, at most 10 lines:

   ```text
   # Successor note: <ticket>
   State: branch <name> at <sha>; uncommitted <paths or none>; PR <number or none>; window <tokens>
   Done: <finished steps, one line each, with the proof>
   Pending, in order:
   1. <next step and its command>
   2. <the step after>
   Owner steps: <approvals, terminal commands, merges, or none>
   Evidence: <paths of test output, verify log, review rounds>
   ```

   The Master then starts a fresh child under itself, on the same branch and worktree, from that note; never a sub-session of the child and never a fork. The fresh child reads the note first and overwrites it at its own limit. The fresh child re-runs verification and the conform review before the push, so the final commits are always verified and reviewed, and the push script reuses an open pull request.
4. **Commits.** As [contribution](contribution.md) says: subject `type(scope): subject` of at most 72 characters, no attribution or generated-by lines.
5. **Derived files.** Where the project derives navigation from its files (in PAES the index, the project map and the canvas), the child regenerates it in the same pull request and its check passes.
6. **Verification.** The child runs the verification command of `adapters/project-spec.yaml` and quotes the result. A failing check is reported, never weakened. A change to a guard or scanner pattern keeps the previous expression as a literal baseline in its test module and asserts that the new one matches everything the old one did (hand-off 96, Learned PY).
7. **Review lanes.** The two lanes of [conform-review](conform-review.md) run in order: the conform review on the diff before the push, then the second lane of its section 8 on the pull request, as rule 9 says, when that lane's quota allows. The hand-back says which ran.
8. **Publish, never merge.** Where the project has a trusted publish executor (in PAES, Decision 0042 through `python3 scripts/request_publish.py --ticket <slug> --root <worktree>`), a request to it is the default, and the child reads the executor's result before it reports the increment published. The terminal fallback is `python3 scripts/push_increment.py`, which pushes the branch and opens the pull request ([worktree-flow](worktree-flow.md) rule 12): under a sandbox block it has no exclusion since kit v54, so a child's call fails closed, and the maintainer runs it from a terminal only on a head the maintainer reviewed, since it reruns verification outside the sandbox. The maintainer merges. A child that published before its limit leaves the pull request open, and the fresh child continues on the same branch.
9. **Second-lane rounds.** Every tension the conform review raised is closed, fixed or ruled on in writing, before the first round of the second review lane ([conform-review](conform-review.md) section 8) on a pull request. Each later round request carries the root-cause list of the round before it, so the reviewer checks causes and not only symptoms. The cap stays: one more round at most after the first, then what remains is parked as a follow-up, not patched in a loop (owner ruling of session 132).

## 3. The hand-back

The child's last message is at most 300 words. It leads with the pull request and the verification result, then gives the two context figures, the lanes that ran and anything left out, with the reason. Large findings go to a hand-off file or the shared notes folder, not into the message.

## 4. Closing the control room

When the control room nears its context limit, it closes so that no running child is lost or confused:

1. **Freeze.** On the context warning the control room starts no new child, except the fresh child that continues a child stopped at its own limit.
2. **Collect.** It messages each running child to commit and push, or to write a hand-off note, and checks the branches of idle children for unpushed work.
3. **Record.** The hand-off (at most 60 lines) carries an "Open sessions" table, one row per child: session name, ticket, branch, `PR`, and state (running, idle, pushed, merged). This table is the single source of truth for who is running. When no session is open, the section keeps its heading, holds no table, and its first line reads "None" or "None." (any case, other text only after the period and a space). `scripts/task_contract.py` falls back to branches when the heading is missing, when the section holds a table without ticket and state columns, or when it holds no table and its first line is not that marker. The `PR` column holds the pull request number alone, the one cell `scripts/token_meter.py` reads. For each pull request the hand-off also carries the metric set of the orchestration audit of 2026-10-26: tokens per PR (from the meter), review rounds per PR, findings per round by severity, wall time per round, and owner interventions per PR. PAES-029 and PAES-031 are historical baselines, not proof of optimization; an improvement counts only against comparable later runs with the same metric set.
4. **Hand over.** It pushes the hand-off, then starts a fresh control room with a pointer prompt to it, never a fork and never a chip session.
5. **Adopt.** The new control room reads the table and reaches running children by session name with `SendMessage`; it need not be their parent in the app. The hand-over does not stop any child.
6. **Clean up.** A session is archived once its work is complete: for a child, when its pull request has merged; for a control room, when its hand-off has merged and is the pointer on `main`. Whichever session finds it complete archives it, usually the next control room at its open, without asking, because archiving is reversible. Branches and worktrees are deleted only after the owner confirms each one in chat; the maintenance scan proposes them and deletes nothing (owner rulings 2026-10-04 and 2026-10-15). A branch with unpushed commits is never archived away. Archiving a control room archives its side sessions too, so first check `list_sessions` for its children, or archive each child by name once its pull request has merged.

## 5. The Master's cost

A session's tokens are close to its turns times its window, because every turn re-reads the whole context ([orchestration audit](../docs/audits/orchestration-audit-2026-10-26.md)). So the Master saves most by taking fewer turns and by keeping large material out of its own window.

1. **Open routine.** The Master opens with one `maintenance-scan` call and the verification command, then reads the hand-off that the `AGENTS.md` pointer names. Other state checks wait until a step needs them.
2. **Delegate or inspect.** Material above about 2,000 tokens, or a question that needs more than a handful of reads, goes to a read-only subagent with a short hand-back. Below that, one or two direct calls are cheaper than a subagent. This is guidance, not a restriction: the Master keeps direct inspection where the risk calls for it, and the count in rule 3 makes the choice visible (owner approval of 2026-10-26).
3. **Metrics line.** The Master's hand-off carries one line with its turns, its window at open and at close, and its raw reads: the number of its own reads of code, diffs or files above about 2,000 tokens.
4. **Docs carry.** Hand-offs and briefs that wait outside Git are carried to a docs branch at most two sessions apart, so the pointer on `main` never lags far behind and the navigation check stays green at open.
