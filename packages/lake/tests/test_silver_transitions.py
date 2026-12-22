"""Unit tests for Polars day-clipped SCD-2 status interval building."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest

from chargewatch_lake.intervals import (
    CADENCE_SEC,
    DAY_SECONDS,
    GAP_THRESHOLD_SEC,
    build_day_intervals,
)

DAY = date(2026, 12, 17)
DAY_START = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
DAY_END = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)


def _all_day_slots(day: date = DAY) -> list[datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return [start + timedelta(minutes=10 * i) for i in range(144)]


def _build(
    rows: list[tuple[str, str, str, datetime, str | None]],
    archive_slots: list[datetime],
    *,
    day: date = DAY,
    points: list[tuple[str, str, str]] | None = None,
) -> pl.DataFrame:
    """Build one day; the published charge points default to those observed."""
    known = points if points is not None else sorted({(r[0], r[1], r[2]) for r in rows})
    text = {"location_id": pl.String(), "evse_uid": pl.String()}
    return build_day_intervals(
        day,
        pl.DataFrame(known, schema={**text, "party_id": pl.String()}, orient="row"),
        pl.DataFrame(
            [(r[0], r[1], r[3], r[4]) for r in rows],
            schema={**text, "slot_utc": pl.Datetime("us", "UTC"), "status": pl.String()},
            orient="row",
        ),
        archive_slots,
    )


def _at(day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def _assert_day_partition_invariant(intervals: pl.DataFrame) -> None:
    """Every active charge point must partition [00:00Z, 24:00Z) contiguously in 86,400s."""
    for (loc, uid), grp in intervals.group_by(["location_id", "evse_uid"]):
        grp = grp.sort("valid_from_utc")
        starts = grp["valid_from_utc"].to_list()
        ends = grp["valid_to_utc"].to_list()
        durations = grp["duration_sec"].to_list()
        assert starts[0] == DAY_START, (loc, uid, starts[0])
        assert ends[-1] == DAY_END, (loc, uid, ends[-1])
        assert sum(durations) == DAY_SECONDS, (loc, uid, sum(durations))
        assert all(d > 0 for d in durations)
        for prev_end, next_start in zip(ends[:-1], starts[1:], strict=True):
            assert prev_end == next_start, (loc, uid, prev_end, next_start)


def test_full_steady_day_coalesces_to_single_interval():
    slots = _all_day_slots()
    out = _build([("L1", "E1", "PPC", ts, "AVAILABLE") for ts in slots], slots)

    assert out.height == 1
    _assert_day_partition_invariant(out)
    row = out.to_dicts()[0]
    assert row["interval_kind"] == "observed"
    assert row["status"] == "AVAILABLE"
    assert row["uptime_bucket"] == "up"
    assert row["duration_sec"] == DAY_SECONDS
    assert row["slot_count"] == 144
    assert row["last_observed_slot_utc"] == slots[-1]
    assert row["prev_status"] is None
    assert row["is_transition_in"] is False
    assert row["carried_in_from_prev_day"] is False


def test_multiple_status_flips_track_exact_transitions():
    slots = _all_day_slots()
    rows = []
    for idx, ts in enumerate(slots):
        if idx < 6:  # 00:00 - 01:00
            st = "AVAILABLE"
        elif idx < 12:  # 01:00 - 02:00
            st = "CHARGING"
        elif idx < 18:  # 02:00 - 03:00
            st = "OUTOFORDER"
        else:  # 03:00 - 24:00
            st = "AVAILABLE"
        rows.append(("L1", "E1", "NRG", ts, st))

    out = _build(rows, slots)
    _assert_day_partition_invariant(out)
    assert out.height == 4

    dicts = out.to_dicts()
    assert [d["status"] for d in dicts] == ["AVAILABLE", "CHARGING", "OUTOFORDER", "AVAILABLE"]
    assert [d["uptime_bucket"] for d in dicts] == ["up", "up", "down", "up"]
    assert [d["prev_status"] for d in dicts] == [None, "AVAILABLE", "CHARGING", "OUTOFORDER"]
    assert [d["is_transition_in"] for d in dicts] == [False, True, True, True]
    assert [d["duration_sec"] for d in dicts] == [3600, 3600, 3600, 75600]
    assert [d["slot_count"] for d in dicts] == [6, 6, 6, 126]


def test_single_missed_slot_within_threshold_stays_continuous():
    slots = _all_day_slots()
    # Drop one slot (01:00Z): delta between 00:50Z and 01:10Z is 20 min == GAP_THRESHOLD_SEC.
    assert GAP_THRESHOLD_SEC == 1200
    kept = [ts for ts in slots if ts != datetime(2026, 12, 17, 1, 0, tzinfo=UTC)]
    out = _build([("L1", "E1", "PPC", ts, "AVAILABLE") for ts in kept], kept)

    _assert_day_partition_invariant(out)
    assert out.height == 1
    row = out.to_dicts()[0]
    assert row["interval_kind"] == "observed"
    assert row["duration_sec"] == DAY_SECONDS
    assert row["slot_count"] == 143


def test_two_missed_slots_distinguishes_archive_gap_vs_evse_absent():
    all_slots = _all_day_slots()
    # 01:00Z and 01:10Z missing from BOTH archive and EVSE -> archive_gap (20 min unobserved).
    # 04:00Z and 04:10Z present in archive, missing for E1 -> evse_absent (20 min unobserved).
    archive_missing = {
        datetime(2026, 12, 17, 1, 0, tzinfo=UTC),
        datetime(2026, 12, 17, 1, 10, tzinfo=UTC),
    }
    evse_missing = {
        datetime(2026, 12, 17, 4, 0, tzinfo=UTC),
        datetime(2026, 12, 17, 4, 10, tzinfo=UTC),
    }
    archive_slots = [ts for ts in all_slots if ts not in archive_missing]
    evse_slots = [ts for ts in archive_slots if ts not in evse_missing]

    rows = []
    for ts in evse_slots:
        st = "OUTOFORDER" if ts >= datetime(2026, 12, 17, 1, 20, tzinfo=UTC) else "AVAILABLE"
        rows.append(("L1", "E1", "PPC", ts, st))

    out = _build(rows, archive_slots)
    _assert_day_partition_invariant(out)

    dicts = out.to_dicts()
    assert [(d["interval_kind"], d["status"], d["uptime_bucket"]) for d in dicts] == [
        ("observed", "AVAILABLE", "up"),
        ("archive_gap", None, "unobserved"),
        ("observed", "OUTOFORDER", "down"),
        ("evse_absent", None, "unobserved"),
        ("observed", "OUTOFORDER", "down"),
    ]
    # Observed interval before gap closed at 00:50 + 10 min = 01:00Z; gap spans [01:00Z, 01:20Z).
    assert dicts[1]["valid_from_utc"] == datetime(2026, 12, 17, 1, 0, tzinfo=UTC)
    assert dicts[1]["valid_to_utc"] == datetime(2026, 12, 17, 1, 20, tzinfo=UTC)
    assert dicts[1]["duration_sec"] == 2 * CADENCE_SEC
    # Post-gap observation must NOT mark is_transition_in (transition happened inside unseen gap).
    assert dicts[2]["is_transition_in"] is False
    assert dicts[2]["prev_status"] is None
    assert dicts[3]["valid_from_utc"] == datetime(2026, 12, 17, 4, 0, tzinfo=UTC)
    assert dicts[3]["valid_to_utc"] == datetime(2026, 12, 17, 4, 20, tzinfo=UTC)


def test_ocpi_unknown_never_merges_with_observation_gap():
    slots = _all_day_slots()
    # EVSE reports OCPI UNKNOWN for 00:00-01:00, vanishes 01:00-02:00, resumes AVAILABLE at 02:00.
    rows = []
    for ts in slots:
        if ts < datetime(2026, 12, 17, 1, 0, tzinfo=UTC):
            rows.append(("L1", "E1", "NRG", ts, "UNKNOWN"))
        elif ts >= datetime(2026, 12, 17, 2, 0, tzinfo=UTC):
            rows.append(("L1", "E1", "NRG", ts, "AVAILABLE"))

    out = _build(rows, slots)
    _assert_day_partition_invariant(out)
    dicts = out.to_dicts()
    assert [(d["interval_kind"], d["status"], d["uptime_bucket"]) for d in dicts] == [
        ("observed", "UNKNOWN", "ocpi_unknown"),
        ("evse_absent", None, "unobserved"),
        ("observed", "AVAILABLE", "up"),
    ]


def test_midnight_carry_over_and_midnight_flip():
    slots = _all_day_slots()
    # E1 continues AVAILABLE seamlessly at 00:00Z from 23:50Z.
    # E2 flips AVAILABLE -> CHARGING right at 00:00Z from 23:50Z.
    # E3 missed 00:00Z (first slot 00:10Z) but bridges midnight from 23:50Z (20 min <= threshold).
    # E4 has last seen at 23:00Z (60 min gap > threshold), so no carry-in.
    last_slot = _at(16, 23, 50)
    rows = [("L1", uid, "PPC", last_slot, "AVAILABLE") for uid in ("E1", "E2", "E3")]
    rows.append(("L1", "E4", "PPC", _at(16, 23, 0), "AVAILABLE"))
    for ts in slots:
        rows.append(("L1", "E1", "PPC", ts, "AVAILABLE"))
        rows.append(("L1", "E2", "PPC", ts, "CHARGING"))
        if ts >= datetime(2026, 12, 17, 0, 10, tzinfo=UTC):
            rows.append(("L1", "E3", "PPC", ts, "AVAILABLE"))
        rows.append(("L1", "E4", "PPC", ts, "AVAILABLE"))

    out = _build(rows, slots)
    _assert_day_partition_invariant(out)

    by_uid = {uid: grp.to_dicts() for (uid,), grp in out.group_by(["evse_uid"])}
    assert by_uid["E1"][0]["carried_in_from_prev_day"] is True
    assert by_uid["E1"][0]["is_transition_in"] is False

    assert by_uid["E2"][0]["carried_in_from_prev_day"] is False
    assert by_uid["E2"][0]["is_transition_in"] is True
    assert by_uid["E2"][0]["prev_status"] == "AVAILABLE"

    # E3 bridged [00:00Z, 00:10Z) and coalesced with [00:10Z, 24:00Z) into 1 full-day interval.
    assert len(by_uid["E3"]) == 1
    assert by_uid["E3"][0]["carried_in_from_prev_day"] is True
    assert by_uid["E3"][0]["duration_sec"] == DAY_SECONDS
    assert by_uid["E3"][0]["slot_count"] == 143

    assert by_uid["E4"][0]["carried_in_from_prev_day"] is False
    assert by_uid["E4"][0]["is_transition_in"] is False


def test_duplicate_evse_uid_across_locations_stays_independent():
    slots = _all_day_slots()[:6]
    rows = []
    for ts in slots:
        rows.append(("LOC_OLD", "SHARED_UID", "PPC", ts, "CHARGING"))
        rows.append(("LOC_NEW", "SHARED_UID", "PPC", ts, "AVAILABLE"))

    out = _build(rows, slots)
    _assert_day_partition_invariant(out)
    obs = out.filter(pl.col("interval_kind") == "observed").sort("location_id").to_dicts()
    assert [(r["location_id"], r["evse_uid"], r["status"]) for r in obs] == [
        ("LOC_NEW", "SHARED_UID", "AVAILABLE"),
        ("LOC_OLD", "SHARED_UID", "CHARGING"),
    ]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("AVAILABLE", "up"),
        ("CHARGING", "up"),
        ("RESERVED", "up"),
        ("OUTOFORDER", "down"),
        ("INOPERATIVE", "down"),
        ("BLOCKED", "down"),
        ("UNKNOWN", "ocpi_unknown"),
        ("PLANNED", "not_live"),
        ("REMOVED", "not_live"),
        (None, "invalid"),
        ("NOT_AN_OCPI_STATUS", "invalid"),
    ],
)
def test_observed_status_maps_to_its_uptime_bucket(status, expected):
    out = _build([("L", "E", "PPC", DAY_START, status)], [DAY_START])
    observed = out.filter(pl.col("interval_kind") == "observed")
    assert observed["uptime_bucket"].to_list() == [expected]


@pytest.mark.parametrize(
    ("archive_slots", "kind"),
    [([DAY_START], "archive_gap"), (_all_day_slots(), "evse_absent")],
)
def test_time_without_observations_is_unobserved(archive_slots, kind):
    out = _build([("L", "E", "PPC", DAY_START, "AVAILABLE")], archive_slots)
    gaps = out.filter(pl.col("interval_kind") != "observed")
    assert gaps.select("interval_kind", "uptime_bucket").rows() == [(kind, "unobserved")]


def _rows(out: pl.DataFrame) -> list[tuple]:
    return out.select(
        "interval_kind", "status", "duration_sec", "is_transition_in", "carried_in_from_prev_day"
    ).rows()


def test_midnight_follows_the_same_rule_as_the_rest_of_the_day():
    seen = [("L", "E", "PPC", _at(16, 23, 40), "AVAILABLE")]
    seen += [("L", "E", "PPC", ts, "OUTOFORDER") for ts in _all_day_slots()]
    before = _build(seen, _all_day_slots(date(2026, 12, 16)), day=date(2026, 12, 16))
    after = _build(seen, _all_day_slots())

    # 23:40 and 00:00 are 20 minutes apart: up until midnight, then one transition.
    assert _rows(before)[-1] == ("observed", "AVAILABLE", 1200, False, False)
    assert _rows(after) == [("observed", "OUTOFORDER", DAY_SECONDS, True, False)]


def test_gap_across_midnight_is_unobserved_on_both_sides():
    seen = [("L", "E", "PPC", _at(16, 23, 40), "AVAILABLE")]
    seen += [("L", "E", "PPC", ts, "OUTOFORDER") for ts in _all_day_slots()[1:]]
    before = _build(seen, _all_day_slots(date(2026, 12, 16)), day=date(2026, 12, 16))
    after = _build(seen, _all_day_slots())

    assert _rows(before)[-1] == ("evse_absent", None, 600, False, False)
    assert _rows(after)[0] == ("evse_absent", None, 600, False, False)
    assert not after["is_transition_in"].any()


def test_gap_is_split_by_cause():
    lost = {_at(17, 0, 10), _at(17, 0, 20)}
    archive = [ts for ts in _all_day_slots() if ts not in lost]
    seen = [ts for ts in archive if ts != _at(17, 0, 30)]
    out = _build([("L", "E", "PPC", ts, "AVAILABLE") for ts in seen], archive)
    _assert_day_partition_invariant(out)
    assert [(r[0], r[2]) for r in _rows(out)] == [
        ("observed", 600),
        ("archive_gap", 1200),
        ("evse_absent", 600),
        ("observed", DAY_SECONDS - 2400),
    ]


def test_charge_point_absent_all_day_is_unobserved_all_day():
    slots = _all_day_slots()
    rows = [("L", "E1", "AAA", ts, "AVAILABLE") for ts in slots]
    out = _build(rows, slots, points=[("L", "E1", "AAA"), ("L", "E2", "AAA")])
    _assert_day_partition_invariant(out)
    assert out["duration_sec"].sum() == 2 * DAY_SECONDS
    assert _rows(out.filter(pl.col("evse_uid") == "E2")) == [
        ("evse_absent", None, DAY_SECONDS, False, False)
    ]


def test_day_without_any_snapshot_is_an_archive_gap():
    out = _build([], [], points=[("L", "E", "AAA")])
    assert _rows(out) == [("archive_gap", None, DAY_SECONDS, False, False)]


def test_unpublished_charge_point_is_ignored():
    rows = [("L", "HIDDEN", "AAA", DAY_START, "AVAILABLE")]
    out = _build(rows, _all_day_slots(), points=[("L", "E", "AAA")])
    assert out["evse_uid"].unique().to_list() == ["E"]
