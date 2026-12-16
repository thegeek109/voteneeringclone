"""Wrong-sheet warnings shown on the agent's phone (spec 8.23).

sheet_warnings   one row per warning shown before Send: who, which PU,
                 election and photo, what the sheet looked like (from the
                 server's reading), the message shown, and the outcome
                 (retook / sent anyway / left), set once.

A warning is never deleted and what it was shown with never changes; once an
outcome is recorded it stays (trigger). Deleting an election (purge_election,
migration f3b5d7e9a1c4) removes its warnings with it: the purge's guard list
gains this table's guard, and its row deletion gains one line. Every other
guard and every other line of the purge is unchanged.

Additive only: the code deployed before this keeps working.

Revision ID: c2e4a6b8d0f1
Revises: a8c0e2f4b6d8
Create Date: 2026-12-15 01:00:00
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c2e4a6b8d0f1"
down_revision: Union[str, Sequence[str], None] = "a8c0e2f4b6d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FIXED = ("id", "election_id", "polling_unit_id", "agent_id", "photo_id", "shown_at", "received_at",
         "sent_as", "sheet", "message")
OUTCOME = ("outcome", "outcome_at")

GUARD_SQL = f"""
CREATE OR REPLACE FUNCTION sheet_warnings_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sheet warnings are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FIXED)} THEN
        RAISE EXCEPTION 'what a sheet warning was shown with is never changed';
    END IF;
    IF OLD.outcome IS NOT NULL AND ({" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in OUTCOME)}) THEN
        RAISE EXCEPTION 'a sheet warning outcome is recorded once and never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""

NEW_GUARD = ("sheet_warnings", "sheet_warnings_guard")


def _module(filename: str, name: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _purge():
    return _module("f3b5d7e9a1c4_election_purge.py", "_election_purge_f3b5d7e9a1c4")


def _incidents():
    return _module("a1c3e5f7b9d0_incidents.py", "_incidents_a1c3e5f7b9d0")


def _guards_sql(purge, incidents, extra) -> str:
    """_purge_guards as the incidents migration left it, plus `extra`."""
    return _function_of(incidents, purge.SQL, "_purge_guards").replace(
        "__GUARDS__", incidents._guards_body(purge.GUARDS + incidents.NEW_GUARDS + extra))


def _function_of(incidents, sql: str, name: str) -> str:
    return incidents._function(sql, name)


def _rows_sql(purge, incidents, *, with_warnings: bool) -> str:
    rows = _function_of(incidents, purge.SQL, "_purge_election_rows")
    if with_warnings:
        rows = incidents._replace(rows, "    DELETE FROM evidence_photos WHERE election_id = p_election;",
                                  "    DELETE FROM sheet_warnings WHERE election_id = p_election;\n"
                                  "    DELETE FROM evidence_photos WHERE election_id = p_election;")
    return rows


def _counts_sql(purge, incidents, *, with_warnings: bool) -> str:
    counts = _function_of(incidents, purge.SQL, "election_purge_counts")
    if with_warnings:
        counts = incidents._replace(
            counts, "        'calls', (SELECT count(*) FROM agent_calls WHERE election_id = p_election),",
            "        'calls', (SELECT count(*) FROM agent_calls WHERE election_id = p_election),\n"
            "        'sheet_warnings', (SELECT count(*) FROM sheet_warnings WHERE election_id = p_election),")
    return counts


def upgrade() -> None:
    op.create_table(
        "sheet_warnings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("shown_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_as", sa.String(30), nullable=True),
        sa.Column("sheet", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"),
                  nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('retook', 'sent_anyway', 'left')",
                           name="ck_sheet_warnings_outcome"),
        sa.CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_sheet_warnings_outcome_at"),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["photo_id"], ["evidence_photos.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sheet_warnings_election_shown", "sheet_warnings", ["election_id", sa.text("received_at DESC")])
    op.create_index("ix_sheet_warnings_pu", "sheet_warnings", ["polling_unit_id"])
    op.create_index("ix_sheet_warnings_agent", "sheet_warnings", ["agent_id"])
    op.execute(GUARD_SQL)
    op.execute("CREATE TRIGGER sheet_warnings_guard BEFORE UPDATE OR DELETE ON sheet_warnings "
               "FOR EACH ROW EXECUTE FUNCTION sheet_warnings_guard()")

    purge, incidents = _purge(), _incidents()
    op.execute(_guards_sql(purge, incidents, (NEW_GUARD,)))
    op.execute(_rows_sql(purge, incidents, with_warnings=True))
    op.execute(_counts_sql(purge, incidents, with_warnings=True))
    op.execute("REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC")
    op.execute(incidents.REGRANT)


def downgrade() -> None:
    purge, incidents = _purge(), _incidents()
    op.execute(_guards_sql(purge, incidents, ()))
    op.execute(_rows_sql(purge, incidents, with_warnings=False))
    op.execute(_counts_sql(purge, incidents, with_warnings=False))
    op.execute("REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC")
    op.execute(incidents.REGRANT)
    op.execute("DROP TRIGGER IF EXISTS sheet_warnings_guard ON sheet_warnings")
    op.execute("DROP FUNCTION IF EXISTS sheet_warnings_guard()")
    op.drop_table("sheet_warnings")
