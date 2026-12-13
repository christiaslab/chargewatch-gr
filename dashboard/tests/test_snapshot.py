"""The feed-reading rules: publish filter, grain, static join, timestamps and fail-closed checks.

Every data rule of the project has its test here and nowhere else. The synthetic feed pair
comes from ``feeds.py``; the real-fixture tests at the end read the trimmed capture under
``fixtures/`` (see ``SOURCE.md``). No test touches the network.
"""

import copy
import dataclasses
import io
import pickle
import zipfile
import zlib
from datetime import UTC, datetime, timedelta

import pytest
from feeds import (
    FIXTURES,
    dynamic_document,
    dynamic_zip,
    evse,
    iso,
    load_fixture,
    real_dynamic_zip,
    real_static_zip,
    static_locations,
    static_zip,
    zip_document,
)
from snapshot import (
    ChargePoint,
    Connector,
    DisjointFeedsError,
    Snapshot,
    SnapshotError,
    StaticFile,
    read_snapshot,
    read_static,
)

STATIC = read_static(static_zip())


def read(document: dict | None = None, locations: list[dict] | None = None) -> Snapshot:
    """The synthetic dynamic document read against a synthetic static file."""
    static = STATIC if locations is None else read_static(static_zip(locations))
    return read_snapshot(dynamic_zip(document), static)


def only(locations: list[dict]) -> dict:
    return {"Locations": locations}


def by_uid(snap: Snapshot) -> dict[str, ChargePoint]:
    return {p.evse_uid: p for p in snap.points}


@pytest.fixture
def snap() -> Snapshot:
    return read()


def test_bom_json_inside_zip_parses(snap):
    assert snap.points
    assert all(isinstance(p, ChargePoint) for p in snap.points)


def test_unpublished_location_is_excluded(snap):
    assert "BLK" not in {p.operator for p in snap.points}
    assert "BLK-L1" not in {p.location_id for p in snap.points}


def test_grain_is_location_and_uid(snap):
    keys = [(p.location_id, p.evse_uid) for p in snap.points]
    assert len(keys) == len(set(keys))
    shared = [p for p in snap.points if p.evse_uid == "GR-SHARED-1"]
    assert {p.location_id for p in shared} == {"NRG-L1", "NRG-L2"}
    assert sum(1 for p in snap.points if p.evse_uid == "PPC-1") == 1


def test_operator_is_location_party_id(snap):
    assert {p.operator for p in snap.points} == {"PPC", "NRG"}


def test_location_without_party_id_has_a_placeholder_operator():
    snap = read(only([{"id": "PPC-L1", "evses": [evse("A", None)]}]))
    assert [p.operator for p in snap.points] == ["(none)"]


def test_status_is_the_dynamic_feeds_value_as_served():
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [evse("A", None, " available "), evse("B", None, None)],
            }
        ]
    )
    points = by_uid(read(document))
    assert points["A"].status == " available "
    assert points["B"].status is None


# Timestamps


def test_missing_or_unparseable_last_updated_is_unknown(snap):
    points = by_uid(snap)
    assert points["PPC-4"].last_updated is None
    assert points["PPC-5"].last_updated is None


def test_timestamps_are_aware_utc_and_naive_means_utc():
    values = {
        "A": "2026-12-06T08:05:05+02:00",
        "B": "2026-12-06T06:05:05",
        "C": "2026-12-06T06:05:05Z",
        "D": "",
        "E": 12345,
    }
    document = only(
        [{"id": "PPC-L1", "party_id": "PPC", "evses": [evse(u, v) for u, v in values.items()]}]
    )
    points = by_uid(read(document))
    expected = datetime(2026, 12, 6, 6, 5, 5, tzinfo=UTC)
    assert points["A"].last_updated == points["B"].last_updated == expected
    assert points["C"].last_updated == expected
    assert points["A"].last_updated.utcoffset() == timedelta(0)
    assert points["D"].last_updated is None
    assert points["E"].last_updated is None


