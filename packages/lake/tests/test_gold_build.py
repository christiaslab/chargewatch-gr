"""Gold is written from Silver one day at a time, whole or not at all."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from importlib.resources import files

import duckdb
import pytest
from _helpers import Point, write_raw, write_silver_day, zip_fixture

from chargewatch_lake import gold
from chargewatch_lake.catalog import attach_gold, connect_ducklake, init_lake_schemas
from chargewatch_lake.cli import main as cli_main
from chargewatch_lake.gold import (
    GoldCheckError,
    GoldPrerequisiteError,
    build_gold,
    init_gold_schema,
    stale_days,
)
from chargewatch_raw.layout import RawObject

DAY1 = date(2026, 12, 16)
DAY2 = date(2026, 12, 17)
DAILY = "gold_db.gold.daily_evse_uptime"
DIM = "gold_db.gold.dim_charge_points"
DAYS = "gold_db.gold.days"
FULL_DAY = [("AVAILABLE", 86400)]


@pytest.fixture
def lake(tmp_path):
    catalog = str(tmp_path / "catalog.ducklake")
    con = connect_ducklake(catalog, str(tmp_path / "lake"))
    init_lake_schemas(con)
    attach_gold(con, catalog)
    init_gold_schema(con)
    yield con
    con.close()


def _rows(con, table: str = DAILY) -> list[tuple]:
    return con.execute(f"SELECT * FROM {table} ORDER BY ALL").fetchall()


def test_an_older_view_is_replaced_and_the_rows_stay(lake):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    build_gold(lake, DAY1)
    before = _rows(lake)
    lake.execute("CREATE OR REPLACE VIEW gold_db.gold.daily_city_uptime AS SELECT 1 AS old")
    init_gold_schema(lake)
    assert _rows(lake, "gold_db.gold.daily_city_uptime")[0][:2] == (DAY1, "Athens")
    assert _rows(lake) == before
    # Postgres refuses most changes to a view through OR REPLACE. DuckDB does not show that.
    script = (files("chargewatch_lake") / "sql" / "gold_schema.sql").read_text(encoding="utf-8")
    assert "OR REPLACE" not in script


def test_a_day_without_silver_is_refused(lake):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    with pytest.raises(GoldPrerequisiteError, match="Silver has not built 2026-12-17"):
        build_gold(lake, DAY2)
    assert _rows(lake) == []


def test_every_second_of_a_charge_point_is_counted_once(lake):
    spans = [
        ("AVAILABLE", 40000),
        ("CHARGING", 10000),
        ("OUTOFORDER", 6000),
        ("INOPERATIVE", 3000),
        ("BLOCKED", 1000),
        ("UNKNOWN", 9000),
        ("PLANNED", 4000),
        ("MISSING", 2400),
        ("archive_gap", 6600),
        ("evse_absent", 4400),
    ]
    write_silver_day(lake, DAY1, [Point("L1", spans, stale_share=0.25)])
    build_gold(lake, DAY1)

    cursor = lake.execute(f"SELECT * FROM {DAILY}")
    names = [column[0] for column in cursor.description]
    row = dict(zip(names, cursor.fetchall()[0], strict=True))
    seconds = {name: value for name, value in row.items() if name.endswith("_sec")}
    assert seconds == {
        "up_sec": 50000,
        "down_sec": 10000,
        "outoforder_sec": 6000,
        "inoperative_sec": 3000,
        "blocked_sec": 1000,
        "ocpi_unknown_sec": 9000,
        "not_live_sec": 4000,
        "invalid_sec": 2400,
        "unobserved_sec": 11000,
        "archive_gap_sec": 6600,
        "evse_absent_sec": 4400,
        "known_live_sec": 60000,
        "total_window_sec": 86400,
    }
    assert row["uptime_share"] == pytest.approx(50000 / 60000)
    assert row["coverage_share"] == pytest.approx(60000 / 86400)
    assert row["ocpi_unknown_share"] == pytest.approx(9000 / 86400)
    assert row["unobserved_share"] == pytest.approx(11000 / 86400)
    assert (row["transition_count"], row["stale_slot_share"], row["has_tariff"]) == (7, 0.25, True)
    assert (row["party_id"], row["power_class"], row["city_latin"]) == ("AAA", "AC", "Athens")


def test_no_known_status_gives_no_uptime(lake):
    write_silver_day(lake, DAY1, [Point("L1", [("evse_absent", 86400)])])
    build_gold(lake, DAY1)
    assert lake.execute(f"SELECT uptime_share, coverage_share FROM {DAILY}").fetchall() == [
        (None, 0.0)
    ]


def test_a_second_run_changes_nothing(lake):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY), Point("L2", [("OUTOFORDER", 86400)])])
    assert build_gold(lake, DAY1).charge_points == 2
    first = (_rows(lake), _rows(lake, DIM), _rows(lake, DAYS))
    assert build_gold(lake, DAY1).charge_points == 2
    assert (_rows(lake), _rows(lake, DIM), _rows(lake, DAYS)) == first
    assert [len(rows) for rows in first] == [2, 2, 1]


def test_a_day_is_stale_until_gold_holds_its_latest_silver(lake):
    assert stale_days(lake) == []
    for day in (DAY2, DAY1):
        write_silver_day(lake, day, [Point("L1", FULL_DAY)])
    assert stale_days(lake) == [DAY1, DAY2]
    for day in (DAY1, DAY2):
        build_gold(lake, day)
    assert stale_days(lake) == []

    write_silver_day(lake, DAY1, [Point("L1", [("BLOCKED", 86400)])])
    assert stale_days(lake) == [DAY1]
    build_gold(lake, DAY1)
    assert lake.execute(f"SELECT dt, uptime_share FROM {DAILY} ORDER BY dt").fetchall() == [
        (DAY1, 0.0),
        (DAY2, 1.0),
    ]
    # Silver withdraws a final mark without building the day again.
    lake.execute("UPDATE cw.silver.silver_runs SET is_final = FALSE WHERE dt = ?", [DAY2])
    assert stale_days(lake) == [DAY2]


@pytest.mark.parametrize(
    ("revision", "rules"), [('{"rules": 7}', 7), ('{"2026-12-16": "a1"}', 0), (None, 0)]
)
def test_gold_holds_the_number_of_the_silver_rules(lake, revision, rules):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    lake.execute("UPDATE cw.silver.silver_runs SET input_revision = ?", [revision])
    build_gold(lake, DAY1)
    assert lake.execute(f"SELECT silver_rules FROM {DAYS}").fetchall() == [(rules,)]
    assert stale_days(lake) == []


def test_an_older_day_does_not_replace_the_latest_charge_points(lake):
    write_silver_day(lake, DAY1 - timedelta(days=5), [Point("OLD", FULL_DAY)])
    write_silver_day(lake, DAY2, [Point("NEW", FULL_DAY)])
    build_gold(lake, DAY2)
    build_gold(lake, DAY1 - timedelta(days=5))
    assert lake.execute(f"SELECT as_of_dt, location_id FROM {DIM}").fetchall() == [(DAY2, "NEW")]


def test_a_day_that_became_empty_loses_its_rows(lake):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    build_gold(lake, DAY1)
    write_silver_day(lake, DAY1, [], status="skipped_empty")
    result = build_gold(lake, DAY1)
    assert (result.status, result.charge_points, result.uptime_share) == ("skipped_empty", 0, None)
    assert _rows(lake) == []
    assert lake.execute(f"SELECT dt, status, charge_points FROM {DAYS}").fetchall() == [
        (DAY1, "skipped_empty", 0)
    ]


@pytest.mark.parametrize(
    ("damage", "rule"),
    [
        ("UPDATE _gold_days SET up_sec = up_sec - 1", "do not sum to 86400"),
        ("UPDATE _gold_days SET uptime_share = 1.01", "ratio is outside 0 to 1"),
        ("UPDATE _gold_days SET uptime_share = NULL", "ratio is outside 0 to 1"),
        ("UPDATE _gold_days SET coverage_share = 1.01", "ratio is outside 0 to 1"),
        ("UPDATE _gold_days SET ocpi_unknown_share = -0.01", "ratio is outside 0 to 1"),
        ("UPDATE _gold_days SET unobserved_share = 1.01", "ratio is outside 0 to 1"),
        ("INSERT INTO _gold_days SELECT * FROM _gold_days", "has more than one row"),
        ("INSERT INTO _gold_dim SELECT * FROM _gold_dim", "is listed more than once"),
        ("UPDATE _gold_days SET power_class = NULL", "is not published"),
        ("DELETE FROM _gold_days", "differs from the Silver run"),
    ],
)
def test_each_rule_stops_the_write(lake, monkeypatch, damage, rule):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    build_gold(lake, DAY1)
    before = (_rows(lake), _rows(lake, DIM), _rows(lake, DAYS))

    def damaged_stage(con, day, *, alias):
        stage(con, day, alias=alias)
        con.execute(damage)

    stage = gold._stage
    monkeypatch.setattr(gold, "_stage", damaged_stage)
    with pytest.raises(GoldCheckError, match=f"{rule}: 1 on 2026-12-16"):
        build_gold(lake, DAY1)
    assert (_rows(lake), _rows(lake, DIM), _rows(lake, DAYS)) == before


@pytest.mark.parametrize(
    ("damage", "rule"),
    [
        ("DELETE FROM cw.silver.evse_status_intervals", "do not sum to 86400"),
        ("DELETE FROM cw.silver.dim_charge_points", "is not published"),
        (
            "INSERT INTO cw.silver.dim_charge_points SELECT * FROM cw.silver.dim_charge_points",
            "has more than one row",
        ),
    ],
)
def test_a_broken_silver_day_is_refused_and_the_day_before_is_not(lake, damage, rule):
    for day in (DAY1, DAY2):
        write_silver_day(lake, day, [Point("L1", FULL_DAY)])
    lake.execute(f"{damage} WHERE dt = DATE '2026-12-17'")
    with pytest.raises(GoldCheckError, match=f"{rule}: 1 on 2026-12-17"):
        build_gold(lake, DAY2)
    assert _rows(lake) == _rows(lake, DIM) == _rows(lake, DAYS) == []
    build_gold(lake, DAY1)
    assert stale_days(lake) == [DAY2]


def test_a_failed_write_leaves_the_earlier_rows(lake):
    write_silver_day(lake, DAY1, [Point("L1", FULL_DAY)])
    build_gold(lake, DAY1)
    before = (_rows(lake), _rows(lake, DAYS))
    write_silver_day(lake, DAY1, [Point("L1", [("BLOCKED", 86400)])])
    lake.execute(f"ALTER TABLE {DIM} RENAME TO moved_away")
    with pytest.raises(duckdb.Error, match="dim_charge_points does not exist"):
        build_gold(lake, DAY1)
    assert (_rows(lake), _rows(lake, DAYS)) == before


def test_a_failed_commit_is_the_error_that_is_shown():
    class LostCon:
        def execute(self, sql: str):
            if sql in ("COMMIT", "ROLLBACK"):
                raise duckdb.TransactionException(f"{sql} failed")

    with pytest.raises(duckdb.Error, match="COMMIT failed"):
        gold._write(LostCon(), DAY1, replace_dim=True)  # type: ignore[arg-type]


def test_real_fixture_from_raw_to_the_views(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw"
    day = date(2026, 12, 6)
    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 6, 3, 0, tzinfo=UTC)).name,
        zip_fixture("static.json"),
    )
    for minutes in (0, 10, 20):
        slot = datetime(2026, 12, 6, 6, 0, tzinfo=UTC) + timedelta(minutes=minutes)
        write_raw(raw_root, RawObject("dynamic", slot).name, zip_fixture("dynamic.json"))
    catalog = str(tmp_path / "catalog.ducklake")
    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", catalog)
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(tmp_path / "lake"))
    arguments = ["--day", day.isoformat()]

    assert cli_main(["load", *arguments, "--raw-dir", str(raw_root)]) == 0
    assert cli_main(["validate", *arguments]) == 0
    assert cli_main(["gold", *arguments]) == 1
    assert json.loads(capsys.readouterr().err)["status"] == "failed_prerequisite"
    assert cli_main(["silver", *arguments]) == 0
    silver = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert cli_main(["gold", *arguments]) == 0
    gold = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (gold["event"], gold["status"], gold["is_final"]) == ("gold_build", "built", False)
    assert gold["charge_points"] == silver["published_charge_points"]
    assert cli_main(["gold"]) == 0
    assert capsys.readouterr().out == ""

    con = connect_ducklake(catalog, str(tmp_path / "lake"))
    try:
        attach_gold(con, catalog)
        in_silver = con.execute(
            """
            SELECT SUM(duration_sec) FILTER (WHERE uptime_bucket = 'up'),
                   SUM(duration_sec) FILTER (WHERE uptime_bucket = 'down')
            FROM cw.silver.evse_status_intervals
            """
        ).fetchall()
        for view in ("daily_operator_uptime", "daily_region_uptime", "daily_city_uptime"):
            in_view = con.execute(
                f"SELECT SUM(up_sec), SUM(down_sec) FROM gold_db.gold.{view}"
            ).fetchall()
            assert in_view == in_silver, view
        parties = con.execute(
            "SELECT DISTINCT party_id FROM gold_db.gold.daily_operator_uptime"
        ).fetchall()
        assert {row[0] for row in parties} == {"PPC", "NRG", "LDL", "JLT", "WAV"}
        locations = {row[0] for row in con.execute(f"SELECT location_id FROM {DIM}").fetchall()}
        # Unpublished, unpublished, and missing from the static file.
        assert not locations & {"GR-PPC-Scs32624-L", "GR-NRG-S16", "GR-LDL-S38393180"}
    finally:
        con.close()
