"""Stale-status share per operator over one dynamic-feed snapshot.

Pure logic, no I/O beyond the bytes handed in. The project's data rules apply here:
locations with ``publish == false`` are dropped, the grain is ``(location_id, evse_uid)``
and never ``evse_uid`` alone, and the operator is the location's ``party_id``.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

DEFAULT_THRESHOLD = timedelta(days=1)
# Below this many charge points an operator's share swings on a handful of chargers, so it
# is listed in the table but kept out of the ranked chart.
MIN_CHARTED_POINTS = 20
UNKNOWN_OPERATOR = "(none)"


class SnapshotError(ValueError):
    """The bytes are not a readable dynamic-feed snapshot."""


@dataclass(frozen=True)
class ChargePoint:
    """One EVSE at one location: the feed's grain."""

    location_id: str
    evse_uid: str
    operator: str
    last_updated: datetime | None


@dataclass(frozen=True)
class StaleSummary:
    """Stale counts for one operator, or for the whole network."""

    operator: str
    charge_points: int
    stale: int
    unknown: int

    @property
    def known(self) -> int:
        return self.charge_points - self.unknown

    @property
    def share(self) -> float | None:
        """Stale share of charge points with a readable ``last_updated``; None if there are none."""
        return self.stale / self.known if self.known else None


def parse_timestamp(value: object) -> datetime | None:
    """ISO 8601 to an aware UTC datetime; None when missing or unparseable. Naive means UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _is_published(location: dict) -> bool:
    flag = location.get("publish", True)
    if isinstance(flag, str):
        return flag.strip().lower() != "false"
    return flag is not False


def _read_json(zip_bytes: bytes) -> object:
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            json_members = [m for m in members if m.filename.lower().endswith(".json")]
            chosen = json_members or members
            if not chosen:
                raise SnapshotError("the archive is empty")
            raw = archive.read(chosen[0])
    except zipfile.BadZipFile as exc:
        raise SnapshotError("the payload is not a zip archive") from exc
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SnapshotError("the archive does not hold valid UTF-8 JSON") from exc


def parse_snapshot(zip_bytes: bytes) -> list[ChargePoint]:
    """Charge points of one snapshot, published locations only, one per (location_id, uid)."""
    document = _read_json(zip_bytes)
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        raise SnapshotError("the JSON has no 'Locations' list")

    seen: set[tuple[str, str]] = set()
    points: list[ChargePoint] = []
    for location in document["Locations"]:
        if not isinstance(location, dict) or not _is_published(location):
            continue
        location_id = location.get("id")
        if location_id in (None, ""):
            continue
        operator = str(location.get("party_id") or UNKNOWN_OPERATOR)
        evses = location.get("evses")
        if not isinstance(evses, list):
            continue
        for evse in evses:
            if not isinstance(evse, dict) or evse.get("uid") in (None, ""):
                continue
            key = (str(location_id), str(evse["uid"]))
            if key in seen:
                continue
            seen.add(key)
            points.append(
                ChargePoint(
                    location_id=key[0],
                    evse_uid=key[1],
                    operator=operator,
                    last_updated=parse_timestamp(evse.get("last_updated")),
                )
            )
    return points


def _summarise(
    operator: str, points: Iterable[ChargePoint], now: datetime, threshold: timedelta
) -> StaleSummary:
    total = stale = unknown = 0
    for point in points:
        total += 1
        if point.last_updated is None:
            unknown += 1
        elif now - point.last_updated > threshold:
            stale += 1
    return StaleSummary(operator=operator, charge_points=total, stale=stale, unknown=unknown)


def stale_share_by_operator(
    records: Iterable[ChargePoint],
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> list[StaleSummary]:
    """One summary per operator, highest stale share first; a status is stale when its
    age is strictly greater than ``threshold``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    by_operator: dict[str, list[ChargePoint]] = {}
    for record in records:
        by_operator.setdefault(record.operator, []).append(record)
    summaries = [_summarise(op, pts, now, threshold) for op, pts in by_operator.items()]
    return sorted(
        summaries,
        key=lambda s: (s.share is None, -(s.share or 0.0), -s.charge_points, s.operator),
    )


def national_stale_share(
    records: Iterable[ChargePoint],
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> StaleSummary:
    """The same summary over every published charge point in the snapshot."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return _summarise("All operators", records, now, threshold)


def split_by_size(
    summaries: Iterable[StaleSummary], min_points: int = MIN_CHARTED_POINTS
) -> tuple[list[StaleSummary], list[StaleSummary]]:
    """(charted, small): operators with at least ``min_points`` charge points and a known
    share, in the given order; everything else goes to ``small``."""
    charted: list[StaleSummary] = []
    small: list[StaleSummary] = []
    for summary in summaries:
        fits = summary.charge_points >= min_points and summary.share is not None
        (charted if fits else small).append(summary)
    return charted, small
