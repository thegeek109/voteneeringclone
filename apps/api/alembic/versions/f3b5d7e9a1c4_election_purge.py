"""Deleting an election or an election day: one owner-run database function.

The append-only triggers stay as they are. The only way to remove an
election's rows is through these SECURITY DEFINER functions, owned by the role
that runs the migrations (the table owner):

election_tombstones           permanent record of every deletion (never
                              deleted; only the file-removal columns may be
                              updated, by a trigger's rule)
election_purge_counts(e)      what deleting election e would remove (counts)
election_purge_blocker(e,day) why it may not be deleted now, or NULL
purge_election(e, actor, reason, confirm_name, ip)
purge_election_day(day, actor, reason, confirm_name, ip)

Each purge runs in the caller's transaction: it checks the actor is an active
super admin, the confirmation is the exact name, a reason is given and nothing
blocks it; writes the tombstone first; then, inside the same transaction,
switches off ONLY the named append-only guards of the tables on its allow-list,
deletes in dependency order, switches the guards back on, and writes an audit
entry. Catalog changes are transactional, so no other session ever sees a
guard off; any error rolls everything back, tombstone included. The audit log
is never touched except for the one new entry.

Never removed: polling units, wards, LGAs and every other national area,
users, parties, the audit log, the tombstones, other elections and days.

Additive only: the code deployed before this keeps working (it never calls
these functions).

Revision ID: f3b5d7e9a1c4
Revises: d1f3a5c7e9b2
Create Date: 2026-12-07 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3b5d7e9a1c4"
down_revision: Union[str, Sequence[str], None] = "d1f3a5c7e9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, trigger): the guards the purge switches off for its own transaction
# only. Every one is a "never deleted" guard on a table on the allow-list.
GUARDS = (
    ("evidence_photos", "evidence_photos_fixed"),
    ("extracted_results", "extracted_results_append_only"),
    ("result_versions", "result_versions_append_only"),
    ("result_reviews", "result_reviews_append_only"),
    ("agent_check_ins", "agent_check_ins_append_only"),
    ("agent_status_updates", "agent_status_updates_append_only"),
    ("irev_documents", "irev_documents_fixed"),
    ("irev_readings", "irev_readings_append_only"),
    ("inec_explanations", "inec_explanations_append_only"),
    ("escalation_events", "escalation_events_append_only"),
    ("agent_calls", "agent_calls_guard"),
    ("collation_photos", "collation_photos_fixed"),
    ("collation_readings", "collation_readings_append_only"),
    ("collation_result_versions", "collation_result_versions_append_only"),
)

SQL = """
CREATE OR REPLACE FUNCTION election_tombstones_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'election tombstones are never deleted';
    END IF;
    IF (NEW.id, NEW.kind, NEW.election_id, NEW.election_day_id, NEW.name, NEW.election_type, NEW.election_date,
        NEW.is_test, NEW.elections, NEW.counts, NEW.reason, NEW.deleted_by_id, NEW.deleted_at, NEW.ip,
        NEW.storage_keys)
       IS DISTINCT FROM
       (OLD.id, OLD.kind, OLD.election_id, OLD.election_day_id, OLD.name, OLD.election_type, OLD.election_date,
        OLD.is_test, OLD.elections, OLD.counts, OLD.reason, OLD.deleted_by_id, OLD.deleted_at, OLD.ip,
        OLD.storage_keys) THEN
        RAISE EXCEPTION 'an election tombstone is never changed (only its file-removal record is)';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER election_tombstones_fixed BEFORE UPDATE OR DELETE ON election_tombstones
FOR EACH ROW EXECUTE FUNCTION election_tombstones_guard();

