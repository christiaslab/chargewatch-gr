---
name: security-audit
description: Run a read-only deterministic secret scan and multi-phase security audit with an independent refuter phase. Triggers - "security audit", "audit this branch", "security review", before merging changes to src/, infra/, scripts/ or .github/.
---

# Security audit

Read-only deterministic secret scanning and structured security review for chargewatch-gr.

- Doctrine: `SECURITY.md`
- Script: `tools/pr_secret_scan.py`

## How to run

```sh
python3 tools/pr_secret_scan.py --all
```

It must print `"result": "PASS"`. Exit code 1 means a finding was reported by path and rule name only, never echoing matched text. Advisories (vendor names in content) do not fail the scan.

## Multi-phase review protocol (read-only)

Run every phase in read-only mode (and inside a read-only sandbox once host isolation is enabled per Decision #20). Never edit files, never inspect credentials or live cloud state.

- **Phase 0 (Deterministic gate):** run `python3 tools/pr_secret_scan.py --range origin/main...HEAD` (or `--all`) plus `tests/test_infra_guard.py`, `tests/test_write_path_guard.py`, and `tests/test_guardrails.py`.
- **Phase 1 (Recon and candidates):** inspect changed or target files in read-only mode for secret exposure, IAM over-privilege, raw immutability risks, injection, SSRF, DoS, or supply-chain drift. Record candidate findings with exact `file:line`.
- **Phase 2 (Independent checker / refuter):** launch a fresh read-only reviewer subagent that receives only the candidate list and the source files (no prior conclusions). It attempts to disprove each candidate and classifies it as `confirmed`, `primitive`, `refuted`, or `unclear`.
- **Phase 3 (Primitive chaining and report):** check whether surviving `primitive` items chain across trust boundaries. Report only `confirmed` findings and surviving chains with exact `file:line`. Never mutate code and never touch credentials or live cloud state.
