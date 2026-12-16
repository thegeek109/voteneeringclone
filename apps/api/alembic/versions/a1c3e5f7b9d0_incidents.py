"""Incidents and danger alerts (spec 7 and 8.3).

incidents            what the agent reported (fixed by a trigger) and how it is
                     being handled (status, who, when: the only columns that
                     change); never deleted
incident_events      every step (reported, photo received, taken, note,
                     resolved, reopened, sent to the legal desk); append-only
incident_photos      photos with a report, kept like EC8A photos (what each
                     was registered with is fixed; never deleted)
escalations.incident_id   a legal-desk case sent from an incident

Deleting an election day (purge_election_day, migration f3b5d7e9a1c4) now
also removes the day's incidents, their events and photos (and their files),
with the three new guards switched off only inside that transaction like the
others. Deleting one election leaves the day's incidents alone (they belong to
the day). The purge functions are replaced (CREATE OR REPLACE keeps their
grants); EXECUTE is granted to ballot_app again where that role exists.

Additive: the code deployed before this never reads these tables.

Revision ID: a1c3e5f7b9d0
Revises: 9a3c5e7f1b2d
Create Date: 2026-12-09 10:00:00
"""

import importlib.util
import re
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f7b9d0"
down_revision: Union[str, Sequence[str], None] = "9a3c5e7f1b2d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INCIDENT_FIXED = (
    "id", "ref_number", "idempotency_key", "request_sha256", "election_day_id", "is_test", "kind", "category",
    "severity", "description", "level", "polling_unit_id", "ward_id", "lga_id", "reported_by_id",
    "assignment_id", "coalition_assignment_id", "on_ended_assignment", "clock_ahead", "client_at",
    "received_at", "latitude", "longitude", "gps_accuracy_m", "distance_m", "photos_expected",
)
PHOTO_FIXED = (
    "id", "client_id", "incident_id", "uploaded_by_id", "storage_key", "sha256", "size_bytes", "content_type",
    "captured_at", "registered_at", "shrunk", "original_size_bytes", "original_sha256", "latitude", "longitude",
    "gps_accuracy_m",
)
NEW_GUARDS = (
    ("incidents", "incidents_fixed"),
    ("incident_events", "incident_events_append_only"),
    ("incident_photos", "incident_photos_fixed"),
)

GUARD_SQL = f"""
CREATE OR REPLACE FUNCTION incidents_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'incidents are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in INCIDENT_FIXED)} THEN
        RAISE EXCEPTION 'what an agent reported is never changed (only how it is handled)';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION incident_events_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'incident history is never edited or deleted';
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION incident_photos_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'incident photos are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in PHOTO_FIXED)} THEN
        RAISE EXCEPTION 'what an incident photo was registered with is never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER incidents_fixed BEFORE UPDATE OR DELETE ON incidents
    FOR EACH ROW EXECUTE FUNCTION incidents_guard();
CREATE TRIGGER incident_events_append_only BEFORE UPDATE OR DELETE ON incident_events
    FOR EACH ROW EXECUTE FUNCTION incident_events_guard();
CREATE TRIGGER incident_photos_fixed BEFORE UPDATE OR DELETE ON incident_photos
    FOR EACH ROW EXECUTE FUNCTION incident_photos_guard();
"""

# The app role gets EXECUTE on the two purge functions (infrastructure/db-roles/01).
# CREATE OR REPLACE keeps grants; granted again anyway, where the role exists.
REGRANT = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ballot_app') THEN
        GRANT EXECUTE ON FUNCTION purge_election(uuid, uuid, text, text, text) TO ballot_app;
        GRANT EXECUTE ON FUNCTION purge_election_day(uuid, uuid, text, text, text) TO ballot_app;
    END IF;