-- What deleting one election would remove, table by table.
CREATE OR REPLACE FUNCTION election_purge_counts(p_election uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
    SELECT jsonb_build_object(
        'areas', (SELECT count(*) FROM election_constituencies WHERE election_id = p_election),
        'agent_assignments', (SELECT count(*) FROM agent_assignments WHERE election_id = p_election),
        'results', (SELECT count(*) FROM results WHERE election_id = p_election),
        'result_versions', (SELECT count(*) FROM result_versions WHERE election_id = p_election),
        'result_reviews', (SELECT count(*) FROM result_reviews rr JOIN results r ON r.id = rr.result_id
                           WHERE r.election_id = p_election),
        'photos', (SELECT count(*) FROM evidence_photos WHERE election_id = p_election),
        'ocr_readings', (SELECT count(*) FROM extracted_results WHERE election_id = p_election),
        'collation_results', (SELECT count(*) FROM collation_results WHERE election_id = p_election),
        'collation_result_versions', (SELECT count(*) FROM collation_result_versions WHERE election_id = p_election),
        'collation_photos', (SELECT count(*) FROM collation_photos WHERE election_id = p_election),
        'collation_readings', (SELECT count(*) FROM collation_readings WHERE election_id = p_election),
        'check_ins', (SELECT count(*) FROM agent_check_ins WHERE election_id = p_election
                      OR assignment_id IN (SELECT id FROM agent_assignments WHERE election_id = p_election)),
        'status_updates', (SELECT count(*) FROM agent_status_updates WHERE check_in_id IN (
                              SELECT id FROM agent_check_ins WHERE election_id = p_election
                              OR assignment_id IN (SELECT id FROM agent_assignments WHERE election_id = p_election))),
        'calls', (SELECT count(*) FROM agent_calls WHERE election_id = p_election),
        'irev_documents', (SELECT count(*) FROM irev_documents WHERE election_id = p_election),
        'irev_readings', (SELECT count(*) FROM irev_readings WHERE election_id = p_election),
        'irev_postings', (SELECT count(*) FROM irev_postings WHERE election_id = p_election),
        'irev_wards', (SELECT count(*) FROM irev_wards WHERE election_id = p_election),
        'irev_sources', (SELECT count(*) FROM irev_sources WHERE election_id = p_election),
        'inec_comparisons', (SELECT count(*) FROM inec_comparisons WHERE election_id = p_election),
        'inec_explanations', (SELECT count(*) FROM inec_explanations WHERE election_id = p_election),
        'escalations', (SELECT count(*) FROM escalations WHERE election_id = p_election),
        'escalation_events', (SELECT count(*) FROM escalation_events ev JOIN escalations es ON es.id = ev.escalation_id
                              WHERE es.election_id = p_election)
    )
$$;

-- The jobs that name the election's rows (photo, version, IReV document, the election).
CREATE OR REPLACE FUNCTION election_purge_jobs(p_election uuid) RETURNS TABLE (id uuid, status text)
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
    SELECT j.id, j.status::text FROM jobs j
    WHERE j.payload->>'election_id' = p_election::text
       OR j.payload->>'photo_id' IN (SELECT ep.id::text FROM evidence_photos ep WHERE ep.election_id = p_election
                                     UNION ALL SELECT cp.id::text FROM collation_photos cp WHERE cp.election_id = p_election)
       OR j.payload->>'version_id' IN (SELECT rv.id::text FROM result_versions rv WHERE rv.election_id = p_election
                                       UNION ALL SELECT cv.id::text FROM collation_result_versions cv
                                                 WHERE cv.election_id = p_election)
       OR j.payload->>'document_id' IN (SELECT d.id::text FROM irev_documents d WHERE d.election_id = p_election)
$$;

-- Why the election may not be deleted now (NULL: it may). p_whole_day: the
-- whole day goes too, so check-ins shared with its other elections do not block.
CREATE OR REPLACE FUNCTION election_purge_blocker(p_election uuid, p_whole_day boolean) RETURNS text
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp AS $$
DECLARE
    e elections;
    d election_days;
    lagos_today date := (now() AT TIME ZONE 'Africa/Lagos')::date;
BEGIN
    SELECT * INTO e FROM elections WHERE id = p_election;
    IF NOT FOUND THEN
        RETURN 'This election no longer exists.';
    END IF;
    IF e.is_current THEN
        RETURN 'This is the current election. Make another election current first.';
    END IF;
    IF NOT e.is_test THEN
        IF e.election_day_id IS NOT NULL THEN
            SELECT * INTO d FROM election_days WHERE id = e.election_day_id;
            IF d.starts_at <= now() AND now() < d.ends_at THEN
                RETURN 'Its election day is in progress. A real election cannot be deleted while its day is live.';
            END IF;
        ELSIF e.election_date = lagos_today THEN
            RETURN 'It is being held today. A real election cannot be deleted on its own day.';
        END IF;
    END IF;
    IF NOT p_whole_day AND e.election_day_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM elections o WHERE o.election_day_id = e.election_day_id AND o.id <> e.id)
       AND EXISTS (SELECT 1 FROM agent_check_ins c WHERE c.election_id = p_election
                   OR c.assignment_id IN (SELECT a.id FROM agent_assignments a WHERE a.election_id = p_election)) THEN
        RETURN 'Agents checked in against this election, and a check-in covers every election of the day. '
               'Delete the whole day instead, or keep this election.';
    END IF;
    IF EXISTS (SELECT 1 FROM election_purge_jobs(p_election) j WHERE j.status = 'running') THEN
        RETURN 'A background job is working on this election''s photos or results right now. Try again in a minute.';
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION _purge_require_actor(p_actor uuid) RETURNS void
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_actor AND role = 'super_admin' AND is_active) THEN
        RAISE EXCEPTION 'purge: only an active super admin can delete an election' USING ERRCODE = 'P0001';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION _purge_guards(p_on boolean) RETURNS void
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
__GUARDS__
END $$;

