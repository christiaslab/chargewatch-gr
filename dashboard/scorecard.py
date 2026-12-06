"""Per-operator data-quality scorecard over one snapshot.

Pure logic. The publish filter, the grain, the static join and the timestamps come from
``snapshot.read_snapshot``, so the same rules hold here as on the stale-share page. This
module only measures what the snapshot's charge points and connectors carry.

The columns are separate measurements, never combined into a score. DC share is context
for reading the other columns, not a measure of quality.

Choices the brief left open, pending owner review:

- b: distinct parsed ``last_updated`` instants over charge points with a readable one, so
  the same instant written in two formats counts once.
- p90: ``statistics.quantiles(n=10, method="inclusive")`` (linear interpolation); with one
  value, p90 is that value.
- Future timestamps give negative ages; they stay in the median and p90, never stale.
- c: a connector is tariffed when ``_openapiTariffs`` is a list or dict with at least one
  entry; the feed either sends a non-empty list or leaves the key out. A connector without
  an id still counts toward coverage.
- d (owner ruling 2026-12-06): a uid counts for an operator when it sits at two or more
  published locations of that operator; the same uid at another operator's location does
  not count, since short uids collide across operators. Conflicting when the statuses at
  those locations differ after stripping and upper-casing, a missing status being its own
  value.
- h: a connector is unmatched when the static file has no non-empty ``power_type`` for it,
  which includes a connector without an id and a key listed twice with different power
  types. DC share is DC over matched connectors; ``power_type`` is upper-cased.

Stale and unknown counts come from ``stale.stale_share_by_operator``, so the stale rule has
one home.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

from snapshot import ChargePoint, Snapshot
from stale import DEFAULT_THRESHOLD, StaleSummary, stale_share_by_operator

DC = "DC"


@dataclass(frozen=True)
class OperatorScore:
    """One operator's row. Shares are None when their denominator is zero."""

    operator: str
    charge_points: int
    # a. freshness of last_updated
    stale: int
    unknown: int  # last_updated missing or unreadable; out of the share and the ages
    median_age_hours: float | None
    p90_age_hours: float | None
    # b. bulk stamping
    distinct_timestamps: int
    # c. tariff coverage, per dynamic connector
    connectors: int
    tariffed_connectors: int
    # d. uids at two or more published locations of this operator
    duplicate_uids: int
    conflicting_uids: int
    # h. context: power type from the static file
    dc_connectors: int
    unmatched_connectors: int  # no power_type found for the connector; never guessed

    @property
    def known(self) -> int:
        return self.charge_points - self.unknown

    @property
    def stale_share(self) -> float | None:
        return self.stale / self.known if self.known else None

    @property
    def timestamps_per_evse(self) -> float | None:
        """Distinct ``last_updated`` values over charge points with a readable one; a value
        near 1 is per-EVSE stamping, a value near 0 is bulk stamping."""
        return self.distinct_timestamps / self.known if self.known else None

    @property
    def tariff_coverage(self) -> float | None:
        return self.tariffed_connectors / self.connectors if self.connectors else None

    @property
    def matched_connectors(self) -> int:
        return self.connectors - self.unmatched_connectors

    @property
    def dc_share(self) -> float | None:
        """DC connectors over connectors whose power type the static file supplies."""
        return self.dc_connectors / self.matched_connectors if self.matched_connectors else None


@dataclass(frozen=True)
class Scorecard:
    rows: list[OperatorScore]  # largest network first
    unpublished_locations: int  # dynamic locations the static file marks publish == false
    unmatched_locations: int  # dynamic locations the static file lacks; kept

    @property
    def connectors(self) -> int:
        return sum(row.connectors for row in self.rows)

    @property
    def unmatched_connectors(self) -> int:
        return sum(row.unmatched_connectors for row in self.rows)


def _status(point: ChargePoint) -> str | None:
    value = (point.status or "").strip().upper()
    return value or None


def _p90(values: list[float]) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=10, method="inclusive")[-1]


def _score(
    operator: str, points: list[ChargePoint], summary: StaleSummary, now: datetime
) -> OperatorScore:
    ages: list[float] = []
    stamps: set[datetime] = set()
    statuses: dict[str, dict[str, str | None]] = {}  # uid -> {location_id: status}
    connectors = tariffed = dc = unmatched = 0
    for point in points:
        statuses.setdefault(point.evse_uid, {})[point.location_id] = _status(point)
        if point.last_updated is not None:
            stamps.add(point.last_updated)
            ages.append((now - point.last_updated).total_seconds() / 3600)
        for connector in point.connectors:
            connectors += 1
            if connector.tariffed:
                tariffed += 1
            if connector.power_type is None:
                unmatched += 1
            elif connector.power_type == DC:
                dc += 1

    duplicates = [where for where in statuses.values() if len(where) >= 2]
    conflicting = [where for where in duplicates if len(set(where.values())) > 1]
    return OperatorScore(
        operator=operator,
        charge_points=summary.charge_points,
        stale=summary.stale,
        unknown=summary.unknown,
        median_age_hours=statistics.median(ages) if ages else None,
        p90_age_hours=_p90(ages) if ages else None,
        distinct_timestamps=len(stamps),
        connectors=connectors,
        tariffed_connectors=tariffed,
        duplicate_uids=len(duplicates),
        conflicting_uids=len(conflicting),
        dc_connectors=dc,
        unmatched_connectors=unmatched,
    )


def build_scorecard(
    snapshot: Snapshot,
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> Scorecard:
    """The scorecard for one snapshot.

    A status is stale when its age is strictly greater than ``threshold``. A uid counts as
    duplicate for an operator when it sits at two or more published locations of that
    operator; it is conflicting when the dynamic statuses there differ."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    summaries = {
        summary.operator: summary
        for summary in stale_share_by_operator(snapshot.points, now, threshold)
    }
    by_operator: dict[str, list[ChargePoint]] = {}
    for point in snapshot.points:
        by_operator.setdefault(point.operator, []).append(point)
    rows = [
        _score(operator, points, summaries[operator], now)
        for operator, points in by_operator.items()
    ]
    rows.sort(key=lambda row: (-row.charge_points, row.operator))
    return Scorecard(rows, snapshot.unpublished_locations, snapshot.unmatched_locations)
