"""The measures over a real fixture trimmed from one capture of both feeds, and over small
hand-built snapshots for the edge cases.

The fixture is plain JSON under ``tests/fixtures/`` (see ``SOURCE.md``); each test reads it
through ``read_snapshot``. The data rules are tested in ``test_snapshot.py``; this file tests
the measurements. Expected figures were counted from the fixture records, and several tests
recount them from the JSON directly. No test touches the network.
"""

import copy
import dataclasses
import statistics
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from feeds import NOW as FEED_NOW
from feeds import REAL_NOW as NOW
from feeds import dynamic_zip, load_fixture, real_dynamic_zip, real_static_zip, static_zip
from measures import Measures, OperatorMeasures, measure
from snapshot import ChargePoint, Connector, Snapshot, read_snapshot, read_static
from stale import by_stale_share

UNPUBLISHED = {"GR-PPC-Scs32624-L", "GR-NRG-S16"}


def ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def snapshot_of(dynamic: dict | None = None, static: dict | None = None) -> Snapshot:
    return read_snapshot(real_dynamic_zip(dynamic), read_static(real_static_zip(static)))


def run(dynamic: dict | None = None, static: dict | None = None, now: datetime = NOW) -> Measures:
    return measure(snapshot_of(dynamic, static), now)


@pytest.fixture(scope="module")
def result() -> Measures:
    return run()


def rows(result: Measures) -> dict:
    return {row.operator: row for row in result.operators}


def published_locations(operator: str) -> list[dict]:
    return [
        loc
        for loc in load_fixture("dynamic.json")["Locations"]
        if loc["party_id"] == operator and loc["id"] not in UNPUBLISHED
    ]


def point(
    uid: str,
    location_id: str = "L1",
    operator: str = "OP",
    status: str | None = "AVAILABLE",
    connectors: tuple[Connector, ...] = (),
    last_updated: datetime | None = NOW,
) -> ChargePoint:
    return ChargePoint(location_id, uid, operator, last_updated, status, connectors)


def snapshot_from(*points: ChargePoint) -> Snapshot:
    return Snapshot(points, 0, 0, 0)


# What the measures carry from the snapshot


def test_rows_are_largest_network_first_and_carry_the_location_counts(result):
    assert [row.operator for row in result.operators] == ["PPC", "NRG", "LDL", "JLT", "WAV"]
    assert (result.unpublished_locations, result.unmatched_locations) == (2, 1)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        measure(snapshot_of(), NOW.replace(tzinfo=None))


# a. Stale share, median and p90 age


def test_stale_share_matches_a_recount(result):
    for row in result.operators:
        stamps = [
            ts(e["last_updated"]) for loc in published_locations(row.operator) for e in loc["evses"]
        ]
        assert row.unknown == 0
        assert row.stale == sum(1 for s in stamps if NOW - s > timedelta(days=1))


def test_stale_share_figures(result):
    ppc, nrg, ldl = rows(result)["PPC"], rows(result)["NRG"], rows(result)["LDL"]
    assert (ppc.stale, ppc.known) == (8, 78)
    assert ppc.stale_share == pytest.approx(8 / 78)
    assert (nrg.stale, nrg.known) == (16, 26)
    assert ldl.stale_share == 0


def test_median_and_p90_age(result):
    ppc, nrg, ldl = rows(result)["PPC"], rows(result)["NRG"], rows(result)["LDL"]
    assert ppc.median_age_hours == pytest.approx(0.0880556, abs=1e-6)
    assert ppc.p90_age_hours == pytest.approx(142.3318333, abs=1e-6)
    assert nrg.median_age_hours == pytest.approx(50.7690106, abs=1e-6)
    assert nrg.p90_age_hours == pytest.approx(4518.3616472, abs=1e-6)
    # Every LDL EVSE carries 06:05:05, 3 min 5 s before the capture.
    assert ldl.median_age_hours == pytest.approx(185 / 3600)
    assert ldl.p90_age_hours == pytest.approx(185 / 3600)


