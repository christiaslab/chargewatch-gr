"""Canonical GCS raw archive layout.

Every raw snapshot sits at:
    <prefix>/<feed>/dt=YYYY-MM-DD/YYYYMMDDTHHMMZ.json.zip

This module uses the standard library only so both the logger write path and
downstream lake readers can share the layout without pulling extra dependencies.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal, Self

Feed = Literal["dynamic", "static"]

FEEDS: tuple[Feed, ...] = ("dynamic", "static")
DEFAULT_PREFIX = "raw"
SLOT_MINUTES = 10

_PARTITION_RE = re.compile(r"dt=([0-9]{4}-[0-9]{2}-[0-9]{2})")
_FILENAME_RE = re.compile(r"([0-9]{8}T[0-9]{4}Z)\.json\.zip")

__all__ = [
    "DEFAULT_PREFIX",
    "FEEDS",
    "Feed",
    "MalformedObjectNameError",
    "RawObject",
    "SLOT_MINUTES",
    "iter_raw_objects",
    "listing_prefix",
    "object_name",
]


class MalformedObjectNameError(ValueError):
    """An object name under a feed prefix does not match the canonical raw layout."""


def _clean_prefix(prefix: str) -> str:
    if not prefix or any(ch.isspace() or not ch.isprintable() for ch in prefix):
        raise ValueError(f"invalid prefix: {prefix!r}")
    if any(not segment or segment in {".", ".."} for segment in prefix.split("/")):
        raise ValueError(f"invalid prefix: {prefix!r}")
    return prefix


@dataclass(frozen=True)
class RawObject:
    """A canonical raw snapshot object under a GCS prefix."""

    feed: Feed
    slot: datetime
    prefix: str = DEFAULT_PREFIX

    def __post_init__(self) -> None:
        if self.feed not in FEEDS:
            raise ValueError(f"unknown feed: {self.feed!r}")
        if self.slot.tzinfo is None or self.slot.utcoffset() is None:
            raise ValueError("slot must be timezone-aware")
        utc = self.slot.astimezone(UTC)
        object.__setattr__(self, "slot", utc)
        if utc.second != 0 or utc.microsecond != 0 or utc.minute % SLOT_MINUTES != 0:
            raise ValueError("slot must fall on a 10-minute UTC boundary")
        _clean_prefix(self.prefix)

    @property
    def name(self) -> str:
        """Canonical GCS object name for this snapshot."""
        return object_name(self.feed, self.slot, prefix=self.prefix)

    @classmethod
    def from_name(cls, name: str, *, prefix: str = DEFAULT_PREFIX) -> Self:
        """Parse a canonical raw object name under `prefix`."""
        cleaned = _clean_prefix(prefix)
        expected_prefix = f"{cleaned}/"
        if not name.startswith(expected_prefix):
            raise MalformedObjectNameError(
                f"object name {name!r} does not start with {expected_prefix!r}"
            )
        remainder = name.removeprefix(expected_prefix)
        parts = remainder.split("/")
        if len(parts) != 3:
            raise MalformedObjectNameError(
                f"object name {name!r} must have 3 segments after {expected_prefix!r}"
            )
        raw_feed, part, filename = parts
        if raw_feed == "dynamic":
            feed: Feed = "dynamic"
        elif raw_feed == "static":
            feed = "static"
        else:
            raise MalformedObjectNameError(f"unknown feed {raw_feed!r} in {name!r}")

        part_match = _PARTITION_RE.fullmatch(part)
        if part_match is None:
            raise MalformedObjectNameError(f"invalid partition segment {part!r} in {name!r}")
        try:
            partition_date = date.fromisoformat(part_match.group(1))
        except ValueError as exc:
            raise MalformedObjectNameError(
                f"invalid partition date {part_match.group(1)!r} in {name!r}"
            ) from exc

        file_match = _FILENAME_RE.fullmatch(filename)
        if file_match is None:
            raise MalformedObjectNameError(f"invalid filename {filename!r} in {name!r}")
        try:
            slot = datetime.strptime(file_match.group(1), "%Y%m%dT%H%MZ").replace(tzinfo=UTC)
        except ValueError as exc:
            raise MalformedObjectNameError(
                f"invalid slot timestamp {file_match.group(1)!r} in {name!r}"
            ) from exc

        if slot.date() != partition_date:
            raise MalformedObjectNameError(
                f"partition date {partition_date.isoformat()} does not match "
                f"slot date {slot.date().isoformat()} in {name!r}"
            )
        if slot.minute % SLOT_MINUTES != 0:
            raise MalformedObjectNameError(
                f"slot minute {slot.minute} is not on a {SLOT_MINUTES}-minute boundary in {name!r}"
            )
        return cls(feed=feed, slot=slot, prefix=cleaned)


def object_name(feed: str, slot: datetime, prefix: str = DEFAULT_PREFIX) -> str:
    """`<prefix>/<feed>/dt=YYYY-MM-DD/YYYYMMDDTHHMMZ.json.zip`.

    Intentionally pure formatting without validation so `logger/slot.py` never fails
    ingestion; callers wanting validation should use `RawObject(...).name`.
    """
    return f"{prefix}/{feed}/dt={slot:%Y-%m-%d}/{slot:%Y%m%dT%H%MZ}.json.zip"


def listing_prefix(
    feed: Feed | None = None,
    *,
    day: date | None = None,
    prefix: str = DEFAULT_PREFIX,
) -> str:
    """Return a GCS listing prefix for the raw archive, a feed, or a feed day."""
    cleaned = _clean_prefix(prefix)
    if day is not None and feed is None:
        raise ValueError("day requires a feed")
    if feed is None:
        return f"{cleaned}/"
    if feed not in FEEDS:
        raise ValueError(f"unknown feed: {feed!r}")
    if day is None:
        return f"{cleaned}/{feed}/"
    return f"{cleaned}/{feed}/dt={day:%Y-%m-%d}/"


def iter_raw_objects(
    names: Iterable[str],
    *,
    prefix: str = DEFAULT_PREFIX,
    feed: Feed | None = None,
) -> Iterator[RawObject]:
    """Yield parsed RawObject values for names under the target feed prefix(es).

    Foreign names (such as smoke snapshots or unrelated prefixes) are skipped.
    Malformed names under a target `<prefix>/<feed>/` prefix raise
    MalformedObjectNameError.
    """
    cleaned = _clean_prefix(prefix)
    if feed is not None:
        if feed not in FEEDS:
            raise ValueError(f"unknown feed: {feed!r}")
        target_prefixes = (f"{cleaned}/{feed}/",)
    else:
        target_prefixes = tuple(f"{cleaned}/{candidate}/" for candidate in FEEDS)

    def _generate() -> Iterator[RawObject]:
        for name in names:
            if not name.startswith(target_prefixes):
                continue
            yield RawObject.from_name(name, prefix=cleaned)

    return _generate()