def test_timestamp_outside_the_datetime_range_reads_as_unknown():
    # Valid ISO 8601, but 00:30 at +01:00 on 0001-01-01 is before year 1 in UTC.
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [
                    evse("LOW", "0001-01-01T00:30:00+01:00"),
                    evse("HIGH", "9999-12-31T23:30:00-01:00"),
                ],
            }
        ]
    )
    points = by_uid(read(document))
    assert points["LOW"].last_updated is None
    assert points["HIGH"].last_updated is None


# Unreadable input: which call raises tells the page which file failed


def test_not_a_zip_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        read_snapshot(b"<html>maintenance</html>", STATIC)
    with pytest.raises(SnapshotError):
        read_static(b"<html>maintenance</html>")


def test_missing_locations_raises_snapshot_error():
    # The messages reach the page, which says "registry" for the static file.
    with pytest.raises(SnapshotError) as dynamic:
        read_snapshot(zip_document({"status": "error"}), STATIC)
    assert str(dynamic.value) == "the JSON has no 'Locations' list"
    for document in ({"status": "error"}, {"Locations": "none"}):
        with pytest.raises(SnapshotError) as static:
            read_static(zip_document(document))
        assert str(static.value) == "the registry JSON has no 'Locations' list"


def test_integer_over_the_digit_limit_raises_snapshot_error():
    # json.loads raises a plain ValueError here, not a JSONDecodeError.
    huge = zipfile_with(b'{"Locations": [], "n": ' + b"9" * 5000 + b"}")
    with pytest.raises(SnapshotError):
        read_snapshot(huge, STATIC)
    with pytest.raises(SnapshotError):
        read_static(huge)