END $$;
"""


def _purge_module():
    """The purge migration's SQL: its function texts are the base for the
    new versions (and are put back on downgrade)."""
    path = Path(__file__).with_name("f3b5d7e9a1c4_election_purge.py")
    spec = importlib.util.spec_from_file_location("_election_purge_f3b5d7e9a1c4", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _function(sql: str, name: str) -> str:
    match = re.search(rf"CREATE OR REPLACE FUNCTION {name}\(.*?\nEND \$\$;\n", sql, re.S)
    if match is None:
        raise RuntimeError(f"function {name} not found in the purge migration")
    return match.group(0)


def _guards_body(guards) -> str:
    return "\n".join(
        f"    IF p_on THEN EXECUTE 'ALTER TABLE {table} ENABLE TRIGGER {trigger}'; "
        f"ELSE EXECUTE 'ALTER TABLE {table} DISABLE TRIGGER {trigger}'; END IF;"
        for table, trigger in guards
    )


def _replace(text: str, anchor: str, new: str) -> str:
    if text.count(anchor) != 1:
        raise RuntimeError(f"anchor not found once: {anchor[:60]}")
    return text.replace(anchor, new)


def _new_purge_sql(module) -> str:
    guards = _function(module.SQL, "_purge_guards").replace("__GUARDS__",
                                                            _guards_body(module.GUARDS + NEW_GUARDS))
    day = _function(module.SQL, "purge_election_day")
    # What the day takes with it: its incidents, their events and photos.
    day = _replace(day, "        'agent_list_uploads', (SELECT count(*) FROM agent_list_uploads WHERE election_day_id = p_day));",
                   "        'agent_list_uploads', (SELECT count(*) FROM agent_list_uploads WHERE election_day_id = p_day),\n"
                   "        'incidents', (SELECT count(*) FROM incidents WHERE election_day_id = p_day),\n"
                   "        'incident_photos', (SELECT count(*) FROM incident_photos ip JOIN incidents i ON i.id = ip.incident_id\n"
                   "                            WHERE i.election_day_id = p_day));")
    day = _replace(day, "    counts := counts || day_counts;\n",
                   "    counts := counts || day_counts;\n"
                   "    keys := keys || (SELECT coalesce(jsonb_agg(ip.storage_key ORDER BY ip.storage_key), '[]'::jsonb)\n"
                   "                     FROM incident_photos ip JOIN incidents i ON i.id = ip.incident_id\n"
                   "                     WHERE i.election_day_id = p_day);\n")
    day = _replace(day, "    DELETE FROM election_days WHERE id = p_day;",
                   "    DELETE FROM jobs WHERE status <> 'running' AND payload->>'incident_photo_id' IN (\n"
                   "        SELECT ip.id::text FROM incident_photos ip JOIN incidents i ON i.id = ip.incident_id\n"
                   "        WHERE i.election_day_id = p_day);\n"
                   "    DELETE FROM incident_photos WHERE incident_id IN (SELECT id FROM incidents WHERE election_day_id = p_day);\n"
                   "    DELETE FROM incident_events WHERE incident_id IN (SELECT id FROM incidents WHERE election_day_id = p_day);\n"
                   "    DELETE FROM incidents WHERE election_day_id = p_day;\n"
                   "    DELETE FROM election_days WHERE id = p_day;")
    return guards + "\n" + day


def _old_purge_sql(module) -> str:
    guards = _function(module.SQL, "_purge_guards").replace("__GUARDS__", _guards_body(module.GUARDS))
    return guards + "\n" + _function(module.SQL, "purge_election_day")


def _uuid(name: str, *, nullable: bool = False, fk: str | None = None) -> sa.Column:
    args = [sa.ForeignKey(fk, ondelete="RESTRICT")] if fk else []
    return sa.Column(name, sa.Uuid(), *args, nullable=nullable)


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()") if now else None,
                     nullable=nullable)


def upgrade() -> None:
    op.execute("CREATE SEQUENCE incident_ref_seq")
    op.create_table(
        "incidents",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("ref_number", sa.Integer(), server_default=sa.text("nextval('incident_ref_seq')"), nullable=False),
        _uuid("idempotency_key"),
        sa.Column("request_sha256", sa.String(length=64), nullable=False),
        _uuid("election_day_id", fk="election_days.id"),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=True),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("level", sa.String(length=15), nullable=False),
        _uuid("polling_unit_id", nullable=True, fk="polling_units.id"),
        _uuid("ward_id", nullable=True, fk="wards.id"),
        _uuid("lga_id", fk="lgas.id"),
        _uuid("reported_by_id", fk="users.id"),
        _uuid("assignment_id", nullable=True),
        _uuid("coalition_assignment_id", nullable=True),
        sa.Column("on_ended_assignment", sa.Boolean(), nullable=False),
        sa.Column("clock_ahead", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _ts("client_at"),
        _ts("received_at", now=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
        sa.Column("distance_m", sa.Float(), nullable=True),
        sa.Column("photos_expected", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="open", nullable=False),
        _uuid("handled_by_id", nullable=True, fk="users.id"),
        _ts("handled_at", nullable=True),
        _ts("resolved_at", nullable=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ref_number", name="uq_incidents_ref_number"),
        sa.UniqueConstraint("idempotency_key", name="uq_incidents_idempotency_key"),
        sa.CheckConstraint("kind IN ('report', 'danger')", name="ck_incidents_kind"),
        sa.CheckConstraint("severity IN ('low', 'serious', 'critical')", name="ck_incidents_severity"),
        sa.CheckConstraint("kind <> 'danger' OR severity = 'critical'", name="ck_incidents_danger_critical"),
        sa.CheckConstraint("(kind = 'report') = (category IS NOT NULL)", name="ck_incidents_category"),
        sa.CheckConstraint("status IN ('open', 'handling', 'resolved')", name="ck_incidents_status"),
        sa.CheckConstraint("status = 'open' OR handled_by_id IS NOT NULL", name="ck_incidents_handler"),
        sa.CheckConstraint("(status = 'resolved') = (resolved_at IS NOT NULL)", name="ck_incidents_resolved_at"),
        sa.CheckConstraint("level IN ('polling_unit', 'ward', 'lga')", name="ck_incidents_level"),
        sa.CheckConstraint("(level = 'polling_unit') = (polling_unit_id IS NOT NULL)", name="ck_incidents_pu"),
        sa.CheckConstraint("level = 'lga' OR ward_id IS NOT NULL", name="ck_incidents_ward"),
        sa.CheckConstraint("(level = 'polling_unit') = (assignment_id IS NOT NULL)", name="ck_incidents_assignment"),
        sa.CheckConstraint("(level = 'polling_unit') <> (coalition_assignment_id IS NOT NULL)",
                           name="ck_incidents_coalition_assignment"),
        sa.CheckConstraint("photos_expected BETWEEN 0 AND 3", name="ck_incidents_photos_expected"),
        sa.CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="ck_incidents_position_pair"),
        sa.CheckConstraint("description IS NULL OR length(description) <= 1000", name="ck_incidents_description"),
    )
    op.execute("ALTER SEQUENCE incident_ref_seq OWNED BY incidents.ref_number")
    op.create_index("ix_incidents_day", "incidents", ["election_day_id", "status", "received_at"])
    op.create_index("ix_incidents_open_danger", "incidents", ["kind", "status"])
    op.create_index("ix_incidents_pu", "incidents", ["polling_unit_id", "election_day_id"])
    op.create_index("ix_incidents_lga", "incidents", ["lga_id", "ward_id"])
    op.create_index("ix_incidents_reported_by", "incidents", ["reported_by_id"])
    op.create_index("ix_incidents_handled_by", "incidents", ["handled_by_id"])

    op.create_table(
        "incident_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        _uuid("incident_id", fk="incidents.id"),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("from_status", sa.String(length=10), nullable=True),
        sa.Column("to_status", sa.String(length=10), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        _uuid("actor_id", fk="users.id"),
        _uuid("escalation_id", nullable=True),
        sa.Column("escalation_ref", sa.String(length=20), nullable=True),
        _ts("created_at", now=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "kind IN ('reported', 'photo_received', 'taken', 'note', 'resolved', 'reopened', 'sent_to_legal')",
            name="ck_incident_events_kind",
        ),
    )
    op.create_index("ix_incident_events_incident", "incident_events", ["incident_id", "created_at"])
    op.create_index("ix_incident_events_actor", "incident_events", ["actor_id"])

    op.create_table(
        "incident_photos",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        _uuid("client_id"),
        _uuid("incident_id", fk="incidents.id"),
        _uuid("uploaded_by_id", fk="users.id"),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("sha256_verified", sa.Boolean(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="awaiting_upload", nullable=False),
        _ts("captured_at"),
        _ts("registered_at", now=True),
        _ts("stored_at", nullable=True),
        sa.Column("shrunk", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("original_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("original_sha256", sa.String(length=64), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", name="uq_incident_photos_client_id"),
        sa.UniqueConstraint("storage_key", name="uq_incident_photos_storage_key"),
        sa.CheckConstraint("size_bytes > 0", name="ck_incident_photos_size_positive"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_incident_photos_sha256_hex"),
        sa.CheckConstraint("(status = 'awaiting_upload') = (stored_at IS NULL)",
                           name="ck_incident_photos_stored_at"),
        sa.CheckConstraint("status IN ('awaiting_upload', 'stored', 'hash_mismatch', 'not_jpeg', 'missing')",
                           name="ck_incident_photos_status"),
        sa.CheckConstraint("shrunk = (original_size_bytes IS NOT NULL) AND shrunk = (original_sha256 IS NOT NULL)",
                           name="ck_incident_photos_shrunk_record"),
        sa.CheckConstraint("original_sha256 IS NULL OR original_sha256 ~ '^[0-9a-f]{64}$'",
                           name="ck_incident_photos_original_sha256_hex"),
    )
    op.create_index("ix_incident_photos_incident", "incident_photos", ["incident_id"])
    op.create_index("ix_incident_photos_uploaded_by", "incident_photos", ["uploaded_by_id"])
    op.create_index("ix_incident_photos_sha256", "incident_photos", ["sha256"])

    op.add_column("escalations", sa.Column("incident_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_escalations_incident", "escalations", "incidents", ["incident_id"], ["id"],
                          ondelete="RESTRICT")
    op.create_index("ix_escalations_incident_id", "escalations", ["incident_id"])

    op.execute(GUARD_SQL)
    op.execute(_new_purge_sql(_purge_module()))
    op.execute("REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC")
    op.execute(REGRANT)


def downgrade() -> None:
    op.execute(_old_purge_sql(_purge_module()))
    op.execute("REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC")
    op.execute(REGRANT)
    op.drop_index("ix_escalations_incident_id", table_name="escalations")
    op.drop_constraint("fk_escalations_incident", "escalations", type_="foreignkey")
    op.drop_column("escalations", "incident_id")
    for table, trigger in NEW_GUARDS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    for fn in ("incident_photos_guard()", "incident_events_guard()", "incidents_guard()"):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    op.drop_table("incident_photos")
    op.drop_table("incident_events")
    op.drop_table("incidents")  # its sequence goes with it (OWNED BY)
