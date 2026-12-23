"""The Gold views weigh by time, share one set of measures, and keep AC and DC apart."""

from __future__ import annotations

from datetime import date

import pytest
from _helpers import Point, write_silver_day

from chargewatch_lake.catalog import attach_gold, connect_ducklake, init_lake_schemas
from chargewatch_lake.gold import build_gold, init_gold_schema

DAY = date(2026, 12, 17)
KEYS = {
    "daily_operator_uptime": ["dt", "party_id", "power_class"],
    "daily_region_uptime": ["dt", "elstat_region_code", "elstat_region_name", "power_class"],
    "daily_city_uptime": ["dt", "city_latin", "elstat_region_code", "power_class"],
}


@pytest.fixture
def gold(tmp_path):
    """Return a function that writes one Silver day, builds Gold, and queries a view."""
    catalog = str(tmp_path / "catalog.ducklake")
    con = connect_ducklake(catalog, str(tmp_path / "lake"))
    init_lake_schemas(con)
    attach_gold(con, catalog)
    init_gold_schema(con)

    def query(points: list[Point], view: str, *, final: bool = True) -> list[dict]:
        write_silver_day(con, DAY, points, final=final)
        build_gold(con, DAY)
        cursor = con.execute(f"SELECT * FROM gold_db.gold.{view} ORDER BY ALL")
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    yield query
    con.close()


def _points(party: str, power: str, count: int, up: int, down: int) -> list[Point]:
    """Charge points that are each up and down for the given seconds, and absent otherwise."""
    spans = [("AVAILABLE", up), ("OUTOFORDER", down), ("evse_absent", 86400 - up - down)]
    spans = [(label, seconds) for label, seconds in spans if seconds]
    return [Point(f"{party}-{power}-{i}", spans, party, power) for i in range(count)]


@pytest.mark.parametrize("view", KEYS)
def test_uptime_is_weighted_by_time(gold, view):
    # One point is up for a whole day, the other is down for its only known hour.
    points = [
        Point("L1", [("AVAILABLE", 43200), ("CHARGING", 43200)], stale_share=1.0),
        Point("L2", [("OUTOFORDER", 3600), ("evse_absent", 82800)], stale_share=0.0, tariff=False),
    ]
    (row,) = gold(points, view)
    assert row["uptime_share"] == pytest.approx(86400 / 90000)  # an average would give 0.5
    assert row["coverage_share"] == pytest.approx(90000 / 172800)
    assert row["unobserved_share"] == pytest.approx(82800 / 172800)
    assert row["ocpi_unknown_share"] == 0
    assert (row["charge_point_count"], row["active_with_known_live_count"]) == (2, 2)
    assert (row["transition_count"], row["transitions_per_evse"]) == (1, 0.5)
    assert (row["avg_stale_slot_share"], row["tariffed_charge_point_share"]) == (0.5, 0.5)
    assert row["is_final"] is True


@pytest.mark.parametrize("view", KEYS)
def test_a_group_without_a_known_status_has_no_uptime(gold, view):
    (row,) = gold([Point("L1", [("UNKNOWN", 86400)])], view, final=False)
    assert (row["uptime_share"], row["coverage_share"], row["ocpi_unknown_share"]) == (
        None,
        0.0,
        1.0,
    )
    assert (row["charge_point_count"], row["active_with_known_live_count"]) == (1, 0)
    assert row["is_final"] is False


def test_the_three_views_share_their_measures(gold):
    points = _points("AAA", "AC", 2, 80000, 6400) + _points("BBB", "DC", 1, 40000, 20000)
    measures = []
    for view, keys in KEYS.items():
        rows = gold(points, view)
        assert list(rows[0])[: len(keys)] == keys
        measures.append([{k: v for k, v in row.items() if k not in keys} for row in rows])
    assert measures[0] == measures[1] == measures[2]


@pytest.mark.parametrize("view", KEYS)
def test_every_cause_adds_up_to_the_whole_window(gold, view):
    spans = [
        ("AVAILABLE", 80000),
        ("OUTOFORDER", 100),
        ("INOPERATIVE", 200),
        ("BLOCKED", 300),
        ("UNKNOWN", 400),
        ("PLANNED", 500),
        ("MISSING", 600),
        ("archive_gap", 4300),
    ]
    (row,) = gold([Point("L1", spans), Point("L2", spans)], view)
    down = {"outoforder_sec": 200, "inoperative_sec": 400, "blocked_sec": 600}
    rest = {"ocpi_unknown_sec": 800, "not_live_sec": 1000, "invalid_sec": 1200}
    expected = down | rest
    assert {name: row[name] for name in expected} == expected
    assert row["down_sec"] == sum(down.values())
    parts = row["up_sec"] + row["down_sec"] + sum(rest.values()) + row["unobserved_sec"]
    assert parts == row["total_window_sec"] == 172800


def test_groups_keep_ac_and_dc_apart(gold):
    points = [
        Point("L1", [("AVAILABLE", 86400)], power="AC", city="Athens", region="EL30"),
        Point("L2", [("BLOCKED", 86400)], power="DC", city="Athens", region="EL30"),
        Point("L3", [("AVAILABLE", 86400)], power="AC", city="Patras", region="EL63"),
    ]
    cities = [
        (r["city_latin"], r["power_class"], r["uptime_share"])
        for r in gold(points, "daily_city_uptime")
    ]
    assert cities == [("Athens", "AC", 1.0), ("Athens", "DC", 0.0), ("Patras", "AC", 1.0)]
    regions = [
        (r["elstat_region_code"], r["power_class"]) for r in gold(points, "daily_region_uptime")
    ]
    assert regions == [("EL30", "AC"), ("EL30", "DC"), ("EL63", "AC")]
