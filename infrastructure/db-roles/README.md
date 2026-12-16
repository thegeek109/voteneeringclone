# The API's database role

The API connects as `ballot_app`, a role that owns nothing: it can read and
write rows and run the two election purge functions, but cannot drop, alter or
truncate a table or switch off an append-only trigger. Migrations run as the
owner (on Neon: `neondb_owner`).

| Variable | Used by | Role |
|---|---|---|
| `DATABASE_URL` | the API and the worker | `ballot_app` |
| `MIGRATION_DATABASE_URL` | Alembic only (`preDeployCommand`) | the owner |

Without `MIGRATION_DATABASE_URL`, Alembic uses `DATABASE_URL`, as before.

| Script | Run as | What it does |
|---|---|---|
| `01-create-app-role.sql` | the owner | Creates or resets `ballot_app` (fill in the password), grants rows, sequences, the two purge functions, and default privileges for future tables and sequences. Safe to run again. |
| `02-verify-app-role.sql` | the owner or `ballot_app` | Read-only. 13 checks; every row must say PASS. |
| `03-verify-as-app-role.sql` | `ballot_app` | Tries what must be refused (disable a trigger, alter, drop, truncate, create, the internal helpers) and runs both purge functions with an id that matches nobody. One block, nothing changed. Must end in "ALL PASS". |
| `09-remove-app-role.sql` | the owner | Undo: revokes everything and drops the role (only after the API is back on the owner). |

Create the role with the script, not on the Neon Console's Roles page: roles
made there join `neon_superuser`.

A migration that drops and re-creates a function that is closed to PUBLIC
(such as the purge functions) must grant it to the app role again; tables and
sequences are granted automatically.
