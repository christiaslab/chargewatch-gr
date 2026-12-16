---
name: security-audit
description: Run the deterministic secret scan and security guard suite, plus a read-only security review on high-risk boundary changes. Triggers - "security audit", "audit this branch", "security review", before merging changes to src/, packages/lake/, infra/, scripts/ or .github/.
---

# Security audit

Read-only deterministic secret scanning and security boundary review for chargewatch-gr.

- Doctrine: `SECURITY.md`
- Script: `tools/pr_secret_scan.py`

## How to run

```sh
python3 tools/pr_secret_scan.py --all
```

It must print `"result": "PASS"`. Exit code 1 means a finding was reported by path and rule name only, never echoing matched text. Advisories (vendor names in content) do not fail the scan.

## Read-only security review protocol

Never edit files, never inspect credentials or live cloud state.

- **Phase 0 (Deterministic gate):** run `python3 tools/pr_secret_scan.py --range origin/main...HEAD` (or `--all`) plus `uv run --frozen --all-packages pytest tests/test_infra_guard.py tests/test_write_path_guard.py tests/test_guardrails.py packages/lake/tests/test_catalog_security.py`.
- **Phase 1 (Boundary review, high-risk changes only):** for changes touching IAM, credentials, ingestion, archive immutability, or deployment boundaries, inspect the diff read-only with exact `file:line` candidates and verify each surviving finding with a fresh read-only reviewer before reporting.
