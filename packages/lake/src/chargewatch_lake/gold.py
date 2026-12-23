"""Gold: two checked tables in Postgres, written from Silver one day at a time."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from importlib.resources import files
from typing import Any, Literal

import duckdb

from chargewatch_lake.catalog import (
    CATALOG_ALIAS,
    GOLD_ALIAS,
    GOLD_SCHEMA,
    SILVER_SCHEMA,
    sql_quote,
    transaction,
)
from chargewatch_lake.intervals import DAY_SECONDS

GoldStatus = Literal["built", "skipped_empty"]

_BUCKETS = ("up", "down", "ocpi_unknown", "not_live", "invalid", "unobserved")

# Each check returns the day of everything that breaks one rule of section 7.3.
_CHECKS = {
    "the seconds of a charge point do not sum to 86400": f"""
        SELECT dt FROM _gold_days
        WHERE {" + ".join(f"{bucket}_sec" for bucket in _BUCKETS)} <> {DAY_SECONDS}
    """,
    "a ratio is outside 0 to 1": """
        SELECT dt FROM _gold_days
        WHERE uptime_share NOT BETWEEN 0 AND 1
           OR coverage_share NOT BETWEEN 0 AND 1
           OR ocpi_unknown_share NOT BETWEEN 0 AND 1
           OR unobserved_share NOT BETWEEN 0 AND 1
           OR (uptime_share IS NULL) <> (known_live_sec = 0)
    """,
    "a charge point has more than one row": """
        SELECT dt FROM _gold_days GROUP BY dt, location_id, evse_uid HAVING COUNT(*) > 1
    """,
    "a charge point is listed more than once": """
        SELECT as_of_dt FROM _gold_dim GROUP BY as_of_dt, location_id, evse_uid HAVING COUNT(*) > 1
    """,
    "a charge point has intervals but is not published": """
        SELECT dt FROM _gold_days WHERE power_class IS NULL
    """,
    "the number of charge points differs from the Silver run": """
        SELECT r.dt FROM _gold_runs r LEFT JOIN _gold_days d ON d.dt = r.dt
        GROUP BY r.dt, r.charge_points HAVING COUNT(d.dt) <> r.charge_points
    """,
}


class GoldPrerequisiteError(RuntimeError):
    """Gold was requested for a day that Silver has not built."""


class GoldCheckError(RuntimeError):
    """The staged rows break a rule of Gold, so nothing was written."""


@dataclass(frozen=True)
class DayGoldResult:
    """Structured summary for one UTC day in Gold."""

    day: date
    status: GoldStatus
    charge_points: int
    uptime_share: float | None
    coverage_share: float | None
    is_final: bool
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "status": self.status,
            "charge_points": self.charge_points,
            "uptime_share": self.uptime_share,
            "coverage_share": self.coverage_share,
            "is_final": self.is_final,
            "duration_ms": self.duration_ms,
        }


def init_gold_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create the Gold tables that are missing, and recreate the views."""
    script = (files("chargewatch_lake") / "sql" / "gold_schema.sql").read_text(encoding="utf-8")
    current, kind = con.execute(
        "SELECT current_database(), type FROM duckdb_databases() WHERE database_name = ?",
        [GOLD_ALIAS],
    ).fetchall()[0]
    if kind == "postgres":
        with transaction(con):
            for statement in con.extract_statements(script):  # Postgres takes one at a time
                query = sql_quote(statement.query)
                con.execute(f"CALL postgres_execute('{GOLD_ALIAS}', {query})")
        # DuckDB remembers the Postgres tables it has seen, and these may be new.
        con.execute("CALL postgres_clear_cache()")
        return
    con.execute(f"USE {GOLD_ALIAS}")
    try:
        with transaction(con):
            con.execute(script)
    finally:
        con.execute(f"USE {current}")


def _runs_sql(alias: str) -> str:
    """Every Silver run, in the columns of gold.days."""
    return f"""
        SELECT dt, status, COALESCE(is_final, FALSE) AS is_final,
               published_charge_points AS charge_points, archive_slot_count,
               built_at_utc AS silver_built_at_utc,
               COALESCE(CAST(input_revision::JSON ->> 'rules' AS INTEGER), 0) AS silver_rules
        FROM {alias}.{SILVER_SCHEMA}.silver_runs
    """