-- The allow-list, in dependency order. Called only by the purge functions,
-- with the guards off.
CREATE OR REPLACE FUNCTION _purge_election_rows(p_election uuid) RETURNS void
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    DELETE FROM jobs WHERE id IN (SELECT j.id FROM election_purge_jobs(p_election) j);
    UPDATE results SET current_version_id = NULL WHERE election_id = p_election;
    UPDATE collation_results SET current_version_id = NULL WHERE election_id = p_election;
    DELETE FROM inec_comparisons WHERE election_id = p_election;
    DELETE FROM escalation_events WHERE escalation_id IN (SELECT id FROM escalations WHERE election_id = p_election);
    DELETE FROM escalations WHERE election_id = p_election;
    DELETE FROM inec_explanations WHERE election_id = p_election;
    DELETE FROM irev_readings WHERE election_id = p_election;
    DELETE FROM irev_postings WHERE election_id = p_election;
    DELETE FROM irev_documents WHERE election_id = p_election;
    DELETE FROM irev_wards WHERE election_id = p_election;
    DELETE FROM irev_sources WHERE election_id = p_election;
    DELETE FROM result_reviews WHERE result_id IN (SELECT id FROM results WHERE election_id = p_election);
    DELETE FROM result_versions WHERE election_id = p_election;
    DELETE FROM extracted_results WHERE election_id = p_election;
    DELETE FROM results WHERE election_id = p_election;
    DELETE FROM evidence_photos WHERE election_id = p_election;
    DELETE FROM collation_result_versions WHERE election_id = p_election;
    DELETE FROM collation_readings WHERE election_id = p_election;
    DELETE FROM collation_results WHERE election_id = p_election;
    DELETE FROM collation_photos WHERE election_id = p_election;
    DELETE FROM agent_status_updates WHERE check_in_id IN (
        SELECT id FROM agent_check_ins WHERE election_id = p_election
        OR assignment_id IN (SELECT id FROM agent_assignments WHERE election_id = p_election));
    DELETE FROM agent_check_ins WHERE election_id = p_election
        OR assignment_id IN (SELECT id FROM agent_assignments WHERE election_id = p_election);
    DELETE FROM agent_calls WHERE election_id = p_election;
    UPDATE agent_assignments SET copied_from_id = NULL
        WHERE copied_from_id IN (SELECT id FROM agent_assignments WHERE election_id = p_election);
    DELETE FROM agent_assignments WHERE election_id = p_election;
    -- Its areas, parties, reporting stages, candidates and coverage go with it (ON DELETE CASCADE).
    DELETE FROM elections WHERE id = p_election;
END $$;

