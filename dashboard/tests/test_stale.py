"""How the stale page orders and splits the operators' measures.

The figures themselves are tested in ``test_measures.py``. This file tests the by-share order,
the size split and the order the chart and the table show, over a synthetic feed built with
the shared builders in ``feeds.py`` and read through ``read_snapshot``.
"""

from datetime import timedelta

from feeds import NOW, dynamic_zip, evse, iso, operator_row, static_zip
from measures import measure
from snapshot import read_snapshot, read_static
from stale import MIN_CHARTED_POINTS, by_stale_share, split_by_size
from view import TOKENS, chart_spec, table_rows

STALE = iso(timedelta(days=2))
FRESH = iso(timedelta(hours=1))


def operator_location(party: str, fresh: int, stale: int, unknown: int = 0) -> dict:
    evses = [evse(f"{party}-F{n}", FRESH) for n in range(fresh)]
    evses += [evse(f"{party}-S{n}", STALE) for n in range(stale)]
    evses += [evse(f"{party}-U{n}", None) for n in range(unknown)]
    return {"id": f"{party}-L1", "party_id": party, "evses": evses}


def page_figures(locations: list[dict]):
    """The measures the stale page computes, for a synthetic feed of these locations."""
    static = read_static(static_zip([{"id": loc["id"], "publish": True} for loc in locations]))
    snapshot = read_snapshot(dynamic_zip({"Locations": locations}), static)
    return measure(snapshot, NOW)


def test_by_stale_share_puts_the_highest_share_first_and_unknown_only_last():
    rows = [
        operator_row("LOW", charge_points=30, stale=3),
        operator_row("NONE", charge_points=50, unknown=50),
        operator_row("HIGH", charge_points=10, stale=9, unknown=0),
    ]
    assert [r.operator for r in by_stale_share(rows)] == ["HIGH", "LOW", "NONE"]


def test_by_stale_share_breaks_ties_by_the_larger_network_then_the_name():
    rows = [
        operator_row("B", charge_points=10, stale=5),
        operator_row("A", charge_points=10, stale=5),
        operator_row("C", charge_points=40, stale=20),
    ]
    assert [r.operator for r in by_stale_share(rows)] == ["C", "A", "B"]


def test_split_by_size_keeps_order_and_moves_small_or_unknown_operators():
    big = operator_row("NRG", charge_points=30, stale=15)
    edge = operator_row("PPC", charge_points=20, stale=1)
    small = operator_row("TOT", charge_points=3, stale=3)
    unknown_only = operator_row("XYZ", charge_points=25, unknown=25)

    charted, rest = split_by_size([small, big, unknown_only, edge], min_points=20)

    assert [s.operator for s in charted] == ["NRG", "PPC"]
    assert [s.operator for s in rest] == ["TOT", "XYZ"]


def test_the_chart_lists_operators_by_stale_share_and_the_table_by_size():
    # Sizes 24, 21, 22, 20 and 3; shares 0.25, 10/21, none (all unknown), 0.75 and 1.0.
    result = page_figures(
        [
            operator_location("AAA", fresh=18, stale=6),
            operator_location("DDD", fresh=11, stale=10),
            operator_location("CCC", fresh=0, stale=0, unknown=22),
            operator_location("BBB", fresh=5, stale=15),
            operator_location("EEE", fresh=0, stale=3),
        ]
    )
    assert MIN_CHARTED_POINTS == 20

    charted, small = split_by_size(by_stale_share(result.operators), MIN_CHARTED_POINTS)
    assert [m.operator for m in charted] == ["BBB", "DDD", "AAA"]
    assert [m.operator for m in small] == ["EEE", "CCC"]  # still in share order, none last

    spec = chart_spec(charted, result.national.stale_share, TOKENS["light"])
    bars = spec["layer"][1]
    assert [row["operator"] for row in bars["data"]["values"]] == ["BBB", "DDD", "AAA"]
    assert [row["label"] for row in bars["data"]["values"]] == ["75%", "48%", "25%"]

    table = table_rows(result.operators)
    assert [row["Operator"] for row in table] == ["AAA", "CCC", "DDD", "BBB", "EEE"]
