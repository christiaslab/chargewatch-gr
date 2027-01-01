---
name: publish-increment
description: Make the current increment ready to publish and hand the maintainer the one command that pushes it and opens its review; a session never publishes and never merges. Triggers - "publish the increment", "push the branch", "open the pull request", after verification passes at the end of an increment.
---

# Publish increment (adapter wrapper)

This wrapper adds nothing to the rule. It says how an increment in chargewatch-gr is made ready, and who publishes it.

- Doctrine: `policies/worktree-flow.md`
- Script: `scripts/push_increment.py`

## How to run

```sh
python3 scripts/verify_kit.py
```

It must print `"result": "PASS"`. Then write the pull-request body below, stop, and hand the maintainer this command, with the full paths of the worktree and of the body and the full hash of the verified commit inside the quotes:

```sh
cd "WORKTREE" && test "$(git rev-parse HEAD)" = "COMMIT" && python3 scripts/push_increment.py --body-file "BODY"
```

**Only the maintainer runs it, in a terminal of their own.** It does nothing when the worktree has moved on from that commit. The project settings refuse a session every shell command with `push_increment` in its text, as they refuse `git push`. A refusal ends the attempt: no other command and no other session publishes in its place. The script refuses `main`, a dirty tree, a second remote and a failing verification, and never merges: the maintainer merges.

The refusal is an interim safeguard, and it is wide on purpose. It also stops harmless commands, such as a diff of the script's test file or a commit message that names the script: read such files with the file tools, and leave the name out of the message. It stops mistakes, not intent: a call that does not name the script gets past it. So can the name with a capital letter, which macOS takes for the same file: in manual mode such a call has to be approved, and what auto mode does with it is not known. Only a sign-in that cannot publish would close these gaps.

## Pull-request body

The body follows `.github/pull_request_template.md`: What, Notes for review, Verification. Before the push, copy the template outside the worktree, replace each comment with the increment's text and keep the checklist:

```sh
cp .github/pull_request_template.md "${TMPDIR:-/tmp}/pr-body.md"
```

The copy stays outside the worktree because an untracked file there makes the tree dirty, and the script refuses a dirty tree. Without `--body-file` the script sends only the commit subjects and the verification result.
