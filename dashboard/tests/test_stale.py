"""Stale-share logic against a synthetic snapshot that mimics the real feed's defects.

The fixture is built in memory: a zip holding one UTF-8-with-BOM JSON file, as served.
No real feed data is stored in the repository.
"""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from stale import (
    ChargePoint,
    SnapshotError,
    StaleSummary,
    national_stale_share,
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
                "publish": True,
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
                "publish": True,
                "evses": [
                    _evse("GR-SHARED-1", _iso(timedelta(days=2))),  # zombie record: stale
                    _evse("NRG-2", _iso(timedelta(hours=2))),
                ],
            },
            {
                "id": "NRG-L2",
                "party_id": "NRG",
                "publish": True,
                "evses": [
                    _evse("GR-SHARED-1", _iso(timedelta(minutes=10))),  # same uid, live record
                    _evse("NRG-3", _iso(timedelta(days=30))),
                ],
            },
            {
                "id": "BLK-L1",
                "party_id": "BLK",
                "publish": False,
                "evses": [_evse("BLK-1", _iso(timedelta(days=366)))],
            },
        ],
        "status": "ok",
        "statusDesc": "success",
    }


@pytest.fixture
def records() -> list[ChargePoint]:
    return parse_snapshot(make_zip(snapshot()))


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
        {"id": "LDL-L1", "party_id": "LDL", "publish": True, "evses": [_evse("LDL-1", None)]}
    )
    summaries = stale_share_by_operator(parse_snapshot(make_zip(document)), NOW)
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
        parse_snapshot(b"<html>maintenance</html>")


def test_missing_locations_raises_snapshot_error():
    with pytest.raises(SnapshotError):
        parse_snapshot(make_zip({"status": "error"}))


def test_split_by_size_keeps_order_and_moves_small_or_unknown_operators():
    big = StaleSummary("NRG", charge_points=30, stale=15, unknown=0)
    edge = StaleSummary("PPC", charge_points=20, stale=1, unknown=0)
    small = StaleSummary("TOT", charge_points=3, stale=3, unknown=0)
    unknown_only = StaleSummary("XYZ", charge_points=25, stale=0, unknown=25)

    charted, rest = split_by_size([small, big, unknown_only, edge], min_points=20)

    assert [s.operator for s in charted] == ["NRG", "PPC"]
    assert [s.operator for s in rest] == ["TOT", "XYZ"]