def zipfile_with(raw: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("feed.json", raw)
    return out.getvalue()


def test_json_that_is_not_utf8_raises_snapshot_error():
    bad = zipfile_with(b'{"Locations": [{"id": "\xff\xfe"}]}')
    with pytest.raises(SnapshotError):
        read_snapshot(bad, STATIC)
    with pytest.raises(SnapshotError):
        read_static(bad)


def test_empty_archive_raises_snapshot_error():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w"):
        pass
    with pytest.raises(SnapshotError):
        read_static(out.getvalue())


def test_corrupt_zip_member_raises_snapshot_error():
    good = zip_document({"Locations": [{"id": str(n), "note": "x" * 50} for n in range(200)]})
    middle = len(good) // 2
    corrupt = (
        good[:middle] + bytes(b ^ 0xFF for b in good[middle : middle + 40]) + good[middle + 40 :]
    )
    with pytest.raises(SnapshotError):
        read_snapshot(corrupt, STATIC)
    with pytest.raises(SnapshotError):
        read_static(corrupt)


@pytest.mark.parametrize("error", [zlib.error, EOFError, OSError, NotImplementedError])
def test_archive_read_errors_are_wrapped(monkeypatch, error):
    def fail(self, name, pwd=None):
        raise error("boom")

    monkeypatch.setattr(zipfile.ZipFile, "read", fail)
    with pytest.raises(SnapshotError):
        read_snapshot(dynamic_zip(), STATIC)
    with pytest.raises(SnapshotError):
        read_static(static_zip())


def test_junk_inside_one_record_is_skipped_not_raised():
    document = only(
        [
            "junk",
            None,
            {"id": "PPC-L1", "party_id": "PPC", "evses": "junk"},
            {
                "id": "NRG-L1",
                "party_id": "NRG",
                "evses": [
                    "junk",
                    {"status": "AVAILABLE"},
                    {"uid": "A", "connectors": ["junk", {"id": "1"}]},
                    {"uid": "B", "connectors": "junk"},
                ],
            },
        ]
    )
    points = by_uid(read(document))
    assert set(points) == {"A", "B"}
    assert [c.id for c in points["A"].connectors] == ["1"]
    assert points["B"].connectors == ()
    static = zip_document(
        {"Locations": ["junk", {"id": "PPC-L1", "publish": True, "evses": "junk"}]}
    )
    assert read_static(static)


# The publish filter


def test_dynamic_feed_has_no_publish_key():
    for location in dynamic_document()["Locations"]:
        assert "publish" not in location


def test_static_marking_false_excludes_a_location_the_dynamic_feed_does_not_flag(snap):
    # The dynamic location has no 'publish' key: only the static file can drop BLK-L1.
    assert "BLK-L1" not in {p.location_id for p in snap.points}
    assert snap.unpublished_locations == 1
    assert snap.unmatched_locations == 0


@pytest.mark.parametrize("flag", [False, "false", "False", " FALSE "])
def test_false_flag_variants_exclude_the_location(flag):
    snap = read(
        only(dynamic_document()["Locations"][:1]),
        [{"id": "PPC-L1", "publish": flag}],
    )
    assert snap.points == ()
    assert snap.unpublished_locations == 1


@pytest.mark.parametrize("flag", [True, "true", "True", " yes ", 0, None, "", [], {}])
def test_every_other_flag_value_stays_published(flag):
    snap = read(
        only(dynamic_document()["Locations"][:1]),
        [{"id": "PPC-L1", "publish": flag}],
    )
    assert len(snap.points) == 5
    assert snap.unpublished_locations == 0


@pytest.mark.parametrize(
    ("dynamic_flag", "static_flag", "kept"),
    [(False, True, True), ("false", True, True), (True, False, False), ("true", "false", False)],
)
def test_a_publish_flag_in_the_dynamic_feed_is_never_read(dynamic_flag, static_flag, kept):
    location = {
        "id": "PPC-L1",
        "party_id": "PPC",
        "publish": dynamic_flag,
        "evses": [evse("A", None)],
    }
    snap = read(only([location]), [{"id": "PPC-L1", "publish": static_flag}])
    assert bool(snap.points) is kept


def test_a_dynamic_flag_does_not_drop_a_location_the_static_file_lacks():
    location = {"id": "NEW-L1", "party_id": "NEW", "publish": False, "evses": [evse("A", None)]}
    snap = read(only([location, dynamic_document()["Locations"][0]]))
    assert "NEW-L1" in {p.location_id for p in snap.points}
    assert snap.unmatched_locations == 1


def test_missing_flag_on_a_location_reads_as_published():
    # NRG-L1 has no flag, PPC-L1 has one, so the file as a whole still has the key.
    snap = read(locations=[{"id": "PPC-L1", "publish": True}, {"id": "NRG-L1"}])
    assert {"PPC-L1", "NRG-L1"} <= {p.location_id for p in snap.points}
    assert snap.unpublished_locations == 0


@pytest.mark.parametrize(
    "entries",
    [
        [{"id": "PPC-L1", "publish": False}, {"id": "PPC-L1", "publish": True}],
        [{"id": "PPC-L1", "publish": True}, {"id": "PPC-L1", "publish": False}],
        [{"id": "PPC-L1", "publish": True}, {"id": " PPC-L1 ", "publish": "false"}],
        [{"id": " PPC-L1\n", "publish": "FALSE"}, {"id": "PPC-L1", "publish": True}],
        [{"id": "PPC-L1", "publish": False}, {"id": "PPC-L1"}],
        [{"id": "PPC-L1"}, {"id": "PPC-L1", "publish": False}],
    ],
)
def test_one_unpublished_entry_wins_in_any_order_and_after_stripping(entries):
    snap = read(only(dynamic_document()["Locations"][:1]), entries)
    assert snap.points == ()
    assert snap.unpublished_locations == 1


def test_static_file_with_no_publish_key_fails_closed():
    locations = [{"id": "PPC-L1"}, {"id": "NRG-L1", "status": "Operational"}]
    with pytest.raises(SnapshotError, match="publish"):
        read_static(static_zip(locations))


@pytest.mark.parametrize("bad_id", [" ", None, [], {}, True, 1.5])
def test_publish_key_on_a_location_without_an_id_does_not_count(bad_id):
    with pytest.raises(SnapshotError, match="publish"):
        read_static(static_zip([{"id": "PPC-L1"}, {"id": bad_id, "publish": False}]))


def test_static_file_that_lists_no_usable_id_raises():
    for locations in ([], [{"publish": False}, {"id": " "}, {"id": None}, {"id": []}]):
        with pytest.raises(SnapshotError) as exc:
            read_static(static_zip(locations))
        assert str(exc.value) == "the registry lists no locations"


def test_static_file_without_unpublished_locations_is_legitimate():
    snap = read(locations=[{"id": "PPC-L1", "publish": True}])
    assert snap.unpublished_locations == 0
    assert snap.unmatched_locations == 3  # NRG-L1, NRG-L2, BLK-L1
    assert "BLK-L1" in {p.location_id for p in snap.points}


def test_static_file_matching_no_dynamic_location_raises_disjoint_feeds_error():
    assert issubclass(DisjointFeedsError, SnapshotError)
    other = read_static(static_zip([{"id": "SOMEWHERE-ELSE", "publish": True}]))
    with pytest.raises(DisjointFeedsError) as exc:
        read_snapshot(dynamic_zip(), other)
    assert str(exc.value) == "no location of the live feed appears in the registry file"


# The outer join: nothing dropped without a count


def test_dynamic_location_missing_from_the_static_file_is_kept_and_counted():
    document = dynamic_document()
    document["Locations"].append(
        {"id": "NEW-L1", "party_id": "NEW", "evses": [evse("NEW-1", iso(timedelta(hours=1)))]}
    )
    snap = read(document)
    assert "NEW-L1" in {p.location_id for p in snap.points}
    assert snap.unmatched_locations == 1
    assert snap.unpublished_locations == 1


def test_static_location_missing_from_the_dynamic_feed_is_counted(snap):
    assert snap.static_only_locations == 1  # ONLY-IN-STATIC
    more = static_locations() + [
        {"id": "GONE-1", "publish": True},
        {"id": " GONE-2 ", "publish": False},  # unpublished and absent: still counted
        {"id": "GONE-1", "publish": True},  # listed twice: counted once
    ]
    assert read(locations=more).static_only_locations == 3


def test_a_static_location_without_evses_in_the_dynamic_feed_is_not_static_only():
    document = dynamic_document()
    document["Locations"].append({"id": "ONLY-IN-STATIC", "party_id": "X", "evses": []})
    assert read(document).static_only_locations == 0


def test_counts_are_over_distinct_location_ids():
    document = dynamic_document()
    blk = document["Locations"][-1]
    document["Locations"].append(dict(blk))  # the same unpublished id twice
    document["Locations"].append({"id": "NEW-L1", "party_id": "NEW", "evses": []})
    document["Locations"].append({"id": " NEW-L1 ", "party_id": "NEW", "evses": []})
    snap = read(document)
    assert snap.unpublished_locations == 1
    assert snap.unmatched_locations == 1


# Ids: one normaliser strips location id, uid and connector id


def test_ids_match_across_types_and_surrounding_whitespace():
    locations = [
        {"id": " 101 ", "publish": False},
        {"id": 202, "publish": True},
        {"id": "PPC-L1"},
    ]
    document = only(
        [
            {"id": 101, "party_id": "AAA", "evses": [evse("A-1", None)]},  # int vs string
            {"id": "  202\n", "party_id": "BBB", "evses": [evse("B-1", None)]},  # whitespace
            {"id": "PPC-L1", "party_id": "PPC", "evses": [evse("P-1", None)]},
        ]
    )
    snap = read(document, locations)
    assert [(p.location_id, p.operator) for p in snap.points] == [
        ("202", "BBB"),
        ("PPC-L1", "PPC"),
    ]
    assert snap.unpublished_locations == 1
    assert snap.unmatched_locations == 0


def test_numeric_uid_is_read_as_text():
    snap = read(only([{"id": "PPC-L1", "party_id": "PPC", "evses": [evse(974, None)]}]))
    assert [p.evse_uid for p in snap.points] == ["974"]


def test_uids_differing_only_by_whitespace_are_one_point_and_the_first_wins():
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [
                    evse(" A ", None, "FIRST"),
                    evse("A", None, "SECOND"),
                    evse("A\n", None, "THIRD"),
                ],
            }
        ]
    )
    snap = read(document)
    assert [(p.evse_uid, p.status) for p in snap.points] == [("A", "FIRST")]


