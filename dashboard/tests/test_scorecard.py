"""Scorecard over a real fixture trimmed from one capture of both feeds.

The fixture is plain JSON under ``tests/fixtures/`` (see ``SOURCE.md``); each test zips it in
memory with a BOM, as served. Expected figures were counted from the fixture records, and
several tests recount them from the JSON directly. No test touches the network.
"""

import copy
import io
import json
import statistics
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from scorecard import Scorecard, build_scorecard, has_tariff
from stale import parse_registry, parse_snapshot, parse_timestamp, stale_share_by_operator

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 6, 6, 8, 10, tzinfo=UTC)  # capture time, from SOURCE.md
UNPUBLISHED = {"GR-PPC-Scs32624-L", "GR-NRG-S16"}
DYNAMIC_ONLY = "GR-LDL-S38393180"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def as_zip(document: dict, name: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, json.dumps(document).encode("utf-8-sig"))
    return buffer.getvalue()


def score(
    dynamic: dict | None = None, static: dict | None = None, now: datetime = NOW
) -> Scorecard:
    return build_scorecard(
        as_zip(dynamic or load("dynamic.json"), "GR.IDRO.dynamic.data.latest.json"),
        as_zip(static or load("static.json"), "GR.IDRO.static.data.latest.json"),
        now,
    )


@pytest.fixture(scope="module")
def card() -> Scorecard:
    return score()


def rows(card: Scorecard) -> dict:
    return {row.operator: row for row in card.rows}


def published_locations(operator: str) -> list[dict]:
    return [
        loc
        for loc in load("dynamic.json")["Locations"]
        if loc["party_id"] == operator and loc["id"] not in UNPUBLISHED
    ]


# The fixture itself


def test_fixture_is_plain_json_and_small():
    total = sum(p.stat().st_size for p in FIXTURES.glob("*.json"))
    assert total < 300_000
    assert not list(FIXTURES.glob("*.zip"))


def test_static_fixture_keeps_only_the_fields_read():
    for location in load("static.json")["Locations"]:
        assert set(location) == {"id", "publish", "evses"}
        for evse in location["evses"]:
            assert set(evse) == {"uid", "connectors"}
            for connector in evse["connectors"]:
                assert set(connector) == {"id", "power_type"}


def test_dynamic_feed_has_no_publish_key():
    assert all("publish" not in loc for loc in load("dynamic.json")["Locations"])


# Data rules


def test_unpublished_locations_are_dropped_and_counted(card):
    assert card.unpublished_locations == 2
    ppc = rows(card)["PPC"]
    # GR-PPC-Scs32624-L holds six EVSEs, all frozen since February; none may count.
    assert ppc.charge_points == sum(len(loc["evses"]) for loc in published_locations("PPC"))
    assert ppc.charge_points == 78
    assert rows(card)["NRG"].charge_points == 26


def test_dynamic_only_location_is_kept_and_counted(card):
    assert card.unmatched_locations == 1
    ldl = rows(card)["LDL"]
    assert ldl.charge_points == 18  # 15 at matched locations, 3 at the dynamic-only one
    assert ldl.unmatched_connectors == 3


def test_grain_is_location_and_uid(card):
    # GR-PPC-E0000001996-1 sits at two PPC locations: two charge points, not one.
    by_location = {loc["id"]: loc for loc in load("dynamic.json")["Locations"]}
    holders = [
        lid
        for lid, loc in by_location.items()
        if any(e["uid"] == "GR-PPC-E0000001996-1" for e in loc["evses"])
    ]
    assert sorted(holders) == ["GR-PPC-Scs32693-L", "GR-PPC-Scs43190-L"]
    pairs = {(loc["id"], e["uid"]) for loc in published_locations("PPC") for e in loc["evses"]}
    assert rows(card)["PPC"].charge_points == len(pairs)
    assert len(pairs) > len({uid for _, uid in pairs})


def test_operators_are_party_ids_largest_first(card):
    assert [row.operator for row in card.rows] == ["PPC", "NRG", "LDL", "JLT", "WAV"]


