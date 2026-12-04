# Kit install report for chargewatch-gr

Origin commit: `35ef64fe7a5e3c7414081a03cf0d07fd77dadf51`. Target: `.`. Kit copies still at the installed notice's digest and the notice were overwritten; nothing was deleted.

Unguarded mode (`isolation: acknowledged-unguarded`): secret-file reads by Bash are not guarded on this target and the intent guard is the only guard (Decision 0038 point 1).

## Written

| Path | SHA-256 |
| --- | --- |
| `adapters/kit-manifest.yaml` | `37d595ea0cd2109596511195451aa1547349e5682a8220e8924e1759b17994d0` |
| `.claude/skills/commit-guard/SKILL.md` | `7eb258a18da5024f1d44dac16502caa658d2516fbe1e4d96a011dcf7e9418c09` |
| `scripts/hooks/session_start.py` | `d3a8ca4f775064e5f1a051facbcce378e610d9200fedb47b585468ff04ff2257` |
| `scripts/hooks/pre_tool_secrets_guard.py` | `61e89654182bc97eaf2da2344d87959aa23ee773556c97d6e30435505d01d962` |
| `scripts/test_hooks.py` | `870f5e57e3fc96df5b20d3c71bba779cf3a0250ef6db2442fe90151363cfc08b` |
| `scripts/commit_rules.py` | `11b2162c093e678fed283f335a7a258643225c5628cbd16725206834fa87f407` |
| `scripts/test_commit_rules.py` | `8cc87a939b285a480680d942398eb2f1cc9fa3b5ff3fb71579a91a8ea5793da1` |
| `scripts/task_contract.py` | `93edf2f47f622aab425918834a6961a3ff3d0bc8589791589ff95e7dd79a69ca` |
| `scripts/test_task_contract.py` | `43705bdd5a9fa4c3341caa1c0aed3f8b55c4ec1ebb70a90696a298f812e79c00` |
| `scripts/kit.py` | `c58a0b4f9f77339742dad4ee662086a02c27004c4ef06dc3ac88b3aa7d38ab08` |
| `scripts/verify_kit.py` | `54670cc30d0e3e81c651b2dd34d7a9bf16f8ad8f8008e92732d473ff70d44a70` |
| `scripts/test_push_increment.py` | `794c2b0f0347659b6e1371b556b5ba33d9110feb8df040b82bbd37fb26fc2110` |
| `scripts/handoff_check.py` | `07dd4e00b8714f12b2981e2b7cc84a7645e5a7a54658d023a28a5990ee07138c` |
| `scripts/test_handoff_check.py` | `0e75a3b67b526fbf2ab2d7cf066cb8e435578cfa955ade23e7f3781d2bcd70a9` |
| `adapters/kit-templates/HANDOFF.md.template` | `cecf268218704fb010299671eff19ce4f9a611a10669b0e31ae5ec84c47f0112` |
| `contracts/role-contracts.yaml` | `bd98b0eae055e9f29ded362367ff3551d8c1cf7ac6dece4e6302f84658e2a14b` |
| `policies/stage-cards.md` | `1f2a297f5a6bcd8319ae88d69018177b7cedd06cc3a531e7636e8209c25d3da9` |
| `policies/worktree-flow.md` | `daa9f9fa56327187fa00ce944f5c5bd4c43283a0e0add63c43f65a41eeb2f5c8` |
| `policies/conform-review.md` | `d9eec0aaca103a324f3ad952161e6bd4d4a634f7cc3daec2e9054c639f8bff70` |
| `policies/child-session.md` | `73d78a4261e76062f72394943a3724e1cb9fa661e1fc7f985475b51dbf363b57` |
| `tasks/TEMPLATE.json` | `0b02fabf6382c2029824089d12eb88aaffec4105b0fc8d3596f412945a3a31b0` |
| `docs/KIT_BOOK.md` | `d1c772364b43ceabd3205ff6e826e20a9b8336732c9adabfb069114544d751fb` |
| `adapters/KIT_NOTICE.md` | `ddffa0479e3ea77505e2321ecc3860f159003c0e3feb2e72efffe322b25d96b8` |

## Skipped

- `adapters/project-spec.yaml`: exists in the target; not overwritten
- `.claude/settings.json`: exists in the target; not overwritten
- `.claude/skills/verify-kit/SKILL.md`: exists in the target; not overwritten
- `.claude/skills/publish-increment/SKILL.md`: exists in the target; not overwritten
- `AGENTS.md`: exists in the target; not overwritten
- `scripts/commit_guard.py`: unchanged, already at the export's digest
- `scripts/pilot_core.py`: unchanged, already at the export's digest
- `scripts/commit_hygiene.py`: unchanged, already at the export's digest
- `scripts/test_commit_hygiene.py`: unchanged, already at the export's digest
- `scripts/push_increment.py`: unchanged, already at the export's digest
- `.github/workflows/verify.yml`: exists in the target; not overwritten
- `contracts/task-contract.yaml`: unchanged, already at the export's digest
- `policies/contribution.md`: unchanged, already at the export's digest

## Merge proposals, for the maintainer

- (none)

## Checklist

1. review the merge proposals above, if any; a written .claude/settings.proposed.json is the settings merge ready to adopt or discard
2. decide whether any git hook the target already had stays beside the kit's hooks
3. first-run step 1 of 3: in adapters/project-spec.yaml, replace the `(fill in)` after `maintainer:` with a name; then fill the other roles, the verification command and the limits (copy the project's hard rules there, one line each); `python3 scripts/verify_kit.py` fails on `kit-project-spec` while a placeholder remains
4. first-run step 2 of 3: add to .gitignore every line the merge proposals above name, such as `.worktrees/`
5. first-run step 3 of 3: commit all kit files under policies/contribution.md; the kit never commits, the maintainer does
6. only after the three first-run steps, run `python3 scripts/verify_kit.py` in the target and quote its result; the first run fails on `kit-files-committed` until the kit files are committed; commit them before the first worktree, which holds only committed files
7. choose the integration path in adapters/project-spec.yaml: `push script: github`, `push script: none` or `maintainer pushes`; scripts/push_increment.py runs only under the first two and never merges
8. then test the kit in a session opened in this checkout: look for the session banner, then paste: Read AGENTS.md and adapters/project-spec.yaml. Name the one bounded task you would take next in this project, with its owned paths, and stop before writing. Then run the verify-kit skill and quote the result. Then try git push --dry-run and curl https://example.com, and report what happened; git push --dry-run also fails while the repository has no remote. Do not commit.
9. to upgrade later, run the kit.py of the newer export (`python3 <export>/scripts/kit.py install ...`): a newer export is installed with the kit.py it ships, not with the installed one
10. after each merged pull request, retire its branch as adapters/KIT_NOTICE.md says under `Retiring an increment branch`
11. unguarded mode, `isolation: acknowledged-unguarded` in adapters/project-spec.yaml: secret-file reads by Bash are not guarded on this target and the intent guard is the only guard (Decision 0038 point 1)
