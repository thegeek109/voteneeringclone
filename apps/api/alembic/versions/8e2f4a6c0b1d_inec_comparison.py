"""INEC comparison, escalations and the legal role.

irev_documents      INEC's EC8A image per polling unit and our stored copy
irev_readings       figures read from an IReV image (OCR or typed by staff)
inec_comparisons    the system's comparison with the agent's result (computed)
inec_explanations   a reviewer's explanation of a difference
escalations         a polling unit sent to the legal team (ESC-0001...)
escalation_events   every status change of an escalation

Documents (what we stored), readings, explanations and escalation events
are append-only (trigger). Agent figures are not touched.

Revision ID: 8e2f4a6c0b1d
Revises: 7d1e3f5a6b8c
Create Date: 2026-11-20 16:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8e2f4a6c0b1d"
down_revision: Union[str, Sequence[str], None] = "7d1e3f5a6b8c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLES_BEFORE = ("agent", "coordinator", "admin", "super_admin")
ROLES_AFTER = (*ROLES_BEFORE, "legal")

# What an IReV document was stored with. Only its status changes (a newer
# image for the same unit supersedes it).
DOCUMENT_FIXED_COLUMNS = (
    "election_id", "polling_unit_id", "source_url", "inec_uploaded_at", "found_at",
    "storage_key", "sha256", "size_bytes", "content_type", "is_test_data", "created_at",
)

GUARDS = f"""
CREATE OR REPLACE FUNCTION irev_documents_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'IReV documents are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in DOCUMENT_FIXED_COLUMNS)} THEN
        RAISE EXCEPTION 'what an IReV document was stored with is never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION inec_append_only_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are never edited or deleted', TG_TABLE_NAME;
