---
name: milestone-retro
description: Run a post-milestone retrospective and codebase consolidation pass to review mistakes, prune redundant tests and noisy comments, check architecture boundaries, and tighten public docs. Triggers - "milestone retro", "run retro", "consolidation pass", "clean up after milestone", after merging a milestone or arc.
---

# Milestone retrospective and consolidation

Structured post-milestone review to keep the codebase lean, remove accumulated noise, and capture engineering lessons before starting the next milestone.

- Doctrine: `AGENTS.md`
- Script: `scripts/verify_kit.py`

## How to run

```sh
python3 scripts/verify_kit.py
python3 tools/pr_secret_scan.py --all
```

Both commands must print `"result": "PASS"`. Also run the workspace test and lint checks (`uv run --frozen --no-sync ruff check`, `uv run --frozen --no-sync ruff format --check`, `uv run --frozen --no-sync pytest`, `uv run --frozen --project dashboard pytest dashboard/tests`).

## Consolidation pass (read-only first)

Review commits and files changed since the previous milestone (`git log --oneline -n 20`) across five lenses before proposing edits:

1. **Retrospective:** What surprised us, broke in CI/dev, or caused friction? Record technical lessons in gitignored `LEARNINGS.md` and any reusable workflow observations in `private/` (never in public docs).
2. **Test signal-to-noise:** Flag redundant, overlapping, or overly mocked tests that add maintenance noise without protecting a distinct invariant or data rule. Keep every real-fixture data-rule test intact.
3. **Code and comment hygiene:** Flag redundant comments that merely restate code, dead helpers, duplicated schemas, or unnecessary indirection. Prefer clear names and small cohesive modules over prose comments.
4. **Architecture boundaries:** Verify module boundaries remain clean (`src/chargewatch/logger/` isolated, `raw/` immutable, clear Bronze/Quarantine/Silver seams) and note any structural refactor worth doing before the next milestone builds on it.
5. **Public repo hygiene:** Verify `README.md`, `CHANGELOG.md`, `AGENTS.md`, `CONTRIBUTING.md`, and `SECURITY.md` stay concise, plain English, accurate, and free of internal planning or sensitive operational details. Archive completed `tasks/*.json` briefs to `private/tasks-archive/`.

## Output

Present a concise report grouped into **Prune / Delete**, **Tighten / Refactor**, **Keep as-is**, and **Captured in private/**. Apply approved changes in a bounded consolidation branch and verify again before opening a pull request.
