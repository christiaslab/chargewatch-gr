## What

<!-- What changed and why, in two or three sentences. Name the brief: tasks/<slug>.json. -->

## Notes for review

<!-- What a reviewer should look at first: trade-offs, refactors with no change in behaviour, figures and where they come from. Write "None." if there is nothing. -->

## Verification

<!-- Each command run in the worktree and its result, for example: `python3 scripts/verify_kit.py`: PASS -->

- [ ] `uv run --frozen ruff check`, `uv run --frozen ruff format --check` and `uv run --frozen --all-packages pytest` pass
- [ ] `python3 scripts/verify_kit.py` prints `"result": "PASS"`
- [ ] Nothing in the ingestion write path besides GCS; nothing under `raw/` is mutated
- [ ] No secrets, `.env` files or service-account keys
- [ ] A new data rule has a test with a real fixture
- [ ] A change to a locked choice has a new entry in `docs/decisions.md`