def test_duplicate_pair_keeps_the_first_in_feed_order():
    document = only(
        [
            {"id": "PPC-L1", "party_id": "FIRST", "evses": [evse("A", None, "ONE")]},
            {"id": " PPC-L1", "party_id": "SECOND", "evses": [evse("A", None, "TWO")]},
        ]
    )
    snap = read(document)
    assert [(p.operator, p.status) for p in snap.points] == [("FIRST", "ONE")]


# Only a string or an integer is a usable id; a bool, a float, a list or a dict is not.
UNUSABLE_IDS = ["", " ", "\t\n", None, [], {}, True, False, 1.5]


@pytest.mark.parametrize("uid", UNUSABLE_IDS)
def test_evse_without_a_usable_uid_is_dropped(uid):
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [{"uid": uid, "status": "AVAILABLE"}, evse("KEPT", None)],
            }
        ]
    )
    assert [p.evse_uid for p in read(document).points] == ["KEPT"]


@pytest.mark.parametrize("location_id", UNUSABLE_IDS)
def test_location_without_a_usable_id_is_dropped(location_id):
    document = only(
        [
            {"id": location_id, "party_id": "BAD", "evses": [evse("A", None)]},
            {"id": "PPC-L1", "party_id": "PPC", "evses": [evse("B", None)]},
        ]
    )
    snap = read(document)
    assert [p.location_id for p in snap.points] == ["PPC-L1"]
    assert snap.unmatched_locations == 0  # an unusable id is not a location to count


