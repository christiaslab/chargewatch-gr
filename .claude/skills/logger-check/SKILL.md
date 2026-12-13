---
name: logger-check
description: Run read-only health and archive gap checks for the running production logger before starting or resuming work. Triggers - "check the logger", "archive gap check", "logger health", on returning from a pause.
---

# Logger health check

Read-only health, Cloud Scheduler, Cloud Run, and GCS archive gap check for the running production logger.

- Doctrine: `docs/operations.md`
- Script: `tools/logger_health.py`

## How to run

```sh
python3 tools/logger_health.py --days 7
```

It must print `"result": "PASS"`. Exit code 1 means one or more health checks failed; inspect the `issues` list in the JSON output.

## Boundary

Strictly read-only. Never pauses Cloud Scheduler, never redeploys Cloud Run, and never mutates `raw/`. For interactive, owner-initiated runs only; never invoke in unattended runs (Decision #23).
