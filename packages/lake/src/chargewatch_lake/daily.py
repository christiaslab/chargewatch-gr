"""The daily run: bring the last days up to date, and repair what an earlier run left."""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from datetime import date, timedelta
from typing import Any

import duckdb

from chargewatch_lake.bronze import RawStore, load_day
from chargewatch_lake.catalog import GOLD_ALIAS, GOLD_SCHEMA
from chargewatch_lake.gold import build_gold, stale_days
from chargewatch_lake.silver import (
    SILVER_RULES,
    build_silver_day,
    current_revision,
    is_stale,
    loaded_too_early,
    stale_neighbours,
    withdraw_final,
)
from chargewatch_lake.validate import validate_day


def last_complete_days(today: date, count: int) -> list[date]:
    """Return the ``count`` days before ``today``, oldest first."""
    if count < 1:
        raise ValueError("days must be at least 1")
    return [today - timedelta(days=back) for back in range(count, 0, -1)]


def _emit(event: str, result: Any) -> None:
    print(json.dumps({"event": event, **result.to_dict()}))


def _load(con: duckdb.DuckDBPyConnection, raw_store: RawStore, day: date, raw_prefix: str) -> None:
    for feed in ("static", "dynamic"):
        result = load_day(con, raw_store, feed, day, raw_prefix=raw_prefix)
        up_to_date = result.status == "skipped_up_to_date"
        if up_to_date and feed == "dynamic" and loaded_too_early(con, day):
            result = load_day(con, raw_store, feed, day, raw_prefix=raw_prefix, force=True)
        if result.status == "loaded":
            _emit("bronze_load", result)


def run_daily(
    con: duckdb.DuckDBPyConnection,
    raw_store: RawStore,
    window: Sequence[date],
    *,
    open_gold: Callable[[], None],
    raw_prefix: str,
    redact: Callable[[str], str],
) -> int:
    """Bring ``window`` up to date in Bronze, Silver and Gold, and return the exit code.

    Each step covers every day before the next step starts, because a Silver day also reads its
    neighbours. A day that fails is reported and goes no further; the other days continue.
    """
    failed: dict[date, str] = {}

    @contextlib.contextmanager
    def step(event: str, day: date) -> Iterator[None]:
        try:
            yield
        except Exception as exc:
            failed.setdefault(day, event)
            error = redact(f"{type(exc).__name__}: {exc}")
            line = {"event": event, "day": day.isoformat(), "status": "failed", "error": error}
            print(json.dumps(line), file=sys.stderr)

    for day in window:
        with step("bronze_load", day):
            _load(con, raw_store, day, raw_prefix)

    for day in window:
        with step("m3_validate", day):
            if day not in failed and current_revision(con, day) is None:
                _emit("m3_validate", validate_day(con, day))

    beside = {day for edge in (window[0], window[-1]) for day in stale_neighbours(con, edge)}
    for day in sorted({*window, *beside}):
        with step("silver_build", day):
            if not is_stale(con, day):
                continue
            # Its rows come from older inputs until it is built again, and that can fail.
            withdraw_final(con, day)
            if day not in failed and current_revision(con, day) is not None:
                _emit("silver_build", build_silver_day(con, day))

    # Opened this late so that a Gold that cannot be reached does not stop Bronze and Silver.
    open_gold()
    for day in stale_days(con):
        with step("gold_build", day):
            _emit("gold_build", build_gold(con, day))

    held = con.execute(
        f"SELECT dt, is_final, silver_rules FROM {GOLD_ALIAS}.{GOLD_SCHEMA}.days "
        "WHERE status = 'built' ORDER BY dt"
    ).fetchall()
    built = {row[0] for row in held}
    # From the first day in Gold, so that a day the window has left behind is still reported.
    first, last = min({window[0], *built}), window[-1]
    days = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    summary = {
        "event": "daily_run",
        "from": window[0].isoformat(),
        "to": last.isoformat(),
        "missing": [day.isoformat() for day in days if day not in built],
        "provisional": [day.isoformat() for day, is_final, _ in held if not is_final],
        "older_rules": [day.isoformat() for day, _, rules in held if rules != SILVER_RULES],
        "failed": {day.isoformat(): event for day, event in sorted(failed.items())},
    }
    print(json.dumps(summary))
    return 1 if failed or last not in built else 0