@pytest.mark.parametrize("connector_id", [[], {}, True, False, 1.5])
def test_connector_with_an_unusable_id_type_is_kept_with_no_id(connector_id):
    static = static_with([("1", "DC")])
    document = one_evse("A", [connector_id])
    (point,) = read(document, static).points
    assert point.connectors == (Connector(None, False, None),)


def test_integer_ids_are_usable():
    snap = read(
        only([{"id": 7, "party_id": "X", "evses": [{"uid": 5, "connectors": [{"id": 3}]}]}]),
        [{"id": "7", "publish": True}],
    )
    (point,) = snap.points
    assert (point.location_id, point.evse_uid, point.connectors[0].id) == ("7", "5", "3")


def test_uid_whitespace_is_stripped_at_every_location():
    document = only(
        [
            {"id": "NRG-L1", "party_id": "NRG", "evses": [evse("974", None)]},
            {"id": "NRG-L2", "party_id": "NRG", "evses": [evse(" 974\n", None)]},
        ]
    )
    assert [(p.location_id, p.evse_uid) for p in read(document).points] == [
        ("NRG-L1", "974"),
        ("NRG-L2", "974"),
    ]


def test_connector_without_a_usable_id_is_kept_with_no_id_and_no_power_type():
    static = [
        {
            "id": "PPC-L1",
            "publish": True,
            "evses": [{"uid": "A", "connectors": [{"id": "1", "power_type": "DC"}]}],
        }
    ]
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [
                    {
                        "uid": "A",
                        "connectors": [
                            {"id": "1", "_openapiTariffs": [{"id": "t"}]},
                            {"_openapiTariffs": [{"id": "t"}]},  # no id key
                            {"id": "  ", "power_type": "DC"},  # whitespace-only id
                            {"id": None},
                        ],
                    }
                ],
            }
        ]
    )
    (point,) = read(document, static).points
    assert point.connectors == (
        Connector("1", True, "DC"),
        Connector(None, True, None),
        Connector(None, False, None),
        Connector(None, False, None),
    )
    assert sum(c.tariffed for c in point.connectors) == 2  # still counted for coverage


