-- Gold tables and views (docs/specs/transitions-gold.md section 7).
-- Runs unchanged on Postgres and on DuckDB, and is safe to repeat.

CREATE SCHEMA IF NOT EXISTS gold;

-- The days that Gold holds, and the Silver run that each one came from.
CREATE TABLE IF NOT EXISTS gold.days (
    dt DATE PRIMARY KEY,
    status TEXT NOT NULL,
    is_final BOOLEAN NOT NULL,
    charge_points INTEGER NOT NULL,
    archive_slot_count INTEGER NOT NULL,
    silver_built_at_utc TIMESTAMPTZ NOT NULL,
    silver_rules INTEGER NOT NULL
);

-- The published charge points of the latest built day.
CREATE TABLE IF NOT EXISTS gold.dim_charge_points (
    as_of_dt DATE NOT NULL,
    location_id TEXT NOT NULL,
    evse_uid TEXT NOT NULL,
    evse_id TEXT,
    party_id TEXT,
    city_raw TEXT,
    city_latin TEXT,
    elstat_region_code TEXT NOT NULL,
    elstat_region_name TEXT NOT NULL,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    parking_type TEXT,
    power_class TEXT NOT NULL,
    max_power_kw DOUBLE PRECISION,
    power_band TEXT NOT NULL,
    connector_count INTEGER NOT NULL,
    has_renewable_energy_mix BOOLEAN,
    in_dynamic_on_dt BOOLEAN NOT NULL,
    has_tariff_on_dt BOOLEAN,
    PRIMARY KEY (location_id, evse_uid)
);

-- One row per charge point and UTC day. The seconds of a row sum to 86,400.
CREATE TABLE IF NOT EXISTS gold.daily_evse_uptime (
    dt DATE NOT NULL,
    location_id TEXT NOT NULL,
    evse_uid TEXT NOT NULL,
    party_id TEXT,
    power_class TEXT NOT NULL,
    power_band TEXT NOT NULL,
    city_latin TEXT,
    elstat_region_code TEXT NOT NULL,
    elstat_region_name TEXT NOT NULL,
    up_sec INTEGER NOT NULL,
    down_sec INTEGER NOT NULL,
    outoforder_sec INTEGER NOT NULL,
    inoperative_sec INTEGER NOT NULL,
    blocked_sec INTEGER NOT NULL,
    ocpi_unknown_sec INTEGER NOT NULL,
    not_live_sec INTEGER NOT NULL,
    invalid_sec INTEGER NOT NULL,
    unobserved_sec INTEGER NOT NULL,
    archive_gap_sec INTEGER NOT NULL,
    evse_absent_sec INTEGER NOT NULL,
    known_live_sec INTEGER NOT NULL,
    total_window_sec INTEGER NOT NULL,
    uptime_share DOUBLE PRECISION,
    coverage_share DOUBLE PRECISION NOT NULL,
    ocpi_unknown_share DOUBLE PRECISION NOT NULL,
    unobserved_share DOUBLE PRECISION NOT NULL,
    transition_count INTEGER NOT NULL,
    stale_slot_share DOUBLE PRECISION,
    has_tariff BOOLEAN,
    is_final BOOLEAN NOT NULL,
    PRIMARY KEY (dt, location_id, evse_uid)
);

-- Postgres cannot rename or remove a column of an existing view, so the views start anew.
DROP VIEW IF EXISTS gold.daily_operator_uptime;
DROP VIEW IF EXISTS gold.daily_region_uptime;
DROP VIEW IF EXISTS gold.daily_city_uptime;

-- The three views below differ only in what they group by. Every ratio divides two sums of
-- seconds, never an average of ratios.

