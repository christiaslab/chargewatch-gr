-- The read-only role for Gold (decision #7). Postgres only.
-- The database owner runs it once, after gold_schema.sql. Safe to repeat.
-- The role has no login. When the first consumer needs one, add it to this role with SQL and keep
-- the password outside this repository. A role made in the Neon console joins neon_superuser, and
-- this script refuses it. To try the role with SET ROLE, the owner first runs
-- GRANT agent_ro TO CURRENT_USER.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro') THEN
        CREATE ROLE agent_ro NOLOGIN;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
        WHERE r.rolname = 'agent_ro'
    ) THEN
        RAISE EXCEPTION 'agent_ro belongs to another role and would get its rights';
    END IF;

    -- The DuckLake catalog lives in public. Its owner keeps access.
    REVOKE ALL ON SCHEMA public FROM PUBLIC, agent_ro;
    REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, agent_ro;
    -- REVOKE only warns when somebody else owns the schema.
    IF has_schema_privilege('agent_ro', 'public', 'USAGE, CREATE') THEN
        RAISE EXCEPTION 'agent_ro can still use schema public';
    END IF;

    -- Every role may create temporary tables unless PUBLIC loses that right.
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM agent_ro', current_database());
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO agent_ro', current_database());
END
$$;

-- Start from no rights on gold, then grant reading. ALL TABLES covers views as well.
REVOKE ALL ON SCHEMA gold FROM agent_ro;
REVOKE ALL ON ALL TABLES IN SCHEMA gold FROM agent_ro;
GRANT USAGE ON SCHEMA gold TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO agent_ro;
