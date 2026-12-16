-- Read-only check of the app role. Changes nothing.
--
-- RUN AS: the owner (neondb_owner) or the app role itself. If you chose a
-- name other than ballot_app, change it on the marked line.
--
-- Every row should say PASS. Any FAIL: do not switch the app to this role.

WITH cfg AS (SELECT 'ballot_app'::text AS app_role),                     -- <<< role name
r AS (SELECT r.* FROM pg_roles r, cfg WHERE r.rolname = cfg.app_role),
owner AS (SELECT tableowner AS name FROM pg_tables WHERE schemaname = 'public' AND tablename = 'alembic_version'),
tabs AS (SELECT format('public.%I', tablename) AS t FROM pg_tables, owner
         WHERE schemaname = 'public' AND tableowner = owner.name),
seqs AS (SELECT format('public.%I', c.relname) AS s FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, owner
         WHERE n.nspname = 'public' AND c.relkind = 'S' AND pg_get_userbyid(c.relowner) = owner.name),
checks AS (
    SELECT 1 AS n, 'The role exists and can sign in' AS claim,
           EXISTS (SELECT 1 FROM r WHERE rolcanlogin) AS ok
    UNION ALL SELECT 2, 'No superuser, CREATEROLE, CREATEDB, REPLICATION or BYPASSRLS',
           EXISTS (SELECT 1 FROM r WHERE NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
    UNION ALL SELECT 3, 'It is a member of no other role (not neon_superuser, nothing)',
           NOT EXISTS (SELECT 1 FROM pg_auth_members m JOIN r ON m.member = r.oid)
    UNION ALL SELECT 4, 'It owns nothing in this database (tables, sequences, views, functions, types, schemas)',
           NOT EXISTS (SELECT 1 FROM pg_class c JOIN r ON c.relowner = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_proc p JOIN r ON p.proowner = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_type ty JOIN r ON ty.typowner = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_namespace ns JOIN r ON ns.nspowner = r.oid)
           AND NOT EXISTS (SELECT 1 FROM pg_database d JOIN r ON d.datdba = r.oid)
    UNION ALL SELECT 5, 'It is not the owner of the tables',
           NOT EXISTS (SELECT 1 FROM owner, cfg WHERE owner.name = cfg.app_role)
    UNION ALL SELECT 6, 'It cannot create anything in the database or in schema public',
           NOT has_database_privilege((SELECT app_role FROM cfg), current_database(), 'CREATE')
           AND NOT has_schema_privilege((SELECT app_role FROM cfg), 'public', 'CREATE')
    UNION ALL SELECT 7, 'It can read and write rows in every table the owner has',
           NOT EXISTS (SELECT 1 FROM tabs, cfg WHERE NOT (
                       has_table_privilege(cfg.app_role, tabs.t, 'SELECT') AND has_table_privilege(cfg.app_role, tabs.t, 'INSERT')
                       AND has_table_privilege(cfg.app_role, tabs.t, 'UPDATE') AND has_table_privilege(cfg.app_role, tabs.t, 'DELETE')))
    UNION ALL SELECT 8, 'It has no TRIGGER, TRUNCATE or REFERENCES on any table (so it cannot switch a trigger off)',
           NOT EXISTS (SELECT 1 FROM tabs, cfg WHERE has_table_privilege(cfg.app_role, tabs.t, 'TRIGGER, TRUNCATE, REFERENCES'))
    UNION ALL SELECT 9, 'It can use every sequence',
           NOT EXISTS (SELECT 1 FROM seqs, cfg WHERE NOT has_sequence_privilege(cfg.app_role, seqs.s, 'USAGE'))
    UNION ALL SELECT 10, 'It can run purge_election and purge_election_day',
           has_function_privilege((SELECT app_role FROM cfg), 'public.purge_election(uuid, uuid, text, text, text)', 'EXECUTE')
           AND has_function_privilege((SELECT app_role FROM cfg), 'public.purge_election_day(uuid, uuid, text, text, text)', 'EXECUTE')
    UNION ALL SELECT 11, 'PUBLIC cannot run the purge functions or their trigger-switching helper',
           NOT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                       WHERE p.proname IN ('purge_election', 'purge_election_day', '_purge_guards', '_purge_election_rows')
                       AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')
    UNION ALL SELECT 12, 'It cannot run the internal helpers that switch triggers off or delete rows',
           NOT has_function_privilege((SELECT app_role FROM cfg), 'public._purge_guards(boolean)', 'EXECUTE')
           AND NOT has_function_privilege((SELECT app_role FROM cfg), 'public._purge_election_rows(uuid)', 'EXECUTE')
    UNION ALL SELECT 13, 'Future tables and sequences made by the owner are granted to it automatically',
           (SELECT count(*) FROM pg_default_acl d, aclexplode(d.defaclacl) a, owner, cfg
            WHERE d.defaclrole = owner.name::regrole AND d.defaclnamespace = 'public'::regnamespace
              AND a.grantee = cfg.app_role::regrole
              AND ((d.defaclobjtype = 'r' AND a.privilege_type IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE'))
                OR (d.defaclobjtype = 'S' AND a.privilege_type IN ('USAGE', 'SELECT')))) = 6
          AND NOT EXISTS (SELECT 1 FROM pg_default_acl d, aclexplode(d.defaclacl) a, cfg
            WHERE a.grantee = cfg.app_role::regrole AND a.privilege_type IN ('TRIGGER', 'TRUNCATE', 'REFERENCES'))
)
SELECT n, CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS result, claim FROM checks ORDER BY n;