def test_p90_uses_inclusive_quantiles(result):
    ages = [
        (NOW - ts(e["last_updated"])).total_seconds() / 3600
        for loc in published_locations("NRG")
        for e in loc["evses"]
    ]
    expected = statistics.quantiles(ages, n=10, method="inclusive")[-1]
    assert rows(result)["NRG"].p90_age_hours == pytest.approx(expected)


def test_single_charge_point_p90_is_its_age(result):
    wav = rows(result)["WAV"]
    assert wav.charge_points == 1
    assert wav.p90_age_hours == wav.median_age_hours == pytest.approx(5.7241667, abs=1e-6)


def test_24_hour_boundary_is_not_stale():
    ldl_at = {
        now: rows(run(now=now))["LDL"].stale
        for now in (
            datetime(2026, 12, 7, 6, 5, 5, tzinfo=UTC),
            datetime(2026, 12, 7, 6, 5, 6, tzinfo=UTC),
        )
    }
    assert list(ldl_at.values()) == [0, 18]


def test_synthetic_feed_shares_leave_unknowns_out_of_every_denominator():
    snap = read_snapshot(dynamic_zip(), read_static(static_zip()))
    result = measure(snap, FEED_NOW)
    nrg, ppc = rows(result)["NRG"], rows(result)["PPC"]
    assert (nrg.charge_points, nrg.stale, nrg.unknown) == (4, 2, 0)
    assert nrg.stale_share == pytest.approx(0.5)
    assert (ppc.charge_points, ppc.stale, ppc.unknown, ppc.known) == (5, 1, 2, 3)
    assert ppc.stale_share == pytest.approx(1 / 3)
    national = result.national
    assert (national.charge_points, national.stale, national.unknown) == (9, 3, 2)
    assert national.stale_share == pytest.approx(3 / 7)


def test_unknown_timestamps_are_counted_and_left_out_of_the_share_and_stamps():
    recent = NOW - timedelta(minutes=5)
    points = [point(f"K{n}", last_updated=recent) for n in range(16)]
    points += [point("U1", last_updated=None), point("U2", last_updated=None)]
    (row,) = measure(snapshot_from(*points), NOW).operators
    assert (row.charge_points, row.unknown, row.known) == (18, 2, 16)
    assert row.stale_share == 0
    assert row.distinct_timestamps == 1
    assert row.timestamps_per_evse == pytest.approx(1 / 16)


def test_median_and_p90_leave_unknowns_out():
    known = [point(f"K{n}", last_updated=NOW - timedelta(hours=n)) for n in range(1, 11)]
    unknown = [point("U1", last_updated=None), point("U2", last_updated=None)]
    (row,) = measure(snapshot_from(*known, *unknown), NOW).operators
    assert row.unknown == 2
    assert row.median_age_hours == pytest.approx(5.5)
    assert row.p90_age_hours == pytest.approx(9.1)  # inclusive quantile of 1..10


# b. Distinct last_updated per EVSE


def test_bulk_stamping_shows_in_distinct_timestamps(result):
    ldl, nrg, ppc = rows(result)["LDL"], rows(result)["NRG"], rows(result)["PPC"]
    assert ldl.distinct_timestamps == 1
    assert ldl.timestamps_per_evse == pytest.approx(1 / 18)
    # NRG stamps per EVSE; only uids 974 and 975 at GR-NRG-S434 share one value.
    assert nrg.distinct_timestamps == 25
    assert ppc.distinct_timestamps == 16


def test_same_instant_in_two_zones_counts_once():
    plus_two = timezone(timedelta(hours=2))
    points = [
        point("A", last_updated=datetime(2026, 12, 6, 6, 5, 5, tzinfo=UTC)),
        point("B", last_updated=datetime(2026, 12, 6, 8, 5, 5, tzinfo=plus_two)),
    ]
    (row,) = measure(snapshot_from(*points), NOW).operators
    assert row.distinct_timestamps == 1


