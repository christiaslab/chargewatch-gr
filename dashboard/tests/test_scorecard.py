"""Scorecard over a real fixture trimmed from one capture of both feeds.

The fixture is plain JSON under ``tests/fixtures/`` (see ``SOURCE.md``); each test reads it
through ``read_snapshot``. The data rules are tested in ``test_snapshot.py``; this file tests
the measurements. Expected figures were counted from the fixture records, and several tests
recount them from the JSON directly. No test touches the network.
"""

import copy
import dataclasses
import statistics
from datetime import UTC, datetime, timedelta, timezone

import pytest
from conftest import REAL_NOW as NOW
from conftest import load_fixture, real_dynamic_zip, real_static_zip
from scorecard import OperatorScore, Scorecard, build_scorecard
from snapshot import ChargePoint, Connector, Snapshot, read_snapshot, read_static
from stale import national_stale_share, stale_share_by_operator

UNPUBLISHED = {"GR-PPC-Scs32624-L", "GR-NRG-S16"}


def ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def snapshot_of(dynamic: dict | None = None, static: dict | None = None) -> Snapshot:
    return read_snapshot(real_dynamic_zip(dynamic), read_static(real_static_zip(static)))


def score(
    dynamic: dict | None = None, static: dict | None = None, now: datetime = NOW
) -> Scorecard:
    return build_scorecard(snapshot_of(dynamic, static), now)


@pytest.fixture(scope="module")
def card() -> Scorecard:
    return score()


def rows(card: Scorecard) -> dict:
    return {row.operator: row for row in card.rows}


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


# What the scorecard carries from the snapshot


def test_rows_are_largest_network_first_and_carry_the_location_counts(card):
    assert [row.operator for row in card.rows] == ["PPC", "NRG", "LDL", "JLT", "WAV"]
    assert (card.unpublished_locations, card.unmatched_locations) == (2, 1)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        build_scorecard(snapshot_of(), NOW.replace(tzinfo=None))


# a. Stale share, median and p90 age


def test_stale_share_matches_a_recount(card):
    for row in card.rows:
        stamps = [
            ts(e["last_updated"]) for loc in published_locations(row.operator) for e in loc["evses"]
        ]
        assert row.unknown == 0
        assert row.stale == sum(1 for s in stamps if NOW - s > timedelta(days=1))


def test_stale_share_figures(card):
    ppc, nrg, ldl = rows(card)["PPC"], rows(card)["NRG"], rows(card)["LDL"]
    assert (ppc.stale, ppc.known) == (8, 78)
    assert ppc.stale_share == pytest.approx(8 / 78)
    assert (nrg.stale, nrg.known) == (16, 26)
    assert ldl.stale_share == 0


def test_median_and_p90_age(card):
    ppc, nrg, ldl = rows(card)["PPC"], rows(card)["NRG"], rows(card)["LDL"]
    assert ppc.median_age_hours == pytest.approx(0.0880556, abs=1e-6)
    assert ppc.p90_age_hours == pytest.approx(142.3318333, abs=1e-6)
    assert nrg.median_age_hours == pytest.approx(50.7690106, abs=1e-6)
    assert nrg.p90_age_hours == pytest.approx(4518.3616472, abs=1e-6)
    # Every LDL EVSE carries 06:05:05, 3 min 5 s before the capture.
    assert ldl.median_age_hours == pytest.approx(185 / 3600)
    assert ldl.p90_age_hours == pytest.approx(185 / 3600)


def test_p90_uses_inclusive_quantiles(card):
    ages = [
        (NOW - ts(e["last_updated"])).total_seconds() / 3600
        for loc in published_locations("NRG")
        for e in loc["evses"]
    ]
    expected = statistics.quantiles(ages, n=10, method="inclusive")[-1]
    assert rows(card)["NRG"].p90_age_hours == pytest.approx(expected)


def test_single_charge_point_p90_is_its_age(card):
    wav = rows(card)["WAV"]
    assert wav.charge_points == 1
    assert wav.p90_age_hours == wav.median_age_hours == pytest.approx(5.7241667, abs=1e-6)