def test_static_status_is_ignored():
    static = load("static.json")
    for location in static["Locations"]:
        location["status"] = "Out of order"
        for evse in location["evses"]:
            evse["status"] = "REMOVED"
    assert score(static=static) == score()


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        build_scorecard(
            as_zip(load("dynamic.json"), "d.json"),
            as_zip(load("static.json"), "s.json"),
            NOW.replace(tzinfo=None),
        )


# a. Stale share, median and p90 age


def test_stale_share_matches_a_recount(card):
    for row in card.rows:
        stamps = [
            parse_timestamp(e["last_updated"])
            for loc in published_locations(row.operator)
            for e in loc["evses"]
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
        (NOW - parse_timestamp(e["last_updated"])).total_seconds() / 3600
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
    dynamic, static = load("dynamic.json"), load("static.json")
    points = parse_snapshot(as_zip(dynamic, "d.json"), parse_registry(as_zip(static, "s.json")))
    page = {s.operator: s for s in stale_share_by_operator(points.points, now)}
    card = score(now=now)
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


def test_unreadable_timestamps_are_unknown_and_left_out():
    dynamic = load("dynamic.json")
    ldl = next(loc for loc in dynamic["Locations"] if loc["id"] == "GR-LDL-S18684219")
    ldl["evses"][0]["last_updated"] = "Good state"
    del ldl["evses"][1]["last_updated"]
    row = rows(score(dynamic=dynamic))["LDL"]
    assert (row.charge_points, row.unknown, row.known) == (18, 2, 16)
    assert row.stale_share == 0
    assert row.distinct_timestamps == 1
    assert row.timestamps_per_evse == pytest.approx(1 / 16)


def test_median_and_p90_leave_unknowns_out():
    dynamic = load("dynamic.json")
    nrg = next(loc for loc in dynamic["Locations"] if loc["id"] == "GR-NRG-S10")
    nrg["evses"][0]["last_updated"] = "Good state"
    del nrg["evses"][1]["last_updated"]
    ages = [
        (NOW - parse_timestamp(e["last_updated"])).total_seconds() / 3600
        for loc in dynamic["Locations"]
        if loc["party_id"] == "NRG" and loc["id"] not in UNPUBLISHED
        for e in loc["evses"]
        if parse_timestamp(e.get("last_updated")) is not None
    ]
    assert len(ages) == 24
    row = rows(score(dynamic=dynamic))["NRG"]
    assert row.unknown == 2
    assert row.median_age_hours == pytest.approx(statistics.median(ages))
    assert row.p90_age_hours == pytest.approx(
        statistics.quantiles(ages, n=10, method="inclusive")[-1]
    )
    assert row.median_age_hours != pytest.approx(rows(score())["NRG"].median_age_hours)


# b. Distinct last_updated per EVSE


def test_bulk_stamping_shows_in_distinct_timestamps(card):
    ldl, nrg, ppc = rows(card)["LDL"], rows(card)["NRG"], rows(card)["PPC"]
    assert ldl.distinct_timestamps == 1
    assert ldl.timestamps_per_evse == pytest.approx(1 / 18)
    # NRG stamps per EVSE; only uids 974 and 975 at GR-NRG-S434 share one value.
    assert nrg.distinct_timestamps == 25
    assert ppc.distinct_timestamps == 16


def test_same_instant_in_two_formats_counts_once():
    dynamic = load("dynamic.json")
    ldl = next(loc for loc in dynamic["Locations"] if loc["id"] == "GR-LDL-S18684219")
    ldl["evses"][0]["last_updated"] = "2026-12-06T08:05:05+02:00"
    assert rows(score(dynamic=dynamic))["LDL"].distinct_timestamps == 1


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


def test_has_tariff_reads_both_modes_of_the_feed():
    connectors = [
        c
        for loc in load("dynamic.json")["Locations"]
        for e in loc["evses"]
        for c in e["connectors"]
    ]
    with_list = next(c for c in connectors if "_openapiTariffs" in c)
    without = next(c for c in connectors if "_openapiTariffs" not in c)
    assert has_tariff(with_list)
    assert not has_tariff(without)
    assert not has_tariff({**with_list, "_openapiTariffs": []})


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
        for loc in load("dynamic.json")["Locations"]
        if any(e["uid"] == "974" for e in loc["evses"])
    }
    assert holders == {"JLT", "NRG", "WAV"}
    for operator in ("JLT", "NRG", "WAV", "LDL"):
        row = rows(card)[operator]
        assert (row.duplicate_uids, row.conflicting_uids) == (0, 0)