# c. Tariff coverage


def test_tariff_coverage(result):
    by_operator = rows(result)
    assert (by_operator["NRG"].tariffed_connectors, by_operator["NRG"].connectors) == (25, 27)
    assert (by_operator["PPC"].tariffed_connectors, by_operator["PPC"].connectors) == (4, 82)
    assert by_operator["LDL"].tariff_coverage == 0
    assert by_operator["WAV"].tariff_coverage == 1


def test_tariff_coverage_matches_a_recount(result):
    for row in result.operators:
        connectors = [
            c
            for loc in published_locations(row.operator)
            for e in loc["evses"]
            for c in e["connectors"]
        ]
        assert row.connectors == len(connectors)
        assert row.tariffed_connectors == sum(1 for c in connectors if c.get("_openapiTariffs"))


def test_a_connector_without_an_id_still_counts_toward_coverage():
    snap = Snapshot(
        points=(point("A", connectors=(Connector(None, True, None), Connector("1", False, "DC"))),),
        unpublished_locations=0,
        unmatched_locations=0,
        static_only_locations=0,
    )
    (row,) = measure(snap, NOW).operators
    assert (row.connectors, row.tariffed_connectors) == (2, 1)
    assert (row.unmatched_connectors, row.dc_connectors) == (1, 1)


# d. Duplicate uids and conflicting status


def test_duplicate_uids_within_one_operator(result):
    ppc = rows(result)["PPC"]
    # Six GR-PPC-E0000001996-* and two GR-PPC-E0000002115-* sit at both PPC locations;
    # 1996-2, 1996-6, 2115-1 and 2115-2 report a different status at each.
    assert (ppc.duplicate_uids, ppc.conflicting_uids) == (8, 4)


def test_uid_shared_across_operators_is_not_a_duplicate(result):
    # uid 974 sits at a JLT, an NRG and a WAV location with differing status: a collision
    # of short uids across operators, not one charger listed twice (ruling 2026-12-06).
    holders = {
        loc["party_id"]
        for loc in load_fixture("dynamic.json")["Locations"]
        if any(e["uid"] == "974" for e in loc["evses"])
    }
    assert holders == {"JLT", "NRG", "WAV"}
    for operator in ("JLT", "NRG", "WAV", "LDL"):
        row = rows(result)[operator]
        assert (row.duplicate_uids, row.conflicting_uids) == (0, 0)


def test_same_uid_at_two_locations_of_one_operator_counts():
    dynamic = load_fixture("dynamic.json")
    by_id = {loc["id"]: loc for loc in dynamic["Locations"]}
    evse_974 = copy.deepcopy(by_id["GR-NRG-S434"]["evses"][0])
    assert evse_974["uid"] == "974"
    by_id["GR-NRG-S10"]["evses"].append(evse_974)  # now at two NRG locations, both AVAILABLE
    row = rows(run(dynamic=dynamic))["NRG"]
    assert (row.duplicate_uids, row.conflicting_uids) == (1, 0)


def test_status_is_stripped_and_upper_cased_before_it_is_compared():
    snap = Snapshot(
        points=(
            point("A", "L1", status="available"),
            point("A", "L2", status=" AVAILABLE "),
            point("B", "L1", status="AVAILABLE"),
            point("B", "L2", status=None),  # a missing status is its own value
            point("C", "L1", status="AVAILABLE"),
            point("C", "L2", status="  "),  # blank after stripping: the same as missing
            point("D", "L1", status=None),
            point("D", "L2", status=" "),
        ),
        unpublished_locations=0,
        unmatched_locations=0,
        static_only_locations=0,
    )
    (row,) = measure(snap, NOW).operators
    assert (row.duplicate_uids, row.conflicting_uids) == (4, 2)


# h. DC share as context