def stale_days(con: duckdb.DuckDBPyConnection, *, alias: str = CATALOG_ALIAS) -> list[date]:
    """Return the days that Gold lacks, or holds from an earlier state of Silver."""
    rows = con.execute(
        f"""
        SELECT dt FROM (
            {_runs_sql(alias)}
            EXCEPT
            SELECT dt, status, is_final, charge_points, archive_slot_count,
                   silver_built_at_utc, silver_rules
            FROM {GOLD_ALIAS}.{GOLD_SCHEMA}.days
        ) ORDER BY dt
        """
    ).fetchall()
    return [row[0] for row in rows]


def _stage(con: duckdb.DuckDBPyConnection, day: date, *, alias: str) -> None:
    """Copy the day from Silver, and the charge points unless a later day is built."""
    silver = f"{alias}.{SILVER_SCHEMA}"
    buckets = ",\n".join(
        f"COALESCE(SUM(duration_sec) FILTER (WHERE uptime_bucket = '{bucket}'), 0) AS {bucket}_sec"
        for bucket in _BUCKETS
    )
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _gold_runs AS {_runs_sql(alias)} WHERE dt = ?",
        [day],
    )
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _gold_days AS
        WITH seconds AS (
            SELECT
                dt, location_id, evse_uid,
                {buckets},
                COALESCE(SUM(duration_sec) FILTER (WHERE status = 'OUTOFORDER'), 0)
                    AS outoforder_sec,
                COALESCE(SUM(duration_sec) FILTER (WHERE status = 'INOPERATIVE'), 0)
                    AS inoperative_sec,
                COALESCE(SUM(duration_sec) FILTER (WHERE status = 'BLOCKED'), 0) AS blocked_sec,
                COALESCE(SUM(duration_sec) FILTER (WHERE interval_kind = 'archive_gap'), 0)
                    AS archive_gap_sec,
                COALESCE(SUM(duration_sec) FILTER (WHERE interval_kind = 'evse_absent'), 0)
                    AS evse_absent_sec,
                COUNT(*) FILTER (WHERE is_transition_in) AS transition_count
            FROM {silver}.evse_status_intervals
            WHERE dt = ?
            GROUP BY dt, location_id, evse_uid
        ), points AS (
            SELECT * FROM {silver}.dim_charge_points WHERE dt = ?
        )
        SELECT
            dt, location_id, evse_uid,
            p.party_id, p.power_class, p.power_band, p.city_latin,
            p.elstat_region_code, p.elstat_region_name,
            CAST(COALESCE(s.up_sec, 0) AS INTEGER) AS up_sec,
            CAST(COALESCE(s.down_sec, 0) AS INTEGER) AS down_sec,
            CAST(COALESCE(s.outoforder_sec, 0) AS INTEGER) AS outoforder_sec,
            CAST(COALESCE(s.inoperative_sec, 0) AS INTEGER) AS inoperative_sec,
            CAST(COALESCE(s.blocked_sec, 0) AS INTEGER) AS blocked_sec,
            CAST(COALESCE(s.ocpi_unknown_sec, 0) AS INTEGER) AS ocpi_unknown_sec,
            CAST(COALESCE(s.not_live_sec, 0) AS INTEGER) AS not_live_sec,
            CAST(COALESCE(s.invalid_sec, 0) AS INTEGER) AS invalid_sec,
            CAST(COALESCE(s.unobserved_sec, 0) AS INTEGER) AS unobserved_sec,
            CAST(COALESCE(s.archive_gap_sec, 0) AS INTEGER) AS archive_gap_sec,
            CAST(COALESCE(s.evse_absent_sec, 0) AS INTEGER) AS evse_absent_sec,
            CAST(COALESCE(s.up_sec + s.down_sec, 0) AS INTEGER) AS known_live_sec,
            {DAY_SECONDS} AS total_window_sec,
            CAST(s.up_sec AS DOUBLE) / NULLIF(s.up_sec + s.down_sec, 0) AS uptime_share,
            COALESCE(s.up_sec + s.down_sec, 0) / {DAY_SECONDS}.0::DOUBLE AS coverage_share,
            COALESCE(s.ocpi_unknown_sec, 0) / {DAY_SECONDS}.0::DOUBLE AS ocpi_unknown_share,
            COALESCE(s.unobserved_sec, 0) / {DAY_SECONDS}.0::DOUBLE AS unobserved_share,
            CAST(COALESCE(s.transition_count, 0) AS INTEGER) AS transition_count,
            p.stale_slot_share,
            p.has_tariff_on_dt AS has_tariff,
            r.is_final
        FROM points p
        FULL JOIN seconds s USING (dt, location_id, evse_uid)
        JOIN _gold_runs r USING (dt)
        """,
        [day, day],
    )
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _gold_dim AS
        SELECT
            dt AS as_of_dt, location_id, evse_uid, evse_id, party_id, city_raw, city_latin,
            elstat_region_code, elstat_region_name, latitude, longitude, parking_type,
            power_class, max_power_kw, power_band, connector_count, has_renewable_energy_mix,
            in_dynamic_on_dt, has_tariff_on_dt
        FROM {silver}.dim_charge_points
        WHERE dt = (SELECT MAX(dt) FROM {silver}.silver_runs WHERE status = 'built')
          AND dt <= ?
        """,
        [day],
    )


