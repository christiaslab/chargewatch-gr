# Contributing

Thank you for your interest in ChargeWatch GR.

## Core constraints

- Keep the logger (`src/chargewatch/logger/`) isolated: GCS is the only dependency in the ingestion write path, and raw archive objects are immutable.
- Never commit secrets, credentials, or `.env` files.
- Changes to locked architecture choices need a matching entry in `docs/decisions.md`.
- Every data rule in `AGENTS.md` requires a test backed by a real fixture.

## Local setup and checks

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). No cloud access is needed.

```sh
uv sync --frozen --all-packages
uv run --frozen --no-sync ruff check
uv run --frozen --no-sync ruff format --check
uv run --frozen --no-sync pytest
uv run --frozen --project dashboard pytest dashboard/tests
```

## Pull requests

- Work on a short-lived branch (`feat/`, `fix/`, `docs/`, `chore/`) targeting `main`.
- Keep repository text, code, and commit messages in plain English, with conventional commit subjects under 72 characters and no attribution trailers.
- Report security issues privately; see `SECURITY.md`.
