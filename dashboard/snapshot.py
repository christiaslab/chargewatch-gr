"""The dashboard's feed-reading rules, in one place.

Two calls, split by cache lifetime: ``read_static`` reads the static file (changes about
daily), ``read_snapshot`` reads one dynamic feed file against it (changes every ten
minutes). Pure logic, no I/O beyond the bytes handed in.

The project's data rules live here and nowhere else in the dashboard:

- The dynamic feed has no ``publish`` flag. Locations the static file marks
  ``publish == false`` are dropped; the join is on the location id. Only a boolean false or
  the string "false" (any case) marks a location unpublished, a missing flag reads as
  published, and one unpublished entry wins over any number of published ones. A static
  file in which no location carries a ``publish`` key is an error, so a swapped URL or a
  format change cannot open the filter.
- The grain is ``(location_id, evse_uid)``, never ``evse_uid`` alone; the first record seen
  wins. Location id, ``uid`` and connector id are stripped by one normaliser. A location
  with no usable id, or an EVSE with no usable ``uid``, is dropped. A connector with no
  usable id is kept, with no id and no power type.
- Outer join, nothing dropped without a count: a dynamic location the static file lacks is
  kept and counted as unmatched; a static location the dynamic feed lacks is counted.
- The operator is the location's ``party_id``. Status comes from the dynamic feed only; the
  static file's ``status`` is never read. ``power_type`` comes from the static file and is
  never guessed.
- A timestamp is ISO 8601 read as aware UTC, naive meaning UTC; one that is missing,
  unparseable or outside the datetime range is None.
"""

from __future__ import annotations

import io
import json
import zipfile
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime

__all__ = [
    "Connector",
    "ChargePoint",
    "DisjointFeedsError",
    "Snapshot",
    "SnapshotError",
    "StaticFile",
    "read_snapshot",
    "read_static",
]

_UNKNOWN_OPERATOR = "(none)"

_ConnectorKey = tuple[str, str, str]  # (location_id, evse_uid, connector id), all stripped


class SnapshotError(ValueError):
    """A feed file is not readable, or the two files do not belong together."""


class DisjointFeedsError(SnapshotError):
    """The dynamic feed and the static file share no location id."""


@dataclass(frozen=True)
class Connector:
    """One plug of a charge point. ``id`` is None when the feed gives no usable id;
    ``power_type`` is None when the connector has no id, the static file has no match, or
    its values conflict."""

    id: str | None
    tariffed: bool
    power_type: str | None


@dataclass(frozen=True)
class ChargePoint:
    """One EVSE at one location: the feed's grain. ``status`` is the dynamic feed's value as
    served, or None."""

    location_id: str
    evse_uid: str
    operator: str
    last_updated: datetime | None
    status: str | None
    connectors: tuple[Connector, ...]


@dataclass(frozen=True)
class Snapshot:
    """The published charge points of one dynamic feed file, and what the filter counted."""

    points: tuple[ChargePoint, ...]
    unpublished_locations: int  # dynamic locations the static file marks publish == false
    unmatched_locations: int  # dynamic locations the static file lacks; kept
    static_only_locations: int  # static locations the dynamic feed lacks


@dataclass(frozen=True)
class StaticFile:
    """What the dynamic feed needs from the static file. Opaque to callers: immutable, and
    small enough to cache and pickle, unlike the 38 MB archive it is read from."""

    _listed: frozenset[str]  # every usable location id
    _unpublished: frozenset[str]
    # One key set per power type seen; a key whose values conflict is in none of them.
    _power: tuple[tuple[str, frozenset[_ConnectorKey]], ...]

    def _power_type(self, key: _ConnectorKey) -> str | None:
        for power_type, keys in self._power:
            if key in keys:
                return power_type
        return None