def _check(con: duckdb.DuckDBPyConnection) -> None:
    broken = []
    for rule, sql in _CHECKS.items():
        days = [row[0].isoformat() for row in con.execute(sql).fetchall()]
        if days:
            broken.append(f"{rule}: {len(days)} on {', '.join(sorted(set(days)))}")
    if broken:
        raise GoldCheckError("; ".join(broken))


def _write(con: duckdb.DuckDBPyConnection, day: date, *, replace_dim: bool) -> None:
    """Replace the day, and all charge points if asked, in one transaction."""
    target = f"{GOLD_ALIAS}.{GOLD_SCHEMA}"
    with transaction(con):
        for table, staged in (("daily_evse_uptime", "_gold_days"), ("days", "_gold_runs")):
            con.execute(f"DELETE FROM {target}.{table} WHERE dt = DATE '{day.isoformat()}'")
            con.execute(f"INSERT INTO {target}.{table} BY NAME SELECT * FROM {staged}")
        if replace_dim:
            con.execute(f"DELETE FROM {target}.dim_charge_points")
            con.execute(f"INSERT INTO {target}.dim_charge_points BY NAME SELECT * FROM _gold_dim")


def build_gold(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str = CATALOG_ALIAS,
) -> DayGoldResult:
    """Write one built Silver day to Gold, or nothing at all."""
    started = time.monotonic()
    run = f"SELECT 1 FROM {alias}.{SILVER_SCHEMA}.silver_runs WHERE dt = ?"
    if not con.execute(run, [day]).fetchall():
        raise GoldPrerequisiteError(
            f"Silver has not built {day.isoformat()}; "
            f"run 'chargewatch-lake silver --day {day.isoformat()}' first"
        )
    try:
        _stage(con, day, alias=alias)
        _check(con)
        summary = con.execute(
            """
            SELECT r.dt, r.status, COUNT(d.dt),
                   ROUND(SUM(d.up_sec) / NULLIF(SUM(d.known_live_sec), 0), 4),
                   ROUND(SUM(d.known_live_sec) / SUM(d.total_window_sec), 4),
                   r.is_final
            FROM _gold_runs r LEFT JOIN _gold_days d ON d.dt = r.dt
            GROUP BY r.dt, r.status, r.is_final
            """
        ).fetchall()[0]
        dim_rows = con.execute("SELECT COUNT(*) FROM _gold_dim").fetchall()[0][0]
        _write(con, day, replace_dim=dim_rows > 0)
    finally:
        for table in ("_gold_runs", "_gold_days", "_gold_dim"):
            con.execute(f"DROP TABLE IF EXISTS {table}")
    return DayGoldResult(*summary, duration_ms=int((time.monotonic() - started) * 1000))
