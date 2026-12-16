-- UNDO: remove the app role and everything granted to it.
--
-- Only after the API is back on the owner's address (DATABASE_URL in Railway
-- restored) and has restarted: Postgres refuses to drop a role that still
-- has open connections.
--
-- RUN AS: the owner (neondb_owner). Change the name on the marked line if you
-- did not use ballot_app.

DO $undo$
DECLARE
    app_role   text := 'ballot_app';                    -- <<< role name
    owner_role text := current_user;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role) THEN
        RAISE NOTICE 'Role % does not exist; nothing to undo.', app_role;
        RETURN;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_stat_activity WHERE usename = app_role) THEN
        RAISE EXCEPTION 'Role % still has open connections. Point the API back at the owner first.', app_role;
    END IF;
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                   'REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM %I', owner_role, app_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                   'REVOKE USAGE, SELECT ON SEQUENCES FROM %I', owner_role, app_role);
    EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', app_role);
    EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', app_role);
    EXECUTE format('REVOKE ALL ON FUNCTION public.purge_election(uuid, uuid, text, text, text) FROM %I', app_role);
    EXECUTE format('REVOKE ALL ON FUNCTION public.purge_election_day(uuid, uuid, text, text, text) FROM %I', app_role);
    EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I', app_role);
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM %I', current_database(), app_role);
    EXECUTE format('DROP ROLE %I', app_role);
    RAISE NOTICE 'Role % removed.', app_role;
END
$undo$;
