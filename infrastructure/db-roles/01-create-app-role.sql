-- Create the API's own database role: it can read and write rows, and run the
-- two election purge functions. It owns nothing, so it cannot drop, alter or
-- truncate a table or switch off a trigger (CLAUDE.md, "Production database
-- role"). Migrations keep running as the owner (MIGRATION_DATABASE_URL).
--
-- RUN AS: the role that owns the tables (on Neon: neondb_owner), connected to
-- the app's database, in the Neon SQL Editor or psql. Never as a superuser.
--
-- FILL IN the two values on the marked lines below, nothing else:
--   app_role      the new role's name (suggested: ballot_app)
--   app_password  a long random password (Neon asks for at least 60 bits of
--                 entropy, e.g. 32 random letters and digits). Do not reuse one.
--
-- Create the role with this script, not in the Neon Console's Roles page:
-- roles made there are added to neon_superuser, which this role must not be.
--
-- Safe to run again: it creates the role or brings an existing one back to
-- exactly these settings, and repeats the grants. It refuses to run if the
-- password was not filled in, or if you are not the owner of the tables.

DO $script$
DECLARE
    app_role     text := 'ballot_app';                 -- <<< FILL IN (or keep)
    app_password text := 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD';   -- <<< FILL IN
    owner_role   text := current_user;
    t record;
BEGIN
    IF app_password = 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD' OR length(app_password) < 24 THEN
        RAISE EXCEPTION 'Fill in app_password (at least 24 characters) before running this script.';
    END IF;
    IF app_role = owner_role THEN
        RAISE EXCEPTION 'The app role must not be the owner role (%).', owner_role;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'alembic_version'
                   AND tableowner = owner_role) THEN
        RAISE EXCEPTION 'Run this as the role that owns the tables (you are %).', owner_role;
    END IF;

    -- 1. The role: LOGIN and nothing else. The password is set in a statement
    --    of its own, so no error message can ever show it.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role) THEN
        -- Run again: the attributes only a superuser could change must already be off.
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role
                   AND (rolsuper OR rolreplication OR rolbypassrls)) THEN
            RAISE EXCEPTION 'Role % exists with SUPERUSER, REPLICATION or BYPASSRLS. Stop and ask.', app_role;
        END IF;
        EXECUTE format('ALTER ROLE %I LOGIN NOCREATEDB NOCREATEROLE INHERIT', app_role);
    ELSE
        EXECUTE format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT',
                       app_role);
    END IF;
    BEGIN
        EXECUTE format('ALTER ROLE %I PASSWORD %L', app_role, app_password);
    EXCEPTION WHEN OTHERS THEN
        -- Re-raise without the statement (which holds the password).
        RAISE EXCEPTION 'Could not set the password for %: %', app_role, SQLERRM;
    END;

    -- 2. Reach the database and the schema (no CREATE on either).
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), app_role);
    EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', app_role);

    -- 3. Rows in every table the owner has now; sequences.
    --    Never TRIGGER, TRUNCATE or REFERENCES.
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = owner_role LOOP
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.%I TO %I', t.tablename, app_role);
    END LOOP;
    FOR t IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind = 'S' AND pg_get_userbyid(c.relowner) = owner_role LOOP
        EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE public.%I TO %I', t.relname, app_role);
    END LOOP;

    -- 4. The two election purge functions (exact argument lists). Their
    --    internal helpers stay closed to the app.
    EXECUTE format('GRANT EXECUTE ON FUNCTION public.purge_election(uuid, uuid, text, text, text) TO %I', app_role);
    EXECUTE format('GRANT EXECUTE ON FUNCTION public.purge_election_day(uuid, uuid, text, text, text) TO %I',
                   app_role);

    -- 5. Tables and sequences that future migrations create (as the owner)
    --    are granted the same way automatically. Functions are not: a new
    --    function closed to PUBLIC must be granted on purpose.
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                   'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I', owner_role, app_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                   'GRANT USAGE, SELECT ON SEQUENCES TO %I', owner_role, app_role);

    RAISE NOTICE 'Role % is ready. Now run 02-verify-app-role.sql.', app_role;
END
$script$;