CREATE VIEW gold.daily_operator_uptime AS
SELECT
    dt,
    party_id,
    power_class,
    COUNT(*) AS charge_point_count,
    COUNT(*) FILTER (WHERE known_live_sec > 0) AS active_with_known_live_count,
    CAST(SUM(up_sec) AS BIGINT) AS up_sec,
    CAST(SUM(down_sec) AS BIGINT) AS down_sec,
    CAST(SUM(outoforder_sec) AS BIGINT) AS outoforder_sec,
    CAST(SUM(inoperative_sec) AS BIGINT) AS inoperative_sec,
    CAST(SUM(blocked_sec) AS BIGINT) AS blocked_sec,
    CAST(SUM(known_live_sec) AS BIGINT) AS known_live_sec,
    CAST(SUM(ocpi_unknown_sec) AS BIGINT) AS ocpi_unknown_sec,
    CAST(SUM(not_live_sec) AS BIGINT) AS not_live_sec,
    CAST(SUM(invalid_sec) AS BIGINT) AS invalid_sec,
    CAST(SUM(unobserved_sec) AS BIGINT) AS unobserved_sec,
    CAST(SUM(total_window_sec) AS BIGINT) AS total_window_sec,
    CAST(SUM(up_sec) AS DOUBLE PRECISION) / NULLIF(SUM(known_live_sec), 0) AS uptime_share,
    CAST(SUM(known_live_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS coverage_share,
    CAST(SUM(ocpi_unknown_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS ocpi_unknown_share,
    CAST(SUM(unobserved_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS unobserved_share,
    CAST(SUM(transition_count) AS BIGINT) AS transition_count,
    CAST(SUM(transition_count) AS DOUBLE PRECISION) / COUNT(*) AS transitions_per_evse,
    AVG(stale_slot_share) AS avg_stale_slot_share,
    CAST(COUNT(*) FILTER (WHERE has_tariff) AS DOUBLE PRECISION) / COUNT(*)
        AS tariffed_charge_point_share,
    BOOL_AND(is_final) AS is_final
FROM gold.daily_evse_uptime
GROUP BY dt, party_id, power_class;

CREATE VIEW gold.daily_region_uptime AS
SELECT
    dt,
    elstat_region_code,
    elstat_region_name,
    power_class,
    COUNT(*) AS charge_point_count,
    COUNT(*) FILTER (WHERE known_live_sec > 0) AS active_with_known_live_count,
    CAST(SUM(up_sec) AS BIGINT) AS up_sec,
    CAST(SUM(down_sec) AS BIGINT) AS down_sec,
    CAST(SUM(outoforder_sec) AS BIGINT) AS outoforder_sec,
    CAST(SUM(inoperative_sec) AS BIGINT) AS inoperative_sec,
    CAST(SUM(blocked_sec) AS BIGINT) AS blocked_sec,
    CAST(SUM(known_live_sec) AS BIGINT) AS known_live_sec,
    CAST(SUM(ocpi_unknown_sec) AS BIGINT) AS ocpi_unknown_sec,
    CAST(SUM(not_live_sec) AS BIGINT) AS not_live_sec,
    CAST(SUM(invalid_sec) AS BIGINT) AS invalid_sec,
    CAST(SUM(unobserved_sec) AS BIGINT) AS unobserved_sec,
    CAST(SUM(total_window_sec) AS BIGINT) AS total_window_sec,
    CAST(SUM(up_sec) AS DOUBLE PRECISION) / NULLIF(SUM(known_live_sec), 0) AS uptime_share,
    CAST(SUM(known_live_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS coverage_share,
    CAST(SUM(ocpi_unknown_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS ocpi_unknown_share,
    CAST(SUM(unobserved_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS unobserved_share,
    CAST(SUM(transition_count) AS BIGINT) AS transition_count,
    CAST(SUM(transition_count) AS DOUBLE PRECISION) / COUNT(*) AS transitions_per_evse,
    AVG(stale_slot_share) AS avg_stale_slot_share,
    CAST(COUNT(*) FILTER (WHERE has_tariff) AS DOUBLE PRECISION) / COUNT(*)
        AS tariffed_charge_point_share,
    BOOL_AND(is_final) AS is_final
FROM gold.daily_evse_uptime
GROUP BY dt, elstat_region_code, elstat_region_name, power_class;

CREATE VIEW gold.daily_city_uptime AS
SELECT
    dt,
    city_latin,
    elstat_region_code,
    power_class,
    COUNT(*) AS charge_point_count,
    COUNT(*) FILTER (WHERE known_live_sec > 0) AS active_with_known_live_count,
    CAST(SUM(up_sec) AS BIGINT) AS up_sec,
    CAST(SUM(down_sec) AS BIGINT) AS down_sec,
    CAST(SUM(outoforder_sec) AS BIGINT) AS outoforder_sec,
    CAST(SUM(inoperative_sec) AS BIGINT) AS inoperative_sec,
    CAST(SUM(blocked_sec) AS BIGINT) AS blocked_sec,
    CAST(SUM(known_live_sec) AS BIGINT) AS known_live_sec,
    CAST(SUM(ocpi_unknown_sec) AS BIGINT) AS ocpi_unknown_sec,
    CAST(SUM(not_live_sec) AS BIGINT) AS not_live_sec,
    CAST(SUM(invalid_sec) AS BIGINT) AS invalid_sec,
    CAST(SUM(unobserved_sec) AS BIGINT) AS unobserved_sec,
    CAST(SUM(total_window_sec) AS BIGINT) AS total_window_sec,
    CAST(SUM(up_sec) AS DOUBLE PRECISION) / NULLIF(SUM(known_live_sec), 0) AS uptime_share,
    CAST(SUM(known_live_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS coverage_share,
    CAST(SUM(ocpi_unknown_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS ocpi_unknown_share,
    CAST(SUM(unobserved_sec) AS DOUBLE PRECISION) / SUM(total_window_sec) AS unobserved_share,
    CAST(SUM(transition_count) AS BIGINT) AS transition_count,
    CAST(SUM(transition_count) AS DOUBLE PRECISION) / COUNT(*) AS transitions_per_evse,
    AVG(stale_slot_share) AS avg_stale_slot_share,
    CAST(COUNT(*) FILTER (WHERE has_tariff) AS DOUBLE PRECISION) / COUNT(*)
        AS tariffed_charge_point_share,
    BOOL_AND(is_final) AS is_final
FROM gold.daily_evse_uptime
GROUP BY dt, city_latin, elstat_region_code, power_class;