CREATE OR REPLACE FUNCTION _purge_storage_keys(p_election uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = public, pg_temp AS $$
    SELECT coalesce(jsonb_agg(k ORDER BY k), '[]'::jsonb) FROM (
        SELECT storage_key AS k FROM evidence_photos WHERE election_id = p_election
        UNION SELECT storage_key FROM collation_photos WHERE election_id = p_election
        UNION SELECT storage_key FROM irev_documents WHERE election_id = p_election
    ) keys
$$;

CREATE OR REPLACE FUNCTION purge_election(p_election uuid, p_actor uuid, p_reason text, p_confirm_name text,
                                          p_ip text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    e elections;
    blocker text;
    counts jsonb;
    keys jsonb;
    tomb uuid;
BEGIN
    PERFORM _purge_require_actor(p_actor);
    SELECT * INTO e FROM elections WHERE id = p_election FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'purge: this election no longer exists' USING ERRCODE = 'P0002';
    END IF;
    IF p_confirm_name IS DISTINCT FROM e.name THEN
        RAISE EXCEPTION 'purge: type the election''s exact name to confirm' USING ERRCODE = 'P0001';
    END IF;
    IF length(btrim(coalesce(p_reason, ''))) < 3 THEN
        RAISE EXCEPTION 'purge: say why it is being deleted' USING ERRCODE = 'P0001';
    END IF;
    blocker := election_purge_blocker(p_election, false);
    IF blocker IS NOT NULL THEN
        RAISE EXCEPTION 'purge: %', blocker USING ERRCODE = 'P0001';
    END IF;
    counts := election_purge_counts(p_election);
    keys := _purge_storage_keys(p_election);
    -- The record first: it commits with the deletion, or not at all.
    INSERT INTO election_tombstones (kind, election_id, election_day_id, name, election_type, election_date, is_test,
                                     elections, counts, reason, deleted_by_id, ip, storage_keys)
    VALUES ('election', e.id, e.election_day_id, e.name, e.election_type::text, e.election_date, e.is_test,
            jsonb_build_array(jsonb_build_object('id', e.id, 'name', e.name, 'type', e.election_type::text)),
            counts, btrim(p_reason), p_actor, p_ip, keys)
    RETURNING id INTO tomb;
    PERFORM _purge_guards(false);
    PERFORM _purge_election_rows(p_election);
    PERFORM _purge_guards(true);
    INSERT INTO audit_log (id, actor_id, action, entity_type, entity_id, details, ip, created_at)
    VALUES (gen_random_uuid(), p_actor, 'election.deleted', 'election', p_election::text,
            jsonb_build_object('tombstone_id', tomb, 'name', e.name, 'type', e.election_type::text,
                               'date', e.election_date, 'is_test', e.is_test, 'reason', btrim(p_reason),
                               'counts', counts, 'files', jsonb_array_length(keys)),
            p_ip, now());
    RETURN jsonb_build_object('tombstone_id', tomb, 'counts', counts, 'storage_keys', keys);
END $$;

CREATE OR REPLACE FUNCTION purge_election_day(p_day uuid, p_actor uuid, p_reason text, p_confirm_name text,
                                              p_ip text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    d election_days;
    e record;
    blocker text;
    counts jsonb := '{}'::jsonb;
    one jsonb;
    k text;
    keys jsonb := '[]'::jsonb;
    listed jsonb := '[]'::jsonb;
    day_counts jsonb;
    tomb uuid;
BEGIN
    PERFORM _purge_require_actor(p_actor);
    SELECT * INTO d FROM election_days WHERE id = p_day FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'purge: this election day no longer exists' USING ERRCODE = 'P0002';
    END IF;
    IF p_confirm_name IS DISTINCT FROM d.name THEN
        RAISE EXCEPTION 'purge: type the day''s exact name to confirm' USING ERRCODE = 'P0001';
    END IF;
    IF length(btrim(coalesce(p_reason, ''))) < 3 THEN
        RAISE EXCEPTION 'purge: say why it is being deleted' USING ERRCODE = 'P0001';
    END IF;
    IF d.is_current THEN
        RAISE EXCEPTION 'purge: this is the current day. Make another day current first.' USING ERRCODE = 'P0001';
    END IF;
    IF NOT d.is_test AND d.starts_at <= now() AND now() < d.ends_at THEN
        RAISE EXCEPTION 'purge: this election day is in progress. A real day cannot be deleted while it is live.'
            USING ERRCODE = 'P0001';
    END IF;
    FOR e IN SELECT * FROM elections WHERE election_day_id = p_day ORDER BY id FOR UPDATE LOOP
        blocker := election_purge_blocker(e.id, true);
        IF blocker IS NOT NULL THEN
            RAISE EXCEPTION 'purge: % (%)', blocker, e.name USING ERRCODE = 'P0001';
        END IF;
        one := election_purge_counts(e.id);
        FOR k IN SELECT jsonb_object_keys(one) LOOP
            counts := jsonb_set(counts, ARRAY[k], to_jsonb(coalesce((counts->>k)::bigint, 0) + (one->>k)::bigint));
        END LOOP;
        keys := keys || _purge_storage_keys(e.id);
        listed := listed || jsonb_build_object('id', e.id, 'name', e.name, 'type', e.election_type::text);
    END LOOP;
    day_counts := jsonb_build_object(
        'elections', jsonb_array_length(listed),
        'coalition_assignments', (SELECT count(*) FROM coalition_assignments WHERE election_day_id = p_day),
        'day_list_assignments', (SELECT count(*) FROM agent_assignments
                                 WHERE election_day_id = p_day AND election_id IS NULL),
        'agent_list_uploads', (SELECT count(*) FROM agent_list_uploads WHERE election_day_id = p_day));
    counts := counts || day_counts;
    INSERT INTO election_tombstones (kind, election_id, election_day_id, name, election_type, election_date, is_test,
                                     elections, counts, reason, deleted_by_id, ip, storage_keys)
    VALUES ('day', NULL, d.id, d.name, NULL, d.day_date, d.is_test, listed, counts, btrim(p_reason), p_actor, p_ip,
            keys)
    RETURNING id INTO tomb;
    PERFORM _purge_guards(false);
    FOR e IN SELECT id FROM elections WHERE election_day_id = p_day LOOP
        PERFORM _purge_election_rows(e.id);
    END LOOP;
    -- The day's own rows: its coalition agents' areas, its per-day list rows
    -- (history from before lists by election) and its agent list uploads.
    DELETE FROM coalition_assignments WHERE election_day_id = p_day;
    UPDATE agent_assignments SET copied_from_id = NULL WHERE copied_from_id IN (
        SELECT id FROM agent_assignments WHERE election_day_id = p_day AND election_id IS NULL);
    DELETE FROM agent_status_updates WHERE check_in_id IN (SELECT id FROM agent_check_ins WHERE assignment_id IN (
        SELECT id FROM agent_assignments WHERE election_day_id = p_day AND election_id IS NULL));
    DELETE FROM agent_check_ins WHERE assignment_id IN (
        SELECT id FROM agent_assignments WHERE election_day_id = p_day AND election_id IS NULL);
    DELETE FROM agent_assignments WHERE election_day_id = p_day AND election_id IS NULL;
    DELETE FROM jobs WHERE status <> 'running'
        AND payload->>'upload_id' IN (SELECT id::text FROM agent_list_uploads WHERE election_day_id = p_day);
    DELETE FROM agent_list_uploads WHERE election_day_id = p_day;
    DELETE FROM election_days WHERE id = p_day;  -- its party list goes with it (ON DELETE CASCADE)
    PERFORM _purge_guards(true);
    INSERT INTO audit_log (id, actor_id, action, entity_type, entity_id, details, ip, created_at)
    VALUES (gen_random_uuid(), p_actor, 'election_day.deleted', 'election_day', p_day::text,
            jsonb_build_object('tombstone_id', tomb, 'name', d.name, 'date', d.day_date, 'is_test', d.is_test,
                               'reason', btrim(p_reason), 'elections', listed, 'counts', counts,
                               'files', jsonb_array_length(keys)),
            p_ip, now());
    RETURN jsonb_build_object('tombstone_id', tomb, 'counts', counts, 'storage_keys', keys);
END $$;

-- Nobody but the owner and, explicitly granted, the app's role runs them.
REVOKE ALL ON FUNCTION purge_election(uuid, uuid, text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION purge_election_day(uuid, uuid, text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION _purge_election_rows(uuid) FROM PUBLIC;
"""


def _guards_sql() -> str:
    lines = []
    for table, trigger in GUARDS:
        lines.append(
            f"    IF p_on THEN EXECUTE 'ALTER TABLE {table} ENABLE TRIGGER {trigger}'; "
            f"ELSE EXECUTE 'ALTER TABLE {table} DISABLE TRIGGER {trigger}'; END IF;")
    return "\n".join(lines)


def upgrade() -> None:
    op.create_table(
        "election_tombstones",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=True),
        sa.Column("election_day_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("election_type", sa.String(length=40), nullable=True),
        sa.Column("election_date", sa.Date(), nullable=False),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("elections", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"),
                  nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("deleted_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("storage_keys", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),
        sa.Column("files_removed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("files_failed", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
                  nullable=False),
        sa.Column("files_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("kind IN ('election', 'day')", name="ck_election_tombstones_kind"),
        sa.CheckConstraint("length(btrim(reason)) >= 3", name="ck_election_tombstones_reason"),
    )
    op.create_index("ix_election_tombstones_deleted_at", "election_tombstones", ["deleted_at"])
    op.execute(SQL.replace("__GUARDS__", _guards_sql()))


def downgrade() -> None:
    for fn in ("purge_election_day(uuid, uuid, text, text, text)", "purge_election(uuid, uuid, text, text, text)",
               "_purge_storage_keys(uuid)", "_purge_election_rows(uuid)", "_purge_guards(boolean)",
               "_purge_require_actor(uuid)", "election_purge_blocker(uuid, boolean)", "election_purge_jobs(uuid)",
               "election_purge_counts(uuid)"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    op.execute("DROP TRIGGER IF EXISTS election_tombstones_fixed ON election_tombstones")
    op.execute("DROP FUNCTION IF EXISTS election_tombstones_guard()")
    op.drop_index("ix_election_tombstones_deleted_at", table_name="election_tombstones")
    op.drop_table("election_tombstones")