END
$$ LANGUAGE plpgsql;
"""

APPEND_ONLY = ("irev_readings", "inec_explanations", "escalation_events")


def _role_check(roles) -> str:
    return "role IN (" + ", ".join(f"'{r}'" for r in roles) + ")"


def _uuid_pk() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _fk(column: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(column, sa.Uuid(), sa.ForeignKey(target, ondelete="RESTRICT"), nullable=nullable)


def _now(name: str = "created_at") -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    # --- The legal role -----------------------------------------------------
    op.drop_constraint("user_role_enum", "users", type_="check")
    op.create_check_constraint("user_role_enum", "users", _role_check(ROLES_AFTER))

    # --- IReV documents -----------------------------------------------------
    op.create_table(
        "irev_documents",
        _uuid_pk(),
        _fk("election_id", "elections.id"),
        _fk("polling_unit_id", "polling_units.id"),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("inec_uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("found_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False, unique=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("status", _enum("irev_document_status_enum", "stored", "superseded"),
                  nullable=False, server_default="stored"),
        sa.Column("is_test_data", sa.Boolean(), nullable=False),
        _now(),
        sa.UniqueConstraint("election_id", "polling_unit_id", "sha256", name="uq_irev_documents_image"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_irev_documents_sha256_hex"),
        sa.CheckConstraint("size_bytes > 0", name="ck_irev_documents_size_positive"),
    )
    op.create_index("ix_irev_documents_pu", "irev_documents",
                    ["election_id", "polling_unit_id", "found_at"])

    # --- Readings -----------------------------------------------------------
    op.create_table(
        "irev_readings",
        _uuid_pk(),
        _fk("document_id", "irev_documents.id"),
        _fk("election_id", "elections.id"),
        _fk("polling_unit_id", "polling_units.id"),
        sa.Column("reading_number", sa.Integer(), nullable=False),
        sa.Column("source", _enum("irev_reading_source_enum", "ocr", "typed"), nullable=False),
        sa.Column("model", sa.String(100), nullable=True),
        _fk("typed_by_id", "users.id", nullable=True),
        sa.Column("figures", postgresql.JSONB(), nullable=False),
        sa.Column("table_total", sa.Integer(), nullable=True),
        sa.Column("sn", sa.String(30), nullable=True),
        sa.Column("unsure", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("raw", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("is_test_data", sa.Boolean(), nullable=False),
        _now(),
        sa.UniqueConstraint("document_id", "reading_number", name="uq_irev_readings_number"),
        sa.CheckConstraint("reading_number >= 1", name="ck_irev_readings_number_positive"),
        sa.CheckConstraint(
            "(source = 'ocr') = (model IS NOT NULL) AND (source = 'typed') = (typed_by_id IS NOT NULL)",
            name="ck_irev_readings_source",
        ),
    )
    op.create_index("ix_irev_readings_pu", "irev_readings", ["election_id", "polling_unit_id"])

    # --- Explanations -------------------------------------------------------
    op.create_table(
        "inec_explanations",
        _uuid_pk(),
        _fk("election_id", "elections.id"),
        _fk("polling_unit_id", "polling_units.id"),
        _fk("result_version_id", "result_versions.id", nullable=True),
        _fk("irev_reading_id", "irev_readings.id", nullable=True),
        _fk("irev_document_id", "irev_documents.id", nullable=True),
        sa.Column("status_at_time", sa.String(30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _fk("actor_id", "users.id"),
        _now(),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_inec_explanations_reason"),
    )
    op.create_index("ix_inec_explanations_pu", "inec_explanations",
                    ["election_id", "polling_unit_id", "created_at"])

    # --- Comparisons (computed) ---------------------------------------------
    op.create_table(
        "inec_comparisons",
        _uuid_pk(),
        _fk("election_id", "elections.id"),
        _fk("polling_unit_id", "polling_units.id"),
        sa.Column("status", _enum("inec_comparison_status_enum", "not_on_irev", "no_agent_result",
                                  "reading_irev", "irev_unclear", "leader_changes", "differs",
                                  "match"),
                  nullable=False),
        _fk("result_version_id", "result_versions.id", nullable=True),
        _fk("irev_document_id", "irev_documents.id", nullable=True),
        _fk("irev_reading_id", "irev_readings.id", nullable=True),
        sa.Column("lines", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("differing_lines", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_difference", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("leader_agent", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("leader_irev", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        _fk("explanation_id", "inec_explanations.id", nullable=True),
        sa.Column("is_test_data", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("election_id", "polling_unit_id", name="uq_inec_comparisons_pu"),
    )
    op.create_index("ix_inec_comparisons_list", "inec_comparisons",
                    ["election_id", "status", "max_difference"])

    # --- Escalations --------------------------------------------------------
    op.execute("CREATE SEQUENCE escalation_case_seq")
    op.create_table(
        "escalations",
        _uuid_pk(),
        sa.Column("case_number", sa.Integer(), nullable=False, unique=True,
                  server_default=sa.text("nextval('escalation_case_seq')")),
        _fk("election_id", "elections.id"),
        _fk("polling_unit_id", "polling_units.id"),
        sa.Column("urgency", _enum("escalation_urgency_enum", "act_now", "for_record"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("comparison_status", sa.String(30), nullable=True),
        sa.Column("comparison_summary", sa.Text(), nullable=True),
        _fk("created_by_id", "users.id"),
        _now(),
        sa.Column("status", _enum("escalation_status_enum", "new", "seen", "handling", "closed"),
                  nullable=False, server_default="new"),
        _fk("handled_by_id", "users.id", nullable=True),
        sa.Column("closing_note", sa.Text(), nullable=True),
        _now("updated_at"),
        sa.CheckConstraint("length(trim(reason)) > 0", name="ck_escalations_reason"),
        sa.CheckConstraint(
            "status <> 'closed' OR (closing_note IS NOT NULL AND length(trim(closing_note)) > 0)",
            name="ck_escalations_closing_note",
        ),
        sa.CheckConstraint("status <> 'handling' OR handled_by_id IS NOT NULL",
                           name="ck_escalations_handler"),
    )
    op.execute("ALTER SEQUENCE escalation_case_seq OWNED BY escalations.case_number")
    op.create_index("ix_escalations_list", "escalations", ["election_id", "status", "urgency"])
    op.create_index("ix_escalations_pu", "escalations", ["election_id", "polling_unit_id"])

    op.create_table(
        "escalation_events",
        _uuid_pk(),
        _fk("escalation_id", "escalations.id"),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=False),
        _fk("handled_by_id", "users.id", nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        _fk("actor_id", "users.id"),
        _now(),
    )
    op.create_index("ix_escalation_events_case", "escalation_events", ["escalation_id", "created_at"])

    # --- Guards -------------------------------------------------------------
    op.execute(GUARDS)
    op.execute("CREATE TRIGGER irev_documents_fixed BEFORE UPDATE OR DELETE ON irev_documents "
               "FOR EACH ROW EXECUTE FUNCTION irev_documents_guard()")
    for table in APPEND_ONLY:
        op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION inec_append_only_guard()")


def downgrade() -> None:
    for table in APPEND_ONLY:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
    op.execute("DROP TRIGGER IF EXISTS irev_documents_fixed ON irev_documents")
    op.execute("DROP FUNCTION IF EXISTS inec_append_only_guard()")
    op.execute("DROP FUNCTION IF EXISTS irev_documents_guard()")
    op.drop_table("escalation_events")
    op.drop_table("escalations")
    op.drop_table("inec_comparisons")
    op.drop_table("inec_explanations")
    op.drop_table("irev_readings")
    op.drop_table("irev_documents")
    op.drop_constraint("user_role_enum", "users", type_="check")
    op.create_check_constraint("user_role_enum", "users", _role_check(ROLES_BEFORE))