def _key(value: object) -> str:
    """The one normaliser for ids: a stripped string; empty when there is no usable id.

    Only a string or an integer is an id. A bool, a float, a list or a dict is not."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return ""
    return str(value).strip()


def _flag_is_published(flag: object) -> bool:
    if isinstance(flag, str):
        return flag.strip().lower() != "false"
    return flag is not False


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _has_tariff(connector: dict) -> bool:
    tariffs = connector.get("_openapiTariffs")
    return isinstance(tariffs, list | dict) and len(tariffs) > 0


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
    except ValueError as exc:  # bad UTF-8, bad JSON, an integer over the digit limit
        raise SnapshotError("the archive does not hold valid UTF-8 JSON") from exc


def _locations(document: object, what: str) -> list:
    if not isinstance(document, dict) or not isinstance(document.get("Locations"), list):
        raise SnapshotError(f"the {what}JSON has no 'Locations' list")
    return document["Locations"]


def _list_of(value: object) -> list:
    return value if isinstance(value, list) else []


def read_static(static_zip: bytes) -> StaticFile:
    """The static file's location ids, publish flags and power types.

    Raises ``SnapshotError`` when it is not readable, lists no usable location id, or no
    location carries a ``publish`` key."""
    listed: set[str] = set()
    unpublished: set[str] = set()
    has_publish_key = False
    power: dict[_ConnectorKey, str | None] = {}
    for location in _locations(_read_json(static_zip), "registry "):
        if not isinstance(location, dict):
            continue
        location_id = _key(location.get("id"))
        if not location_id:
            continue
        listed.add(location_id)
        if "publish" in location:
            has_publish_key = True
            if not _flag_is_published(location["publish"]):
                unpublished.add(location_id)
        for evse in _list_of(location.get("evses")):
            if not isinstance(evse, dict):
                continue
            uid = _key(evse.get("uid"))
            for connector in _list_of(evse.get("connectors")):
                if not isinstance(connector, dict):
                    continue
                connector_id = _key(connector.get("id"))
                if not uid or not connector_id:
                    continue
                value = _key(connector.get("power_type")).upper() or None
                connector_key = (location_id, uid, connector_id)
                if connector_key in power and power[connector_key] != value:
                    power[connector_key] = None
                else:
                    power.setdefault(connector_key, value)
    if not listed:
        raise SnapshotError("the registry lists no locations")
    if not has_publish_key:
        raise SnapshotError("no location in the static file carries a 'publish' flag")
    by_type: dict[str, set[_ConnectorKey]] = {}
    for connector_key, value in power.items():
        if value is not None:
            by_type.setdefault(value, set()).add(connector_key)
    frozen = tuple((value, frozenset(keys)) for value, keys in sorted(by_type.items()))
    return StaticFile(frozenset(listed), frozenset(unpublished), frozen)


def _connectors(
    location_id: str, uid: str, evse: dict, static: StaticFile
) -> tuple[Connector, ...]:
    connectors: list[Connector] = []
    for raw in _list_of(evse.get("connectors")):
        if not isinstance(raw, dict):
            continue
        connector_id = _key(raw.get("id")) or None
        power_type = static._power_type((location_id, uid, connector_id)) if connector_id else None
        connectors.append(Connector(connector_id, _has_tariff(raw), power_type))
    return tuple(connectors)


def read_snapshot(dynamic_zip: bytes, static: StaticFile) -> Snapshot:
    """The published charge points of one dynamic feed file, one per (location_id, uid).

    Raises ``SnapshotError`` when the feed is not readable, or when the static file matches
    none of its locations, since it cannot then be the static file of this feed."""
    seen_locations: set[str] = set()
    unpublished: set[str] = set()
    unmatched: set[str] = set()
    seen_points: set[tuple[str, str]] = set()
    points: list[ChargePoint] = []
    for location in _locations(_read_json(dynamic_zip), ""):
        if not isinstance(location, dict):
            continue
        location_id = _key(location.get("id"))
        if not location_id:
            continue
        seen_locations.add(location_id)
        if location_id not in static._listed:
            unmatched.add(location_id)
        elif location_id in static._unpublished:
            unpublished.add(location_id)
            continue
        operator = str(location.get("party_id") or _UNKNOWN_OPERATOR)
        for evse in _list_of(location.get("evses")):
            if not isinstance(evse, dict):
                continue
            uid = _key(evse.get("uid"))
            if not uid or (location_id, uid) in seen_points:
                continue
            seen_points.add((location_id, uid))
            status = evse.get("status")
            points.append(
                ChargePoint(
                    location_id=location_id,
                    evse_uid=uid,
                    operator=operator,
                    last_updated=_parse_timestamp(evse.get("last_updated")),
                    status=None if status is None else str(status),
                    connectors=_connectors(location_id, uid, evse, static),
                )
            )
    if not seen_locations & static._listed:
        raise DisjointFeedsError("no location of the live feed appears in the registry file")
    return Snapshot(
        points=tuple(points),
        unpublished_locations=len(unpublished),
        unmatched_locations=len(unmatched),
        static_only_locations=len(static._listed - seen_locations),
    )
