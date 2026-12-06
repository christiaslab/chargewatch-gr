"""The stale metric over a synthetic snapshot that mimics the real feed's defects.

The input is built in memory with the shared builders in ``conftest.py`` and read through
``read_snapshot``; the data rules themselves are tested in ``test_snapshot.py``. This file
tests only the metric: the threshold, the unknown rule, the shares and their order.
"""

from datetime import timedelta

import pytest
from conftest import NOW, dynamic_document, dynamic_zip, evse, static_locations, static_zip
from snapshot import ChargePoint, read_snapshot, read_static
from stale import (
    StaleSummary,
    national_stale_share,
    split_by_size,
    stale_share_by_operator,
)

STATIC = read_static(static_zip())


@pytest.fixture
def points() -> tuple[ChargePoint, ...]:
    return read_snapshot(dynamic_zip(), STATIC).points


def test_24_hour_boundary(points):
    by_uid = {p.evse_uid: p for p in points}
    exactly = [by_uid["PPC-2"]]
    past = [by_uid["PPC-3"]]
    assert national_stale_share(exactly, NOW).stale == 0
    assert national_stale_share(past, NOW).stale == 1


def test_per_operator_shares_sorted_by_share(points):
    summaries = stale_share_by_operator(points, NOW)
    assert [s.operator for s in summaries] == ["NRG", "PPC"]

    nrg, ppc = summaries
    assert (nrg.charge_points, nrg.stale, nrg.unknown) == (4, 2, 0)
    assert nrg.share == pytest.approx(0.5)

    assert (ppc.charge_points, ppc.stale, ppc.unknown) == (5, 1, 2)
    assert ppc.known == 3
    assert ppc.share == pytest.approx(1 / 3)


def test_national_share_excludes_unknown_from_denominator(points):
    national = national_stale_share(points, NOW)
    assert (national.charge_points, national.stale, national.unknown) == (9, 3, 2)
    assert national.share == pytest.approx(3 / 7)


def test_operator_with_only_unknown_has_no_share_and_sorts_last():
    document = dynamic_document()
    document["Locations"].append(
        {"id": "LDL-L1", "party_id": "LDL", "evses": [evse("LDL-1", None)]}
    )
    static = read_static(static_zip(static_locations() + [{"id": "LDL-L1", "publish": True}]))
    summaries = stale_share_by_operator(read_snapshot(dynamic_zip(document), static).points, NOW)
    assert summaries[-1].operator == "LDL"
    assert summaries[-1].share is None
    assert summaries[-1].unknown == 1


def test_custom_threshold(points):
    national = national_stale_share(points, NOW, threshold=timedelta(minutes=30))
    assert national.stale == 6


def test_naive_now_is_rejected(points):
    with pytest.raises(ValueError):
        stale_share_by_operator(points, NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        national_stale_share(points, NOW.replace(tzinfo=None))


def test_split_by_size_keeps_order_and_moves_small_or_unknown_operators():
    big = StaleSummary("NRG", charge_points=30, stale=15, unknown=0)
    edge = StaleSummary("PPC", charge_points=20, stale=1, unknown=0)
    small = StaleSummary("TOT", charge_points=3, stale=3, unknown=0)
    unknown_only = StaleSummary("XYZ", charge_points=25, stale=0, unknown=25)

    charted, rest = split_by_size([small, big, unknown_only, edge], min_points=20)

    assert [s.operator for s in charted] == ["NRG", "PPC"]
    assert [s.operator for s in rest] == ["TOT", "XYZ"]