@pytest.mark.parametrize(
    "now",
    [
        NOW,
        datetime(2026, 12, 7, 6, 5, 5, tzinfo=UTC),  # every LDL stamp exactly 24 h old
        datetime(2026, 12, 7, 6, 5, 6, tzinfo=UTC),  # one second past
    ],
)
def test_stale_counts_equal_the_stale_share_page(now):
    snap = snapshot_of()
    page = {s.operator: s for s in stale_share_by_operator(snap.points, now)}
    card = build_scorecard(snap, now)
    assert {row.operator for row in card.rows} == set(page)
    for row in card.rows:
        expected = page[row.operator]
        assert (row.charge_points, row.stale, row.unknown) == (
            expected.charge_points,
            expected.stale,
            expected.unknown,
        )


def test_24_hour_boundary_is_not_stale():
    ldl_at = {
        now: rows(score(now=now))["LDL"].stale
        for now in (
            datetime(2026, 12, 7, 6, 5, 5, tzinfo=UTC),
            datetime(2026, 12, 7, 6, 5, 6, tzinfo=UTC),
        )
    }
    assert list(ldl_at.values()) == [0, 18]


def test_unknown_timestamps_are_counted_and_left_out_of_the_share_and_stamps():
    recent = NOW - timedelta(minutes=5)
    points = [point(f"K{n}", last_updated=recent) for n in range(16)]
    points += [point("U1", last_updated=None), point("U2", last_updated=None)]
    (row,) = build_scorecard(snapshot_from(*points), NOW).rows
    assert (row.charge_points, row.unknown, row.known) == (18, 2, 16)
    assert row.stale_share == 0
    assert row.distinct_timestamps == 1
    assert row.timestamps_per_evse == pytest.approx(1 / 16)


def test_median_and_p90_leave_unknowns_out():
    known = [point(f"K{n}", last_updated=NOW - timedelta(hours=n)) for n in range(1, 11)]
    unknown = [point("U1", last_updated=None), point("U2", last_updated=None)]
    (row,) = build_scorecard(snapshot_from(*known, *unknown), NOW).rows
    assert row.unknown == 2
    assert row.median_age_hours == pytest.approx(5.5)
    assert row.p90_age_hours == pytest.approx(9.1)  # inclusive quantile of 1..10


# b. Distinct last_updated per EVSE


def test_bulk_stamping_shows_in_distinct_timestamps(card):
    ldl, nrg, ppc = rows(card)["LDL"], rows(card)["NRG"], rows(card)["PPC"]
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
    (row,) = build_scorecard(snapshot_from(*points), NOW).rows
    assert row.distinct_timestamps == 1


# c. Tariff coverage


def test_tariff_coverage(card):
    by_operator = rows(card)
    assert (by_operator["NRG"].tariffed_connectors, by_operator["NRG"].connectors) == (25, 27)
    assert (by_operator["PPC"].tariffed_connectors, by_operator["PPC"].connectors) == (4, 82)
    assert by_operator["LDL"].tariff_coverage == 0
    assert by_operator["WAV"].tariff_coverage == 1


def test_tariff_coverage_matches_a_recount(card):
    for row in card.rows:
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
    (row,) = build_scorecard(snap, NOW).rows
    assert (row.connectors, row.tariffed_connectors) == (2, 1)
    assert (row.unmatched_connectors, row.dc_connectors) == (1, 1)


# d. Duplicate uids and conflicting status


def test_duplicate_uids_within_one_operator(card):
    ppc = rows(card)["PPC"]
    # Six GR-PPC-E0000001996-* and two GR-PPC-E0000002115-* sit at both PPC locations;
    # 1996-2, 1996-6, 2115-1 and 2115-2 report a different status at each.
    assert (ppc.duplicate_uids, ppc.conflicting_uids) == (8, 4)


def test_uid_shared_across_operators_is_not_a_duplicate(card):
    # uid 974 sits at a JLT, an NRG and a WAV location with differing status: a collision
    # of short uids across operators, not one charger listed twice (ruling 2026-12-06).
    holders = {
        loc["party_id"]
        for loc in load_fixture("dynamic.json")["Locations"]
        if any(e["uid"] == "974" for e in loc["evses"])
    }
    assert holders == {"JLT", "NRG", "WAV"}
    for operator in ("JLT", "NRG", "WAV", "LDL"):
        row = rows(card)[operator]
        assert (row.duplicate_uids, row.conflicting_uids) == (0, 0)