# Tariff modes


@pytest.mark.parametrize(
    ("connector", "tariffed"),
    [
        ({"id": "1", "_openapiTariffs": [{"id": "t"}]}, True),
        ({"id": "1", "_openapiTariffs": {"id": "t"}}, True),
        ({"id": "1"}, False),
        ({"id": "1", "_openapiTariffs": []}, False),
        ({"id": "1", "_openapiTariffs": {}}, False),
        ({"id": "1", "_openapiTariffs": None}, False),
        ({"id": "1", "_openapiTariffs": "free"}, False),
    ],
)
def test_tariff_presence_reads_both_modes_of_the_feed(connector, tariffed):
    document = only(
        [{"id": "PPC-L1", "party_id": "PPC", "evses": [{"uid": "A", "connectors": [connector]}]}]
    )
    (point,) = read(document).points
    assert [c.tariffed for c in point.connectors] == [tariffed]


# Power type: the join on (location_id, uid, connector id), all stripped


def static_with(power_types: list[tuple[str, str | None]]) -> list[dict]:
    """PPC-L1 holding evse A with one connector per (id, power_type) given."""
    connectors = [{"id": cid, "power_type": value} for cid, value in power_types]
    return [{"id": "PPC-L1", "publish": True, "evses": [{"uid": "A", "connectors": connectors}]}]


def one_evse(uid: str, connector_ids: list) -> dict:
    connectors = [{"id": cid} for cid in connector_ids]
    return only(
        [{"id": "PPC-L1", "party_id": "PPC", "evses": [{"uid": uid, "connectors": connectors}]}]
    )


def power_types(snap: Snapshot) -> list[str | None]:
    return [c.power_type for p in snap.points for c in p.connectors]


def test_power_type_joins_on_location_uid_and_connector_id():
    static = static_with([("1", "DC"), ("2", "ac_3_phase")])
    assert power_types(read(one_evse("A", ["1", "2", "3"]), static)) == [
        "DC",
        "AC_3_PHASE",
        None,
    ]
    assert power_types(read(one_evse("B", ["1"]), static)) == [None]  # another uid


def test_power_type_join_strips_uid_and_connector_id_on_both_sides():
    static = static_with([(" 1 ", "DC")])
    static[0]["evses"][0]["uid"] = "\tA "
    assert power_types(read(one_evse("  A\n", ["1\n"]), static)) == ["DC"]


def test_a_power_type_in_the_dynamic_feed_is_not_used_without_a_static_match():
    document = only(
        [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [{"uid": "A", "connectors": [{"id": "1", "power_type": "DC"}]}],
            }
        ]
    )
    assert power_types(read(document, static_with([("2", "AC_1_PHASE")]))) == [None]


def test_power_type_is_never_guessed():
    static = static_with([("1", None), ("2", ""), ("3", " ")])
    assert power_types(read(one_evse("A", ["1", "2", "3", "4"]), static)) == [None] * 4


@pytest.mark.parametrize(
    "pair", [("DC", "AC_1_PHASE"), ("DC", None), (None, "DC"), ("DC", ""), ("DC", " ")]
)
def test_a_key_listed_twice_with_different_power_types_gives_none(pair):
    static = static_with([("1", pair[0]), ("1", pair[1]), ("2", "DC")])
    assert power_types(read(one_evse("A", ["1", "2"]), static)) == [None, "DC"]


def test_conflicting_power_types_across_two_static_evse_entries_give_none():
    static = static_with([("1", "DC"), ("2", "DC")])
    twin = copy.deepcopy(static[0]["evses"][0])
    twin["connectors"][0]["power_type"] = "AC_1_PHASE"
    static[0]["evses"].append(twin)
    assert power_types(read(one_evse("A", ["1", "2"]), static)) == [None, "DC"]


