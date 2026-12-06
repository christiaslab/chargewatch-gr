"""Stale-status share per operator over one dynamic-feed snapshot.

Pure logic, no I/O beyond the bytes handed in. The project's data rules apply here:
locations with ``publish == false`` are dropped, the grain is ``(location_id, evse_uid)``
and never ``evse_uid`` alone, and the operator is the location's ``party_id``. The dynamic
feed carries no ``publish`` field, so the flag comes from the static registry file, joined
on the location id. A dynamic location the registry lacks is kept and counted.
"""

from __future__ import annotations

import io
import json
import zipfile
import zlib
from collections.abc import Iterable, Mapping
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
class ParsedSnapshot:
    """The charge points kept from one snapshot, and what the publish filter did to it."""

    points: list[ChargePoint]
    unpublished_locations: int  # dynamic locations the registry marks publish == false
    unmatched_locations: int  # dynamic locations the registry lacks; kept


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


def _flag_is_published(flag: object) -> bool:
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
    except (zlib.error, EOFError, OSError, NotImplementedError, RuntimeError) as exc:
        raise SnapshotError("the archive is corrupt or uses an unsupported format") from exc
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SnapshotError("the archive does not hold valid UTF-8 JSON") from exc


def _location_key(location_id: object) -> str:
    """The join key: the id as a stripped string; empty when there is no usable id."""
    return "" if location_id is None else str(location_id).strip()


location_key = _location_key  # public name for modules that join on the same key


def parse_registry(zip_bytes: bytes) -> dict[str, bool]:
    """Location id to its ``publish`` flag, read from the static registry file.

    Ids are matched as stripped strings. Only a boolean false or the string "false" (any
    case) marks a location unpublished; a missing flag counts as published. If an id is
    listed twice, any unpublished entry wins. A registry with no usable id is an error."""
    return registry_from_document(_read_json(zip_bytes))


def read_document(zip_bytes: bytes) -> object:
    """The decoded JSON inside a feed archive, as served (zip, UTF-8 with or without BOM)."""
    return _read_json(zip_bytes)


def registry_from_document(document: object) -> dict[str, bool]:
    """``parse_registry`` over an already decoded static document."""
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        raise SnapshotError("the registry JSON has no 'Locations' list")
    registry: dict[str, bool] = {}
    for location in document["Locations"]:
        if not isinstance(location, dict):
            continue
        key = _location_key(location.get("id"))
        if not key:
            continue
        published = _flag_is_published(location.get("publish", True))
        registry[key] = registry.get(key, True) and published
    if not registry:
        raise SnapshotError("the registry lists no locations")
    return registry


@dataclass(frozen=True)
class PublishedEvse:
    """One raw EVSE record kept by the publish filter, at its (location_id, uid) grain."""

    location_id: str
    evse_uid: str
    operator: str
    evse: Mapping[str, object]


@dataclass(frozen=True)
class PublishedEvses:
    """The EVSE records the publish filter keeps, and the location counts it reports."""

    evses: list[PublishedEvse]
    unpublished_locations: int  # dynamic locations the registry marks publish == false
    unmatched_locations: int  # dynamic locations the registry lacks; kept


def parse_snapshot(zip_bytes: bytes, registry: Mapping[str, bool]) -> ParsedSnapshot:
    """Charge points of one snapshot, one per (location_id, uid).

    Locations the registry marks unpublished are dropped; locations it lacks are kept. Both
    counts are over distinct location ids. A non-empty registry that matches no location of
    the snapshot raises, since it cannot be the registry of this feed."""
    kept = published_evses(_read_json(zip_bytes), registry)
    points = [
        ChargePoint(
            location_id=record.location_id,
            evse_uid=record.evse_uid,
            operator=record.operator,
            last_updated=parse_timestamp(record.evse.get("last_updated")),
        )
        for record in kept.evses
    ]
    return ParsedSnapshot(points, kept.unpublished_locations, kept.unmatched_locations)


def published_evses(document: object, registry: Mapping[str, bool]) -> PublishedEvses:
    """The publish filter and the grain over an already decoded dynamic document.

    The single home of the rules ``parse_snapshot`` applies: unpublished locations dropped,
    locations the registry lacks kept, one record per (location_id, uid), the first seen."""
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        raise SnapshotError("the JSON has no 'Locations' list")

    unpublished: set[str] = set()
    unmatched: set[str] = set()
    matched: set[str] = set()
    seen: set[tuple[str, str]] = set()
    kept: list[PublishedEvse] = []
    for location in document["Locations"]:
        if not isinstance(location, dict):
            continue
        location_id = _location_key(location.get("id"))
        if not location_id:
            continue
        published = registry.get(location_id)
        if published is None:
            unmatched.add(location_id)
        else:
            matched.add(location_id)
            if not published:
                unpublished.add(location_id)
                continue
        operator = str(location.get("party_id") or UNKNOWN_OPERATOR)
        evses = location.get("evses")
        if not isinstance(evses, list):
            continue
        for evse in evses:
            if not isinstance(evse, dict) or evse.get("uid") in (None, ""):
                continue
            key = (location_id, str(evse["uid"]))
            if key in seen:
                continue
            seen.add(key)
            kept.append(PublishedEvse(key[0], key[1], operator, evse))
    if registry and not matched:
        raise SnapshotError("no location of the live feed appears in the registry file")
    return PublishedEvses(kept, len(unpublished), len(unmatched))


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
