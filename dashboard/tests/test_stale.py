"""Stale-share logic against a synthetic snapshot that mimics the real feed's defects.

The fixture is built in memory: a zip holding one UTF-8-with-BOM JSON file, as served.
The tests at the end also read the small real fixture under ``tests/fixtures/``.
"""

import io
import json
import zipfile
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from stale import (
    ChargePoint,
    SnapshotError,
    StaleSummary,
    national_stale_share,
    parse_registry,
    parse_snapshot,
    split_by_size,
    stale_share_by_operator,
)

NOW = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)


def _iso(delta: timedelta) -> str:
    return (NOW - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def _evse(uid: str, last_updated: str | None) -> dict:
    evse: dict = {"uid": uid, "status": "AVAILABLE"}
    if last_updated is not None:
        evse["last_updated"] = last_updated
    return evse


def make_zip(document: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        payload = json.dumps(document).encode("utf-8-sig")
        archive.writestr("GR.IDRO.dynamic.data.latest.json", payload)
    return buffer.getvalue()


def snapshot() -> dict:
    return {
        "Locations": [
            {
                "id": "PPC-L1",
                "party_id": "PPC",
                "evses": [
                    _evse("PPC-1", _iso(timedelta(hours=1))),
                    _evse("PPC-1", _iso(timedelta(hours=1))),  # same pair twice: counted once
                    _evse("PPC-2", _iso(timedelta(days=1))),  # exactly 24 h: not stale
                    _evse("PPC-3", _iso(timedelta(days=1, seconds=1))),  # just past: stale
                    _evse("PPC-4", None),  # missing last_updated: unknown
                    _evse("PPC-5", "Good state"),  # unparseable: unknown
                ],
            },
            {
                "id": "NRG-L1",
                "party_id": "NRG",
                "evses": [
                    _evse("GR-SHARED-1", _iso(timedelta(days=2))),  # zombie record: stale
                    _evse("NRG-2", _iso(timedelta(hours=2))),
                ],
            },
            {
                "id": "NRG-L2",
                "party_id": "NRG",
                "evses": [
                    _evse("GR-SHARED-1", _iso(timedelta(minutes=10))),  # same uid, live record
                    _evse("NRG-3", _iso(timedelta(days=30))),
                ],
            },
            {
                "id": "BLK-L1",
                "party_id": "BLK",
                "evses": [_evse("BLK-1", _iso(timedelta(days=366)))],
            },
        ],
        "status": "ok",
        "statusDesc": "success",
    }


def make_registry_zip(locations: list[dict]) -> bytes:
    """The static file's shape: a zip holding one BOM JSON with a top-level 'Locations'."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        payload = json.dumps({"Locations": locations}).encode("utf-8-sig")
        archive.writestr("GR.IDRO.static.data.latest.json", payload)
    return buffer.getvalue()


def registry_locations() -> list[dict]:
    """Static-file locations for the snapshot above: BLK-L1 is the unpublished one."""
    return [
        {"id": "PPC-L1", "publish": True, "status": "Operational"},
        {"id": "NRG-L1", "publish": True},
        {"id": "NRG-L2", "publish": True},
        {"id": "BLK-L1", "publish": False},
        {"id": "ONLY-IN-STATIC", "publish": True},
    ]


REGISTRY = parse_registry(make_registry_zip(registry_locations()))


@pytest.fixture
def records() -> list[ChargePoint]:
    return parse_snapshot(make_zip(snapshot()), REGISTRY).points


def test_bom_json_inside_zip_parses(records):
    assert records
    assert all(isinstance(r, ChargePoint) for r in records)


def test_unpublished_location_is_excluded(records):
    assert "BLK" not in {r.operator for r in records}
    assert "BLK-L1" not in {r.location_id for r in records}


def test_grain_is_location_and_uid(records):
    keys = [(r.location_id, r.evse_uid) for r in records]
    assert len(keys) == len(set(keys))
    shared = [r for r in records if r.evse_uid == "GR-SHARED-1"]
    assert {r.location_id for r in shared} == {"NRG-L1", "NRG-L2"}
    assert sum(1 for r in records if r.evse_uid == "PPC-1") == 1


def test_operator_is_location_party_id(records):
    assert {r.operator for r in records} == {"PPC", "NRG"}


def test_24_hour_boundary(records):
    by_uid = {r.evse_uid: r for r in records}
    exactly = [by_uid["PPC-2"]]
    past = [by_uid["PPC-3"]]
    assert national_stale_share(exactly, NOW).stale == 0
    assert national_stale_share(past, NOW).stale == 1


def test_missing_or_unparseable_last_updated_is_unknown(records):
    by_uid = {r.evse_uid: r for r in records}
    assert by_uid["PPC-4"].last_updated is None
    assert by_uid["PPC-5"].last_updated is None


def test_per_operator_shares_sorted_by_share(records):
    summaries = stale_share_by_operator(records, NOW)
    assert [s.operator for s in summaries] == ["NRG", "PPC"]

    nrg, ppc = summaries
    assert (nrg.charge_points, nrg.stale, nrg.unknown) == (4, 2, 0)
    assert nrg.share == pytest.approx(0.5)

    assert (ppc.charge_points, ppc.stale, ppc.unknown) == (5, 1, 2)
    assert ppc.known == 3
    assert ppc.share == pytest.approx(1 / 3)


def test_national_share_excludes_unknown_from_denominator(records):
    national = national_stale_share(records, NOW)
    assert (national.charge_points, national.stale, national.unknown) == (9, 3, 2)
    assert national.share == pytest.approx(3 / 7)


def test_operator_with_only_unknown_has_no_share_and_sorts_last():
    document = snapshot()
    document["Locations"].append(
        {"id": "LDL-L1", "party_id": "LDL", "evses": [_evse("LDL-1", None)]}
    )
    registry = {**REGISTRY, "LDL-L1": True}
    summaries = stale_share_by_operator(parse_snapshot(make_zip(document), registry).points, NOW)
    assert summaries[-1].operator == "LDL"
    assert summaries[-1].share is None
    assert summaries[-1].unknown == 1


def test_custom_threshold(records):
    national = national_stale_share(records, NOW, threshold=timedelta(minutes=30))
    assert national.stale == 6


def test_naive_now_is_rejected(records):
    with pytest.raises(ValueError):
        stale_share_by_operator(records, NOW.replace(tzinfo=None))


def test_not_a_zip_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        parse_snapshot(b"<html>maintenance</html>", REGISTRY)


def test_missing_locations_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        parse_snapshot(make_zip({"status": "error"}), REGISTRY)


def test_dynamic_feed_has_no_publish_key():
    for location in snapshot()["Locations"]:
        assert "publish" not in location


def test_registry_marking_false_excludes_a_location_the_dynamic_feed_does_not_flag():
    # Fails on the old logic: the dynamic location has no 'publish' key, so the old
    # `location.get("publish", True)` kept BLK-L1 and its points.
    parsed = parse_snapshot(make_zip(snapshot()), REGISTRY)
    assert "BLK-L1" not in {p.location_id for p in parsed.points}
    assert "BLK" not in {p.operator for p in parsed.points}
    assert parsed.unpublished_locations == 1
    assert parsed.unmatched_locations == 0


@pytest.mark.parametrize("flag", ["false", "False", " FALSE "])
def test_string_false_in_the_registry_excludes_the_location(flag):
    registry = parse_registry(make_registry_zip([{"id": "PPC-L1", "publish": flag}]))
    assert registry == {"PPC-L1": False}
    document = {"Locations": snapshot()["Locations"][:1]}
    parsed = parse_snapshot(make_zip(document), registry)
    assert parsed.points == []
    assert parsed.unpublished_locations == 1


def test_string_true_and_missing_flag_stay_published():
    registry = parse_registry(
        make_registry_zip([{"id": "A", "publish": "true"}, {"id": "B"}, {"id": 7, "publish": True}])
    )
    assert registry == {"A": True, "B": True, "7": True}


def test_duplicate_registry_ids_any_false_wins():
    registry = parse_registry(
        make_registry_zip([{"id": "A", "publish": False}, {"id": "A", "publish": True}])
    )
    assert registry == {"A": False}


def test_dynamic_location_missing_from_the_registry_is_kept_and_counted():
    document = snapshot()
    document["Locations"].append(
        {"id": "NEW-L1", "party_id": "NEW", "evses": [_evse("NEW-1", _iso(timedelta(hours=1)))]}
    )
    parsed = parse_snapshot(make_zip(document), REGISTRY)
    assert "NEW-L1" in {p.location_id for p in parsed.points}
    assert parsed.unmatched_locations == 1
    assert parsed.unpublished_locations == 1


def test_unreadable_registry_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        parse_registry(b"<html>maintenance</html>")
    with pytest.raises(SnapshotError):
        parse_registry(make_zip({"status": "error"}))


def test_split_by_size_keeps_order_and_moves_small_or_unknown_operators():
    big = StaleSummary("NRG", charge_points=30, stale=15, unknown=0)
    edge = StaleSummary("PPC", charge_points=20, stale=1, unknown=0)
    small = StaleSummary("TOT", charge_points=3, stale=3, unknown=0)
    unknown_only = StaleSummary("XYZ", charge_points=25, stale=0, unknown=25)

    charted, rest = split_by_size([small, big, unknown_only, edge], min_points=20)

    assert [s.operator for s in charted] == ["NRG", "PPC"]
    assert [s.operator for s in rest] == ["TOT", "XYZ"]


def test_empty_registry_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        parse_registry(make_registry_zip([]))
    with pytest.raises(SnapshotError):
        parse_registry(make_registry_zip([{"publish": False}, {"id": " "}, {"id": None}]))


def test_registry_without_unpublished_locations_is_legitimate():
    registry = parse_registry(make_registry_zip([{"id": "PPC-L1", "publish": True}]))
    parsed = parse_snapshot(make_zip(snapshot()), registry)
    assert parsed.unpublished_locations == 0
    assert parsed.unmatched_locations == 3  # NRG-L1, NRG-L2, BLK-L1


def test_registry_matching_no_dynamic_location_raises_snapshot_error():
    registry = parse_registry(make_registry_zip([{"id": "SOMEWHERE-ELSE", "publish": True}]))
    with pytest.raises(SnapshotError):
        parse_snapshot(make_zip(snapshot()), registry)


def test_counts_are_over_distinct_location_ids():
    document = snapshot()
    blk = document["Locations"][-1]
    document["Locations"].append(dict(blk))  # the same unpublished id twice
    document["Locations"].append({"id": "NEW-L1", "party_id": "NEW", "evses": []})
    document["Locations"].append({"id": "NEW-L1", "party_id": "NEW", "evses": []})
    parsed = parse_snapshot(make_zip(document), REGISTRY)
    assert parsed.unpublished_locations == 1
    assert parsed.unmatched_locations == 1


def test_ids_match_across_types_and_surrounding_whitespace():
    registry = parse_registry(
        make_registry_zip(
            [{"id": " 101 ", "publish": False}, {"id": 202, "publish": True}, {"id": "PPC-L1"}]
        )
    )
    assert registry == {"101": False, "202": True, "PPC-L1": True}
    document = {
        "Locations": [
            {"id": 101, "party_id": "AAA", "evses": [_evse("A-1", None)]},  # int vs string
            {"id": "  202\n", "party_id": "BBB", "evses": [_evse("B-1", None)]},  # whitespace
            {"id": "PPC-L1", "party_id": "PPC", "evses": [_evse("P-1", None)]},
        ]
    }
    parsed = parse_snapshot(make_zip(document), registry)
    assert [(p.location_id, p.operator) for p in parsed.points] == [
        ("202", "BBB"),
        ("PPC-L1", "PPC"),
    ]
    assert parsed.unpublished_locations == 1
    assert parsed.unmatched_locations == 0


def test_corrupt_zip_member_raises_snapshot_error():
    good = make_zip({"Locations": [{"id": str(n), "note": "x" * 50} for n in range(200)]})
    middle = len(good) // 2
    corrupt = (
        good[:middle] + bytes(b ^ 0xFF for b in good[middle : middle + 40]) + good[middle + 40 :]
    )
    with pytest.raises(SnapshotError):
        parse_snapshot(corrupt, REGISTRY)
    with pytest.raises(SnapshotError):
        parse_registry(corrupt)


@pytest.mark.parametrize("error", [zlib.error, EOFError, OSError, NotImplementedError])
def test_archive_read_errors_are_wrapped(monkeypatch, error):
    def fail(self, name, pwd=None):
        raise error("boom")

    monkeypatch.setattr(zipfile.ZipFile, "read", fail)
    with pytest.raises(SnapshotError):
        parse_snapshot(make_zip(snapshot()), REGISTRY)


# Real fixture: one capture of both feeds, trimmed (tests/fixtures/SOURCE.md).

FIXTURES = Path(__file__).parent / "fixtures"


def _real_zip(name: str) -> bytes:
    return make_zip(json.loads((FIXTURES / name).read_text(encoding="utf-8")))


def test_real_fixture_publish_filter():
    registry = parse_registry(_real_zip("static.json"))
    assert registry["GR-PPC-Scs32624-L"] is False
    assert registry["GR-NRG-S16"] is False
    parsed = parse_snapshot(_real_zip("dynamic.json"), registry)
    kept = {p.location_id for p in parsed.points}
    assert not kept & {"GR-PPC-Scs32624-L", "GR-NRG-S16"}
    assert parsed.unpublished_locations == 2
    # GR-LDL-S38393180 is absent from the static fixture: kept and counted.
    assert "GR-LDL-S38393180" in kept
    assert parsed.unmatched_locations == 1


def test_real_fixture_grain_is_location_and_uid():
    parsed = parse_snapshot(_real_zip("dynamic.json"), parse_registry(_real_zip("static.json")))
    keys = [(p.location_id, p.evse_uid) for p in parsed.points]
    assert len(keys) == len(set(keys)) == 125
    holders = {p.location_id for p in parsed.points if p.evse_uid == "974"}
    assert holders == {"GR-JLT-S57", "GR-NRG-S434", "GR-WAV-S149"}
    assert {p.operator for p in parsed.points if p.evse_uid == "974"} == {"JLT", "NRG", "WAV"}
