-- Proof by trying, signed in AS THE APP ROLE (ballot_app). Changes nothing.
--
-- Each forbidden action is attempted and must be refused by Postgres
-- ("permission denied" / "must be owner"). The purge functions are called with
-- an id that matches nobody: they must run (no "permission denied") and stop
-- at their own first check ("only an active super admin can delete").
-- Everything happens in one block: if any forbidden action were allowed, the
-- block fails at the end and Postgres undoes all of it.
--
-- Result: a NOTICE "ALL PASS" with one line per check, or an ERROR naming
-- what went wrong.

DO $check$
DECLARE
    report text := '';
    failed int := 0;
    zero uuid := '00000000-0000-0000-0000-000000000000';

    -- Must be refused for lack of privilege.
    refused text[] := ARRAY[
        'ALTER TABLE public.result_versions DISABLE TRIGGER result_versions_append_only',
        'ALTER TABLE public.audit_log DISABLE TRIGGER USER',
        'ALTER TABLE public.result_versions ADD COLUMN app_role_probe int',
        'DROP TABLE public.result_versions',
        'TRUNCATE public.audit_log',
        'CREATE TABLE public.app_role_probe (x int)',
        'SELECT public._purge_guards(false)',
        'SELECT public._purge_election_rows(''00000000-0000-0000-0000-000000000000'')'
    ];
    stmt text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'alembic_version'
               AND tableowner = current_user) THEN
        RAISE EXCEPTION 'You are signed in as the owner (%). Sign in as the app role to run this check.', current_user;
    END IF;

    FOREACH stmt IN ARRAY refused LOOP
        BEGIN
            EXECUTE stmt;
            failed := failed + 1;
            report := report || E'\nFAIL  allowed: ' || stmt;
        EXCEPTION WHEN insufficient_privilege THEN
            report := report || E'\nPASS  refused: ' || stmt;
        END;
    END LOOP;

    -- Reading rows works.
    BEGIN
        PERFORM count(*) FROM public.elections;
        report := report || E'\nPASS  can read: elections';
    EXCEPTION WHEN insufficient_privilege THEN
        failed := failed + 1;
        report := report || E'\nFAIL  cannot read: elections';
    END;

    -- The purge functions run (and refuse an unknown actor straight away).
    FOREACH stmt IN ARRAY ARRAY['purge_election', 'purge_election_day'] LOOP
        BEGIN
            EXECUTE format('SELECT public.%I($1, $1, ''check'', ''check'', NULL)', stmt) USING zero;
            failed := failed + 1;
            report := report || E'\nFAIL  ' || stmt || ' did not stop at its first check';
        EXCEPTION
            WHEN insufficient_privilege THEN
                failed := failed + 1;
                report := report || E'\nFAIL  cannot run: ' || stmt;
            WHEN OTHERS THEN
                IF SQLERRM LIKE 'purge: only an active super admin%' THEN
                    report := report || E'\nPASS  can run: ' || stmt || ' (stopped at its first check, as it should)';
                ELSE
                    failed := failed + 1;
                    report := report || E'\nFAIL  ' || stmt || ': ' || SQLERRM;
                END IF;
        END;
    END LOOP;

    IF failed > 0 THEN
        RAISE EXCEPTION 'APP ROLE CHECK FAILED (% problem(s)); nothing was changed.%', failed, report;
    END IF;
    RAISE NOTICE 'ALL PASS (signed in as %)%', current_user, report;
END
$check$;