def test_dc_share_joins_power_type_on_the_connector_key(result):
    by_operator = rows(result)
    assert (by_operator["LDL"].dc_connectors, by_operator["LDL"].matched_connectors) == (10, 15)
    assert (by_operator["NRG"].dc_connectors, by_operator["NRG"].matched_connectors) == (6, 27)
    assert (by_operator["PPC"].dc_connectors, by_operator["PPC"].matched_connectors) == (8, 82)
    assert by_operator["LDL"].dc_share == pytest.approx(10 / 15)


def test_unmatched_connectors_are_left_out_of_the_dc_share():
    snap = Snapshot(
        points=(
            point(
                "A",
                connectors=(
                    Connector("1", False, "DC"),
                    Connector("2", False, "AC_3_PHASE"),
                    Connector("3", False, None),
                ),
            ),
        ),
        unpublished_locations=0,
        unmatched_locations=0,
        static_only_locations=0,
    )
    (row,) = measure(snap, NOW).operators
    assert (row.unmatched_connectors, row.matched_connectors, row.dc_connectors) == (1, 2, 1)
    assert row.dc_share == pytest.approx(1 / 2)


def test_operator_with_no_matched_connector_has_no_dc_share():
    snap = Snapshot(
        points=(point("A", connectors=(Connector("1", False, None),)),),
        unpublished_locations=0,
        unmatched_locations=0,
        static_only_locations=0,
    )
    (row,) = measure(snap, NOW).operators
    assert row.dc_share is None


# Golden: every figure `main` produced from the real fixture, before the feed module existed

STALE_TABLE = [  # operator, charge points, stale, unknown, share
    ("JLT", 2, 2, 0, 1.0),
    ("NRG", 26, 16, 0, 0.6153846153846154),
    ("PPC", 78, 8, 0, 0.10256410256410256),
    ("LDL", 18, 0, 0, 0.0),
    ("WAV", 1, 0, 0, 0.0),
]
OPERATOR_ROWS = [  # every OperatorMeasures field, in field order
    ("PPC", 78, 8, 0, 0.08805555555555555, 142.33183333333335, 16, 82, 4, 8, 4, 8, 0),
    ("NRG", 26, 16, 0, 50.76901055555555, 4518.361647222222, 25, 27, 25, 0, 0, 6, 0),
    ("LDL", 18, 0, 0, 0.05138888888888889, 0.05138888888888889, 1, 18, 0, 0, 0, 10, 3),
    ("JLT", 2, 2, 0, 41.47819444444444, 41.47830555555556, 2, 2, 0, 0, 0, 0, 0),
    ("WAV", 1, 0, 0, 5.724166666666667, 5.724166666666667, 1, 1, 1, 0, 0, 0, 0),
]
NATIONAL_ROW = (  # new with the national row: no figure of `main` to equal
    ("All operators", 125, 26, 0, 0.3269444444444444, 473.23583333333335)
    + (45, 130, 30, 8, 4, 24, 3)
)


def assert_rows(got, expected):
    assert [row[0] for row in got] == [row[0] for row in expected]
    for have, want in zip(got, expected, strict=True):
        assert have[1:] == pytest.approx(want[1:], rel=1e-12), want[0]


def test_golden_real_fixture_figures_equal_those_of_main(result):
    table = [
        (t.operator, t.charge_points, t.stale, t.unknown, t.stale_share)
        for t in by_stale_share(result.operators)
    ]
    assert_rows(table, STALE_TABLE)
    fields = [f.name for f in dataclasses.fields(OperatorMeasures)]
    assert len(fields) == 13
    national = result.national
    assert national.operator == "All operators"
    assert tuple(getattr(national, name) for name in fields)[1:] == pytest.approx(
        NATIONAL_ROW[1:], rel=1e-12
    )
    assert national.stale_share == pytest.approx(0.208, rel=1e-12)
    got = [tuple(getattr(row, name) for name in fields) for row in result.operators]
    assert_rows(got, OPERATOR_ROWS)
    assert (result.unpublished_locations, result.unmatched_locations) == (2, 1)
    assert result.static_only_locations == 0
    assert sum(row.charge_points for row in result.operators) == 125