def test_same_power_type_listed_twice_is_not_a_conflict():
    static = static_with([("1", "DC"), ("1", "dc")])
    assert power_types(read(one_evse("A", ["1"]), static)) == ["DC"]


def test_power_type_is_matched_per_location():
    static = static_with([("1", "DC")]) + [
        {
            "id": "NRG-L1",
            "publish": True,
            "evses": [{"uid": "A", "connectors": [{"id": "1", "power_type": "AC_1_PHASE"}]}],
        }
    ]
    document = only(
        [
            {
                "id": loc,
                "party_id": "X",
                "evses": [{"uid": "A", "connectors": [{"id": "1"}]}],
            }
            for loc in ("NRG-L1", "PPC-L1")
        ]
    )
    assert power_types(read(document, static)) == ["AC_1_PHASE", "DC"]


# The static file is opaque, immutable and cacheable


def test_the_public_interface_is_exactly_eight_names():
    import snapshot

    assert sorted(snapshot.__all__) == sorted(
        [
            "DisjointFeedsError",
            "SnapshotError",
            "Connector",
            "ChargePoint",
            "StaticFile",
            "Snapshot",
            "read_static",
            "read_snapshot",
        ]
    )


def test_static_file_survives_a_pickle_round_trip():
    clone = pickle.loads(pickle.dumps(STATIC))
    assert isinstance(clone, StaticFile)
    assert clone == STATIC
    assert read_snapshot(dynamic_zip(), clone) == read_snapshot(dynamic_zip(), STATIC)


def test_static_file_is_frozen():
    assert dataclasses.is_dataclass(StaticFile)
    with pytest.raises(dataclasses.FrozenInstanceError):
        STATIC._listed = frozenset()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        del STATIC._unpublished


def test_the_read_results_are_frozen(snap):
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.unmatched_locations = 9  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.points[0].status = "X"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Connector("1", True, "DC").power_type = "AC"  # type: ignore[misc]


def test_a_missing_dynamic_status_is_not_filled_from_the_static_file():
    static = static_with([("1", "DC")])
    static[0]["status"] = "REMOVED"
    static[0]["evses"][0]["status"] = "REMOVED"
    document = only([{"id": "PPC-L1", "party_id": "PPC", "evses": [{"uid": "A"}]}])
    (point,) = read(document, static).points
    assert point.status is None


# The real fixture: one capture of both feeds, trimmed (fixtures/SOURCE.md)


@pytest.fixture(scope="module")
def real() -> Snapshot:
    return read_snapshot(real_dynamic_zip(), read_static(real_static_zip()))


def published(operator: str) -> list[dict]:
    unpublished = {"GR-PPC-Scs32624-L", "GR-NRG-S16"}
    return [
        loc
        for loc in load_fixture("dynamic.json")["Locations"]
        if loc["party_id"] == operator and loc["id"] not in unpublished
    ]


def test_real_fixture_publish_filter(real):
    kept = {p.location_id for p in real.points}
    assert not kept & {"GR-PPC-Scs32624-L", "GR-NRG-S16"}
    assert real.unpublished_locations == 2
    # GR-LDL-S38393180 is absent from the static fixture: kept and counted.
    assert "GR-LDL-S38393180" in kept
    assert real.unmatched_locations == 1
    # GR-PPC-Scs32624-L holds six EVSEs, all frozen since February; none may count.
    per_operator = {op: sum(1 for p in real.points if p.operator == op) for op in ("PPC", "NRG")}
    assert per_operator == {"PPC": 78, "NRG": 26}
    assert per_operator["PPC"] == sum(len(loc["evses"]) for loc in published("PPC"))


def test_real_fixture_static_only_count_is_zero(real):
    # All 31 static locations appear in the dynamic feed; one dynamic location is not static.
    assert len(load_fixture("static.json")["Locations"]) == 31
    assert real.static_only_locations == 0


