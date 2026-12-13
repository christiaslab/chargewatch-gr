"""Slot time and object naming. The name depends only on the slot, so a retry
targets the same object."""

from datetime import UTC, datetime

from chargewatch.raw.layout import SLOT_MINUTES, object_name

__all__ = ["SLOT_MINUTES", "object_name", "slot_time"]


def slot_time(header: str | None) -> datetime:
    """Return the run's slot: the Scheduler's schedule time if present, else now.

    Always UTC, floored to the 10-minute boundary. A missing or unparseable header
    falls back to now: capturing the snapshot beats rejecting the run.
    """
    parsed: datetime | None = None
    if header:
        try:
            parsed = datetime.fromisoformat(header.strip())
        except ValueError:
            parsed = None
    if parsed is None:
        parsed = datetime.now(UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    utc = parsed.astimezone(UTC)
    return utc.replace(minute=utc.minute - utc.minute % SLOT_MINUTES, second=0, microsecond=0)