# The national row, from the same code over all points


def test_national_share_is_total_stale_over_total_known_not_a_mean_of_shares():
    stale_at = NOW - timedelta(days=3)
    big = [point("B0", operator="BIG", last_updated=stale_at)]
    big += [point(f"B{n}", operator="BIG") for n in range(1, 10)]  # 1 stale of 10
    small = [point("S1", operator="SMALL", last_updated=stale_at)]  # 1 stale of 1
    result = measure(snapshot_from(*big, *small), NOW)
    assert {r.operator: r.stale_share for r in result.operators} == {"BIG": 0.1, "SMALL": 1.0}
    assert result.national.stale_share == pytest.approx(2 / 11)


def test_national_unknowns_stay_out_of_the_share_denominator():
    points = [
        point("A", operator="X", last_updated=NOW - timedelta(days=2)),
        point("B", operator="X", last_updated=None),
        point("C", operator="Y", last_updated=None),
        point("D", operator="Y"),
    ]
    national = measure(snapshot_from(*points), NOW).national
    assert (national.charge_points, national.known, national.unknown) == (4, 2, 2)
    assert national.stale_share == pytest.approx(1 / 2)


def test_national_median_and_p90_run_over_all_points_not_over_operator_figures():
    points = [point(f"A{n}", operator="X", last_updated=NOW - timedelta(hours=n)) for n in (1, 2)]
    points += [point("B1", operator="Y", last_updated=NOW - timedelta(hours=100))]
    result = measure(snapshot_from(*points), NOW)
    assert result.national.median_age_hours == pytest.approx(2.0)  # median of 1, 2, 100
    assert result.national.p90_age_hours == pytest.approx(80.4)  # inclusive quantile of 1, 2, 100


def test_national_distinct_stamps_count_an_instant_shared_by_two_operators_once():
    shared = NOW - timedelta(hours=3)
    points = [
        point("A", operator="X", last_updated=shared),
        point("B", operator="Y", last_updated=shared),
        point("C", operator="Y", last_updated=NOW - timedelta(hours=4)),
    ]
    result = measure(snapshot_from(*points), NOW)
    assert sum(r.distinct_timestamps for r in result.operators) == 3
    assert result.national.distinct_timestamps == 2


def test_national_duplicates_are_keyed_by_operator_and_uid():
    # uid "U" is a duplicate with conflicting statuses at X and, separately, at Y: that is two
    # duplicates and two conflicts. Keyed by uid alone the four points merge into one of each.
    points = [
        point("U", "L1", "X", status="AVAILABLE"),
        point("U", "L2", "X", status="CHARGING"),
        point("U", "L3", "Y", status="AVAILABLE"),
        point("U", "L4", "Y", status="CHARGING"),
    ]
    result = measure(snapshot_from(*points), NOW)
    assert [(r.duplicate_uids, r.conflicting_uids) for r in result.operators] == [(1, 1), (1, 1)]
    assert (result.national.duplicate_uids, result.national.conflicting_uids) == (2, 2)


def test_a_uid_at_one_location_of_each_of_two_operators_is_no_national_duplicate():
    points = [point("U", "L1", "X"), point("U", "L2", "Y")]
    result = measure(snapshot_from(*points), NOW)
    assert (result.national.duplicate_uids, result.national.conflicting_uids) == (0, 0)


def test_national_row_of_an_empty_snapshot_has_no_shares():
    result = measure(snapshot_from(), NOW)
    assert result.operators == ()
    national = result.national
    assert (national.charge_points, national.stale, national.connectors) == (0, 0, 0)
    assert national.median_age_hours is None
    assert national.p90_age_hours is None


# Invariants between the operators' rows and the national row


def assert_operators_sum_to_national(result: Measures) -> None:
    for name in (
        "charge_points",
        "stale",
        "unknown",
        "connectors",
        "tariffed_connectors",
        "duplicate_uids",
        "conflicting_uids",
        "dc_connectors",
        "unmatched_connectors",
    ):
        total = sum(getattr(row, name) for row in result.operators)
        assert total == getattr(result.national, name), name


