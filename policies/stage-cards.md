# Stage cards policy

Status: added 2026-11-16 under ticket PAES-103; documented guidance, except where a card names a check, which the check enforces

Provenance: written in this repository's own words from the owner's rulings on stage procedures and the writing rules.

An increment passes through six stages: orient, shape, build, review, publish and close. Each card below states the purpose, the trigger, the inputs, the outputs and the acceptance of one stage. Where another kit policy already holds the procedure, the card points to it and adds nothing. Orient and close have no other home, so their cards hold the full text. Where the adapter provides one, a wrapper skill runs a card; the card stays the procedure and the wrapper adds only how to run it in that environment.

## 1. Orient

- **Purpose.** Start a session from the recorded state, not from memory.
- **Trigger.** The opening of any session, before any brief is shaped or any file is written.
- **Inputs.** `AGENTS.md`, its pointer to the current hand-off, the hand-off itself and `adapters/project-spec.yaml`.
- **Procedure.**
  1. Read `AGENTS.md` and follow its pointer to the current hand-off.
  2. Run the verification command that `adapters/project-spec.yaml` names and quote its result line.
  3. Read the hand-off's open items and next step. Where it names a brief, read the brief.
  4. State in one line what this session will do. When the hand-off and the request disagree, ask before acting.
- **Outputs.** The quoted verification result and the one-line statement of the session's work.
- **Acceptance.** The verification result is quoted, not summarised. A failing result is reported before any other work starts. Nothing is written in this stage.

## 2. Shape

- **Purpose.** Turn an idea or a request into one bounded brief.
- **Trigger.** Work that has no brief yet, or a brief that no longer fits its work.
- **Inputs.** The request, the hand-off, [contracts/task-contract.yaml](../contracts/task-contract.yaml) and [tasks/TEMPLATE.json](../tasks/TEMPLATE.json).
- **Procedure.** The fields and their meaning are in the task contract. The brief and the prompt that hands it over follow [child-session](child-session.md) section 1.
- **Outputs.** A brief under `tasks/` that names its goal, its owned paths, what is out of scope and the commands that prove it done.
- **Acceptance.** `python3 scripts/task_contract.py <brief>` prints `VALID` for the brief.

## 3. Build

- **Purpose.** Make the change the brief describes, and nothing else.
- **Trigger.** A valid brief.
- **Inputs.** The brief and the files it owns.
- **Procedure.** The worktree and branch follow [worktree-flow](worktree-flow.md) rules 1 to 3. The fixed rules of [child-session](child-session.md) section 2 apply: write scope, context, derived files. A read-only search may run as a separate session under the searcher contract in [contracts/role-contracts.yaml](../contracts/role-contracts.yaml).
- **Outputs.** The changed files, all inside the brief's owned paths, in the increment's own worktree and branch.
- **Acceptance.** Every written path is an owned path. Work that grows beyond the brief stops and reports, as the task contract says.

## 4. Review

- **Purpose.** Check the change against the rules and the brief before it is committed.
- **Trigger.** The build is complete in the worktree.
- **Inputs.** The diff, the brief and the rules files.
- **Procedure.** The conform review follows [conform-review](conform-review.md), and its second review runs as section 8 of that policy says, under the reviewer contract in [contracts/role-contracts.yaml](../contracts/role-contracts.yaml). The verification command of `adapters/project-spec.yaml` runs and its result is quoted. The `commit-guard` skill scans the staged snapshot. Commits follow [contribution](contribution.md).
- **Outputs.** The review record with its findings, the quoted verification result, a clean commit guard and the increment's commit.
- **Acceptance.** Every finding is fixed or ruled on in writing. The verification result passes. The commit guard reports no finding.

## 5. Publish

- **Purpose.** Put the increment in front of the maintainer for review and merge.
- **Trigger.** The review stage is accepted and the commit exists.
- **Inputs.** The committed increment branch.
- **Procedure.** The `publish-increment` skill pushes the branch and opens its review through the backend the project specification names. The remote rules of [worktree-flow](worktree-flow.md) apply. The agent never merges.
- **Outputs.** The pushed branch and its open review, reported with its link.
- **Acceptance.** The review is open and its checks run. The merge is the maintainer's.

## 6. Close

- **Purpose.** Leave the next session a short, checkable record of where the work stands.
- **Trigger.** The end of a session, and the merge of an increment.
- **Inputs.** The session's outcome, the last verification result, the open items and the state of every worktree and branch the session used.
- **Procedure.**
  1. After a merge, retire the worktree and the branch as [worktree-flow](worktree-flow.md) rule 6 says. Evidence is never removed with a worktree (rule 7).
  2. Write the hand-off at the path the `AGENTS.md` pointer names. It has these four headings, in this order: `## Outcome`, `## Verification`, `## Open items`, `## Next`.
  3. Under `## Verification`, quote the result line of the verification command as it printed, in a code span or a code block.
  4. Keep the hand-off at 60 lines or fewer. Detail that does not fit belongs in a brief or a record, not in the hand-off.
  5. Run `python3 scripts/handoff_check.py <path>` on the hand-off. It checks the headings, the line limit and the quoted result.
  6. A ruling or a requirement made in the session goes into a record or a brief when it is made, not only into the hand-off.
- **Outputs.** The hand-off at the pointer's path, and retired worktrees and branches for merged increments.
- **Acceptance.** The hand-off check passes. The hand-off names every open worktree and branch the session leaves behind.

## Writing rules

These rules apply to every record, brief, hand-off and report in the repository.

1. **Plain words.** Use the common word. Name the thing, the path or the command, not a category of it.
2. **Point first.** Lead with the outcome or the rule. Reasons and detail follow.
3. **No filler.** Leave out praise, hedges, restatements and closing summaries. A sentence that adds nothing is removed.
4. **No em or en dash as punctuation.** Use a full stop, a comma, a colon or brackets instead. A hyphen inside a word or a command stays.
5. **Claims are not evidence.** Quote the result line of a check rather than describing it. Name the file and line a statement rests on.
6. **One home per rule.** State a rule once, in the record that owns it, and point to it from elsewhere.

## Relationship to other records

The procedures this policy points to stay in [child-session](child-session.md), [worktree-flow](worktree-flow.md), [conform-review](conform-review.md) and [contribution](contribution.md). When a card and the policy it points to disagree, the policy wins and the card is corrected.