def test_real_fixture_static_only_counts_a_location_missing_from_the_dynamic_feed():
    dynamic = load_fixture("dynamic.json")
    dynamic["Locations"] = [loc for loc in dynamic["Locations"] if loc["id"] != "GR-NRG-S10"]
    snap = read_snapshot(real_dynamic_zip(dynamic), read_static(real_static_zip()))
    assert snap.static_only_locations == 1
    assert snap.unmatched_locations == 1
    assert len(snap.points) == 125 - len(
        next(loc for loc in load_fixture("dynamic.json")["Locations"] if loc["id"] == "GR-NRG-S10")[
            "evses"
        ]
    )


def test_real_fixture_grain_is_location_and_uid(real):
    keys = [(p.location_id, p.evse_uid) for p in real.points]
    assert len(keys) == len(set(keys)) == 125
    holders = {p.location_id for p in real.points if p.evse_uid == "974"}
    assert holders == {"GR-JLT-S57", "GR-NRG-S434", "GR-WAV-S149"}
    assert {p.operator for p in real.points if p.evse_uid == "974"} == {"JLT", "NRG", "WAV"}
    # GR-PPC-E0000001996-1 sits at two PPC locations: two charge points, not one.
    pairs = {(p.location_id, p.evse_uid) for p in real.points if p.operator == "PPC"}
    assert sum(1 for _, uid in pairs if uid == "GR-PPC-E0000001996-1") == 2


def test_real_fixture_power_types_match_a_recount_from_the_static_file(real):
    power = {
        (loc["id"], e["uid"], c["id"]): c["power_type"]
        for loc in load_fixture("static.json")["Locations"]
        for e in loc["evses"]
        for c in e["connectors"]
    }
    connectors = 0
    for point in real.points:
        for connector in point.connectors:
            connectors += 1
            key = (point.location_id, point.evse_uid, connector.id)
            assert connector.power_type == power.get(key)
    assert connectors == 130
    # Only the three connectors of the dynamic-only location have no static match.
    assert sum(1 for p in real.points for c in p.connectors if c.power_type is None) == 3


def test_real_fixture_tariff_presence_matches_a_recount(real):
    dynamic = load_fixture("dynamic.json")
    raw = [
        (loc["id"], e["uid"], c)
        for loc in dynamic["Locations"]
        for e in loc["evses"]
        for c in e["connectors"]
    ]
    expected = {(loc, uid, c.get("id")): bool(c.get("_openapiTariffs")) for loc, uid, c in raw}
    for point in real.points:
        for connector in point.connectors:
            assert connector.tariffed == expected[(point.location_id, point.evse_uid, connector.id)]


def test_real_fixture_join_strips_the_dynamic_uid():
    dynamic = load_fixture("dynamic.json")
    ldl = next(loc for loc in dynamic["Locations"] if loc["id"] == "GR-LDL-S18684219")
    for item in ldl["evses"]:
        item["uid"] = f"  {item['uid']}\n"
    snap = read_snapshot(real_dynamic_zip(dynamic), read_static(real_static_zip()))
    ldl_points = [p for p in snap.points if p.location_id == "GR-LDL-S18684219"]
    assert ldl_points
    assert all(c.power_type is not None for p in ldl_points for c in p.connectors)


def test_real_fixture_static_status_is_ignored(real):
    static = load_fixture("static.json")
    for location in static["Locations"]:
        location["status"] = "Out of order"
        for item in location["evses"]:
            item["status"] = "REMOVED"
    assert read_snapshot(real_dynamic_zip(), read_static(real_static_zip(static))) == real


# The fixture itself


def test_fixture_is_plain_json_and_small():
    total = sum(p.stat().st_size for p in FIXTURES.glob("*.json"))
    assert total < 300_000
    assert not list(FIXTURES.glob("*.zip"))


def test_static_fixture_keeps_only_the_fields_read():
    for location in load_fixture("static.json")["Locations"]:
        assert set(location) == {"id", "publish", "evses"}
        for item in location["evses"]:
            assert set(item) == {"uid", "connectors"}
            for connector in item["connectors"]:
                assert set(connector) == {"id", "power_type"}
