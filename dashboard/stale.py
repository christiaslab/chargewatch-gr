"""Stale-status share per operator over one snapshot's charge points.

Pure logic. The feed-reading rules (publish filter, grain, static join, timestamps) live in
``snapshot.py``; this module only measures how old the statuses are.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from snapshot import ChargePoint

DEFAULT_THRESHOLD = timedelta(days=1)
# Below this many charge points an operator's share swings on a handful of chargers, so it
# is listed in the table but kept out of the ranked chart.
MIN_CHARTED_POINTS = 20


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
    points: Iterable[ChargePoint],
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> list[StaleSummary]:
    """One summary per operator, highest stale share first; a status is stale when its
    age is strictly greater than ``threshold``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    by_operator: dict[str, list[ChargePoint]] = {}
    for point in points:
        by_operator.setdefault(point.operator, []).append(point)
    summaries = [_summarise(op, pts, now, threshold) for op, pts in by_operator.items()]
    return sorted(
        summaries,
        key=lambda s: (s.share is None, -(s.share or 0.0), -s.charge_points, s.operator),
    )


def national_stale_share(
    points: Iterable[ChargePoint],
    now: datetime,
    threshold: timedelta = DEFAULT_THRESHOLD,
) -> StaleSummary:
    """The same summary over every published charge point in the snapshot."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return _summarise("All operators", points, now, threshold)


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
