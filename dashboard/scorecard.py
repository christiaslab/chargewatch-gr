"""Per-operator data-quality scorecard over one dynamic-feed snapshot.

Pure logic, no I/O beyond the bytes handed in. The publish filter and the grain come from
``stale.published_evses``, so the same rules hold here as on the stale-share page: locations
with ``publish == false`` are dropped, the grain is ``(location_id, evse_uid)``, a dynamic
location the static file lacks is kept, and the operator is the location's ``party_id``.

From the static file only ``publish`` and ``power_type`` are read; its ``status`` is ignored.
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
- h: both uids and the connector id are stripped for the join. A connector is unmatched
  when the static file has no non-empty ``power_type`` for its key, which includes a
  connector without an id and a key listed twice with different power types. DC share is
  DC over matched connectors; ``power_type`` is upper-cased.

Stale and unknown counts come from ``stale.stale_share_by_operator``, so the stale rule has
one home.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from stale import (
    DEFAULT_THRESHOLD,
    ChargePoint,
    PublishedEvse,
    StaleSummary,
    location_key,
    parse_timestamp,
    published_evses,
    read_document,
    registry_from_document,
    stale_share_by_operator,
)

ConnectorKey = tuple[str, str, str]  # (location_id, evse_uid, connector id)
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
    unmatched_connectors: int  # no power_type found for the connector key; never guessed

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


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def power_types_from_document(document: object) -> dict[ConnectorKey, str | None]:
    """Connector key to its ``power_type`` from a decoded static document.

    A key listed twice with different power types maps to None, so it is counted as
    unmatched rather than guessed. Every other static field is ignored."""
    power: dict[ConnectorKey, str | None] = {}
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        return power
    for location in document["Locations"]:
        if not isinstance(location, dict):
            continue
        location_id = location_key(location.get("id"))
        evses = location.get("evses")
        if not location_id or not isinstance(evses, list):
            continue
        for evse in evses:
            if not isinstance(evse, dict) or not isinstance(evse.get("connectors"), list):
                continue
            uid = _text(evse.get("uid"))
            for connector in evse["connectors"]:
                if not isinstance(connector, dict):
                    continue
                connector_id = _text(connector.get("id"))
                value = _text(connector.get("power_type")).upper() or None
                if not uid or not connector_id:
                    continue
                key = (location_id, uid, connector_id)
                if key in power and power[key] != value:
                    power[key] = None
                else:
                    power.setdefault(key, value)
    return power


def has_tariff(connector: Mapping[str, object]) -> bool:
    """True when ``_openapiTariffs`` holds at least one entry."""
    tariffs = connector.get("_openapiTariffs")
    return isinstance(tariffs, list | dict) and len(tariffs) > 0


def _status(evse: Mapping[str, object]) -> str | None:
    value = _text(evse.get("status")).upper()
    return value or None


def _p90(values: list[float]) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=10, method="inclusive")[-1]


def _charge_point(record: PublishedEvse) -> ChargePoint:
    return ChargePoint(
        location_id=record.location_id,
        evse_uid=record.evse_uid,
        operator=record.operator,
        last_updated=parse_timestamp(record.evse.get("last_updated")),
    )


def _score(
    operator: str,
    records: list[PublishedEvse],
    summary: StaleSummary,
    power: Mapping[ConnectorKey, str | None],
    now: datetime,
) -> OperatorScore:
    ages: list[float] = []
    stamps: set[datetime] = set()
    statuses: dict[str, dict[str, str | None]] = {}  # uid -> {location_id: status}
    connectors = tariffed = dc = unmatched = 0
    for record in records:
        statuses.setdefault(record.evse_uid, {})[record.location_id] = _status(record.evse)
        stamp = parse_timestamp(record.evse.get("last_updated"))
        if stamp is not None:
            stamps.add(stamp)
            ages.append((now - stamp).total_seconds() / 3600)
        raw_connectors = record.evse.get("connectors")
        for connector in raw_connectors if isinstance(raw_connectors, list) else []:
            if not isinstance(connector, dict):
                continue
            connectors += 1
            if has_tariff(connector):
                tariffed += 1
            key = (record.location_id, _text(record.evse_uid), _text(connector.get("id")))
            power_type = power.get(key)
            if power_type is None:
                unmatched += 1
            elif power_type == DC:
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
    dynamic_zip: bytes,
    static_zip: bytes,
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> Scorecard:
    """The scorecard for one dynamic snapshot, read against one static file.

    A status is stale when its age is strictly greater than ``threshold``. A uid counts as
    duplicate for an operator when it sits at two or more published locations of that
    operator; it is conflicting when the dynamic statuses there differ."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    static_document = read_document(static_zip)
    registry = registry_from_document(static_document)
    power = power_types_from_document(static_document)
    kept = published_evses(read_document(dynamic_zip), registry)

    summaries = {
        summary.operator: summary
        for summary in stale_share_by_operator(map(_charge_point, kept.evses), now, threshold)
    }
    by_operator: dict[str, list[PublishedEvse]] = {}
    for record in kept.evses:
        by_operator.setdefault(record.operator, []).append(record)
    rows = [
        _score(operator, records, summaries[operator], power, now)
        for operator, records in by_operator.items()
    ]
    rows.sort(key=lambda row: (-row.charge_points, row.operator))
    return Scorecard(rows, kept.unpublished_locations, kept.unmatched_locations)