def assert_counts_are_consistent(result: Measures) -> None:
    for row in (*result.operators, result.national):
        assert row.stale + row.unknown <= row.charge_points, row.operator
        assert row.tariffed_connectors <= row.connectors, row.operator
        assert row.unmatched_connectors <= row.connectors, row.operator
        assert row.conflicting_uids <= row.duplicate_uids, row.operator


def test_operator_counts_sum_to_the_national_row_on_the_real_fixture(result):
    assert_operators_sum_to_national(result)
    assert_counts_are_consistent(result)


def test_the_invariants_hold_when_a_uid_is_shared_across_operators_and_stamps_are_unknown():
    points = [
        point("U", "L1", "X", status="AVAILABLE", connectors=(Connector("1", True, "DC"),)),
        point("U", "L2", "X", status="CHARGING", connectors=(Connector("1", False, None),)),
        point("U", "L3", "Y", status="AVAILABLE", last_updated=None),
        point("U", "L4", "Y", status="CHARGING", connectors=(Connector(None, False, "AC"),)),
        point("V", "L5", "Y", last_updated=NOW - timedelta(days=5)),
    ]
    result = measure(snapshot_from(*points), NOW)
    assert_operators_sum_to_national(result)
    assert_counts_are_consistent(result)
    assert (result.national.duplicate_uids, result.national.conflicting_uids) == (2, 2)
    assert (result.national.stale, result.national.unknown) == (1, 1)


def test_shares_are_none_on_zero_denominators():
    only_unknown = point("A", last_updated=None)  # no connectors
    row = measure(snapshot_from(only_unknown), NOW).national
    assert row.known == 0
    assert row.stale_share is None
    assert row.timestamps_per_evse is None
    assert row.median_age_hours is None
    assert row.p90_age_hours is None
    assert row.tariff_coverage is None  # no connectors
    assert row.dc_share is None  # no matched connectors


def test_a_custom_threshold_changes_what_is_stale():
    points = [point("A", last_updated=NOW - timedelta(hours=2)), point("B")]
    assert measure(snapshot_from(*points), NOW).national.stale == 0
    assert measure(snapshot_from(*points), NOW, threshold=timedelta(hours=1)).national.stale == 1


def test_the_location_counts_are_passed_through_from_the_snapshot():
    snap = Snapshot(
        (point("A"),), unpublished_locations=3, unmatched_locations=2, static_only_locations=1
    )
    result = measure(snap, NOW)
    assert (result.unpublished_locations, result.unmatched_locations) == (3, 2)
    assert result.static_only_locations == 1


def test_operators_of_equal_size_are_ordered_by_name():
    points = [point("A", operator="ZED"), point("B", operator="ABC"), point("C", operator="MID")]
    result = measure(snapshot_from(*points), NOW)
    assert [row.operator for row in result.operators] == ["ABC", "MID", "ZED"]


def test_a_repeated_wall_clock_in_one_zone_is_two_instants():
    # Athens leaves summer time on 2026-10-25: 03:30 happens twice, at +03:00 and at +02:00.
    athens = ZoneInfo("Europe/Athens")
    first = datetime(2026, 10, 25, 3, 30, tzinfo=athens, fold=0)
    second = datetime(2026, 10, 25, 3, 30, tzinfo=athens, fold=1)
    now = datetime(2026, 10, 26, 3, 0, tzinfo=athens)
    assert first.utcoffset() != second.utcoffset()
    points = [point("A", last_updated=first), point("B", last_updated=second)]
    (row,) = measure(snapshot_from(*points), now).operators
    ages = sorted(
        (now.astimezone(UTC) - s.astimezone(UTC)).total_seconds() / 3600 for s in (first, second)
    )
    assert ages == [23.5, 24.5]
    assert row.distinct_timestamps == 2
    assert row.stale == 1
    assert row.median_age_hours == pytest.approx(24.0)