def test_same_uid_at_two_locations_of_one_operator_counts():
    dynamic = load_fixture("dynamic.json")
    by_id = {loc["id"]: loc for loc in dynamic["Locations"]}
    evse_974 = copy.deepcopy(by_id["GR-NRG-S434"]["evses"][0])
    assert evse_974["uid"] == "974"
    by_id["GR-NRG-S10"]["evses"].append(evse_974)  # now at two NRG locations, both AVAILABLE
    row = rows(score(dynamic=dynamic))["NRG"]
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
    (row,) = build_scorecard(snap, NOW).rows
    assert (row.duplicate_uids, row.conflicting_uids) == (4, 2)


# h. DC share as context


def test_dc_share_joins_power_type_on_the_connector_key(card):
    by_operator = rows(card)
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
    (row,) = build_scorecard(snap, NOW).rows
    assert (row.unmatched_connectors, row.matched_connectors, row.dc_connectors) == (1, 2, 1)
    assert row.dc_share == pytest.approx(1 / 2)


def test_operator_with_no_matched_connector_has_no_dc_share():
    snap = Snapshot(
        points=(point("A", connectors=(Connector("1", False, None),)),),
        unpublished_locations=0,
        unmatched_locations=0,
        static_only_locations=0,
    )
    (row,) = build_scorecard(snap, NOW).rows
    assert row.dc_share is None


# Golden: every figure `main` produced from the real fixture, before the feed module existed

STALE_TABLE = [  # operator, charge points, stale, unknown, share
    ("JLT", 2, 2, 0, 1.0),
    ("NRG", 26, 16, 0, 0.6153846153846154),
    ("PPC", 78, 8, 0, 0.10256410256410256),
    ("LDL", 18, 0, 0, 0.0),
    ("WAV", 1, 0, 0, 0.0),
]
SCORECARD_ROWS = [  # every OperatorScore field, in field order
    ("PPC", 78, 8, 0, 0.08805555555555555, 142.33183333333335, 16, 82, 4, 8, 4, 8, 0),
    ("NRG", 26, 16, 0, 50.76901055555555, 4518.361647222222, 25, 27, 25, 0, 0, 6, 0),
    ("LDL", 18, 0, 0, 0.05138888888888889, 0.05138888888888889, 1, 18, 0, 0, 0, 10, 3),
    ("JLT", 2, 2, 0, 41.47819444444444, 41.47830555555556, 2, 2, 0, 0, 0, 0, 0),
    ("WAV", 1, 0, 0, 5.724166666666667, 5.724166666666667, 1, 1, 1, 0, 0, 0, 0),
]


def assert_rows(got, expected):
    assert [row[0] for row in got] == [row[0] for row in expected]
    for have, want in zip(got, expected, strict=True):
        assert have[1:] == pytest.approx(want[1:], rel=1e-12), want[0]


def test_golden_real_fixture_figures_equal_those_of_main():
    snap = snapshot_of()
    table = [
        (t.operator, t.charge_points, t.stale, t.unknown, t.share)
        for t in stale_share_by_operator(snap.points, NOW)
    ]
    assert_rows(table, STALE_TABLE)
    national = national_stale_share(snap.points, NOW)
    assert (national.charge_points, national.stale, national.unknown) == (125, 26, 0)
    assert national.share == pytest.approx(0.208, rel=1e-12)

    card = build_scorecard(snap, NOW)
    fields = [f.name for f in dataclasses.fields(OperatorScore)]
    assert len(fields) == 13
    got = [tuple(getattr(row, name) for name in fields) for row in card.rows]
    assert_rows(got, SCORECARD_ROWS)
    assert (snap.unpublished_locations, snap.unmatched_locations) == (2, 1)
    assert (card.unpublished_locations, card.unmatched_locations) == (2, 1)
    assert len(snap.points) == 125
