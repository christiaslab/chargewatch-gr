"""Per-operator measures over one snapshot, and the national row, in one pass.

Pure logic. The publish filter, the grain, the static join and the timestamps come from
``snapshot.read_snapshot``, so the same rules hold here for the stale-share page and for any
other reader of these figures. This module only measures what the snapshot's charge points
and connectors carry. ``measure`` is the one place where an operator's figures are computed;
the national row comes from the same code over all points.

The columns are separate measurements, never combined into a score. DC share is context
for reading the other columns, not a measure of quality.

Choices the brief left open, pending owner review:

- b: distinct parsed ``last_updated`` instants over charge points with a readable one, so
  the same instant written in two formats counts once.
- p90: ``statistics.quantiles(n=10, method="inclusive")`` (linear interpolation); with one
  value, p90 is that value.
- Future timestamps give negative ages; they stay in the median and p90 and are never
  stale, as long as the threshold is not negative.
- Time is compared in UTC: ``now`` and every known ``last_updated`` are converted first, so
  two instants that a shared zone writes with the same wall clock (a DST fold) stay apart.
- c: a connector is tariffed when ``_openapiTariffs`` is a list or dict with at least one
  entry; the feed either sends a non-empty list or leaves the key out. A connector without
  an id still counts toward coverage.
- d (owner ruling 2026-12-06): a uid counts for an operator when it sits at two or more
  published locations of that operator; the same uid at another operator's location does
  not count, since short uids collide across operators. Conflicting when the statuses at
  those locations differ after stripping and upper-casing, a missing status being its own
  value. The national row counts each (operator, uid) pair once, so the same uid at two
  operators is not a national duplicate and the operators' counts sum to the national one.
- h: a connector is unmatched when the static file has no non-empty ``power_type`` for it,
  which includes a connector without an id and a key listed twice with different power
  types. DC share is DC over matched connectors; ``power_type`` is upper-cased.

A status is stale when its age is strictly greater than the threshold. The national row is
named ``All operators``: its stale share is total stale over total known, and its median,
p90 and distinct stamps run over all points, not over the operators' figures.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from snapshot import ChargePoint, Snapshot

DEFAULT_THRESHOLD = timedelta(days=1)
DC = "DC"
_NATIONAL = "All operators"


@dataclass(frozen=True)
class OperatorMeasures:
    """One operator's row, or the national row. Shares are None when their denominator is
    zero."""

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
    # d. uids at two or more published locations of one operator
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
        """Stale share of charge points with a readable ``last_updated``; None if there are
        none."""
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
class Measures:
    operators: tuple[OperatorMeasures, ...]  # largest network first, then by name
    national: OperatorMeasures  # the same measures over every charge point in the snapshot
    unpublished_locations: int  # dynamic locations the static file marks publish == false
    unmatched_locations: int  # dynamic locations the static file lacks; kept
    static_only_locations: int  # static locations the dynamic feed lacks


def _status(point: ChargePoint) -> str | None:
    value = (point.status or "").strip().upper()
    return value or None


def _p90(values: list[float]) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=10, method="inclusive")[-1]


class _Tally:
    """Running figures for one group of charge points: one operator, or all of them."""

    def __init__(self, now: datetime, threshold: timedelta) -> None:
        self._now = now
        self._threshold = threshold
        self._points = 0
        self._stale = 0
        self._unknown = 0
        self._ages: list[float] = []
        self._stamps: set[datetime] = set()
        # (operator, uid) -> {location_id: status}; the operator in the key keeps a uid
        # shared across operators from counting as a duplicate in the national row.
        self._statuses: dict[tuple[str, str], dict[str, str | None]] = {}
        self._connectors = 0
        self._tariffed = 0
        self._dc = 0
        self._unmatched = 0

    def add(self, point: ChargePoint) -> None:
        self._points += 1
        where = self._statuses.setdefault((point.operator, point.evse_uid), {})
        where[point.location_id] = _status(point)
        if point.last_updated is None:
            self._unknown += 1
        else:
            stamp = point.last_updated.astimezone(UTC)
            age = self._now - stamp
            if age > self._threshold:
                self._stale += 1
            self._stamps.add(stamp)
            self._ages.append(age.total_seconds() / 3600)
        for connector in point.connectors:
            self._connectors += 1
            if connector.tariffed:
                self._tariffed += 1
            if connector.power_type is None:
                self._unmatched += 1
            elif connector.power_type == DC:
                self._dc += 1

    def result(self, operator: str) -> OperatorMeasures:
        duplicates = [where for where in self._statuses.values() if len(where) >= 2]
        conflicting = [where for where in duplicates if len(set(where.values())) > 1]
        ages = self._ages
        return OperatorMeasures(
            operator=operator,
            charge_points=self._points,
            stale=self._stale,
            unknown=self._unknown,
            median_age_hours=statistics.median(ages) if ages else None,
            p90_age_hours=_p90(ages) if ages else None,
            distinct_timestamps=len(self._stamps),
            connectors=self._connectors,
            tariffed_connectors=self._tariffed,
            duplicate_uids=len(duplicates),
            conflicting_uids=len(conflicting),
            dc_connectors=self._dc,
            unmatched_connectors=self._unmatched,
        )


def measure(
    snapshot: Snapshot,
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> Measures:
    """Every per-operator measure and the national row for one snapshot, in one pass.

    A status is stale when its age is strictly greater than ``threshold``. A uid counts as
    duplicate for an operator when it sits at two or more published locations of that
    operator; it is conflicting when the dynamic statuses there differ."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(UTC)
    national = _Tally(now, threshold)
    by_operator: dict[str, _Tally] = {}
    for point in snapshot.points:
        national.add(point)
        if point.operator not in by_operator:
            by_operator[point.operator] = _Tally(now, threshold)
        by_operator[point.operator].add(point)
    operators = sorted(
        (tally.result(operator) for operator, tally in by_operator.items()),
        key=lambda row: (-row.charge_points, row.operator),
    )
    return Measures(
        operators=tuple(operators),
        national=national.result(_NATIONAL),
        unpublished_locations=snapshot.unpublished_locations,
        unmatched_locations=snapshot.unmatched_locations,
        static_only_locations=snapshot.static_only_locations,
    )
