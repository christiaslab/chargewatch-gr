"""How the stale page orders and splits the operators' measures.

Pure logic. The stale share itself is computed in ``measures.py``; this module only decides
which operators the chart shows and in what order.
"""

from __future__ import annotations

from collections.abc import Iterable

from measures import OperatorMeasures

# Below this many charge points an operator's share swings on a handful of chargers, so it
# is listed in the table but kept out of the ranked chart.
MIN_CHARTED_POINTS = 20


def by_stale_share(operators: Iterable[OperatorMeasures]) -> list[OperatorMeasures]:
    """Highest stale share first; operators with no known share last, then the larger
    network, then the name."""
    return sorted(
        operators,
        key=lambda m: (
            m.stale_share is None,
            -(m.stale_share or 0.0),
            -m.charge_points,
            m.operator,
        ),
    )


def split_by_size(
    operators: Iterable[OperatorMeasures], min_points: int = MIN_CHARTED_POINTS
) -> tuple[list[OperatorMeasures], list[OperatorMeasures]]:
    """(charted, small): operators with at least ``min_points`` charge points and a known
    share, in the given order; everything else goes to ``small``."""
    charted: list[OperatorMeasures] = []
    small: list[OperatorMeasures] = []
    for row in operators:
        fits = row.charge_points >= min_points and row.stale_share is not None
        (charted if fits else small).append(row)
    return charted, small