def test_same_uid_at_two_locations_of_one_operator_counts():
    dynamic = load("dynamic.json")
    by_id = {loc["id"]: loc for loc in dynamic["Locations"]}
    evse_974 = copy.deepcopy(by_id["GR-NRG-S434"]["evses"][0])
    assert evse_974["uid"] == "974"
    by_id["GR-NRG-S10"]["evses"].append(evse_974)  # now at two NRG locations, both AVAILABLE
    row = rows(score(dynamic=dynamic))["NRG"]
    assert (row.duplicate_uids, row.conflicting_uids) == (1, 0)


def test_unpublished_location_does_not_make_a_duplicate():
    static = load("static.json")
    for location in static["Locations"]:
        if location["id"] == "GR-PPC-Scs43190-L":
            location["publish"] = False
    row = rows(score(static=static))["PPC"]
    assert (row.duplicate_uids, row.conflicting_uids) == (0, 0)


# h. DC share as context


def test_dc_share_joins_power_type_on_the_connector_key(card):
    by_operator = rows(card)
    assert (by_operator["LDL"].dc_connectors, by_operator["LDL"].matched_connectors) == (10, 15)
    assert (by_operator["NRG"].dc_connectors, by_operator["NRG"].matched_connectors) == (6, 27)
    assert (by_operator["PPC"].dc_connectors, by_operator["PPC"].matched_connectors) == (8, 82)
    assert by_operator["LDL"].dc_share == pytest.approx(10 / 15)


def test_dc_share_matches_a_recount_from_the_static_file(card):
    power = {
        (loc["id"], e["uid"], c["id"]): c["power_type"]
        for loc in load("static.json")["Locations"]
        for e in loc["evses"]
        for c in e["connectors"]
    }
    for row in card.rows:
        keys = [
            (loc["id"], e["uid"], c["id"])
            for loc in published_locations(row.operator)
            for e in loc["evses"]
            for c in e["connectors"]
        ]
        assert row.unmatched_connectors == sum(1 for k in keys if k not in power)
        assert row.dc_connectors == sum(1 for k in keys if power.get(k) == "DC")


def test_join_strips_the_dynamic_uid():
    dynamic = load("dynamic.json")
    ldl = next(loc for loc in dynamic["Locations"] if loc["id"] == "GR-LDL-S18684219")
    for evse in ldl["evses"]:
        evse["uid"] = f"  {evse['uid']}\n"
    row = rows(score(dynamic=dynamic))["LDL"]
    assert (row.dc_connectors, row.unmatched_connectors) == (10, 3)


def test_join_covers_every_connector_but_the_dynamic_only_location(card):
    assert card.connectors == 130
    assert card.unmatched_connectors == 3


def test_unmatched_connectors_are_never_guessed():
    static = load("static.json")
    ldl = next(loc for loc in static["Locations"] if loc["id"] == "GR-LDL-S18684219")
    ldl["evses"][0]["connectors"][0]["power_type"] = None
    ldl["evses"][1]["connectors"].clear()
    row = rows(score(static=static))["LDL"]
    assert row.unmatched_connectors == 5
    assert row.matched_connectors == 13
    assert row.dc_connectors + row.unmatched_connectors <= row.connectors


def test_conflicting_power_types_count_as_unmatched():
    static = load("static.json")
    ldl = next(loc for loc in static["Locations"] if loc["id"] == "GR-LDL-S18684219")
    evse = ldl["evses"][0]
    twin = copy.deepcopy(evse)
    old = twin["connectors"][0]["power_type"]
    twin["connectors"][0]["power_type"] = "AC_3_PHASE" if old == "DC" else "DC"
    ldl["evses"].append(twin)
    assert rows(score(static=static))["LDL"].unmatched_connectors == 4
