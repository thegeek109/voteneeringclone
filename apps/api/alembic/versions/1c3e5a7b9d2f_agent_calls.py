"""Calls from the situation room to agents.

agent_calls                 one row per call: who called which agent, the PU and
                            election at the time, and the outcome (set once)
users.phone_suspect_since   an agent whose number a caller marked wrong

A call is never deleted; what it was started with never changes, and once an
outcome is recorded it stays (trigger). Provider fields stay editable for a
calling provider later.

Revision ID: 1c3e5a7b9d2f
Revises: 0b2d4f6a8c1e
Create Date: 2026-11-22 01:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1c3e5a7b9d2f"
down_revision: Union[str, Sequence[str], None] = "0b2d4f6a8c1e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FIXED = ("agent_id", "caller_id", "polling_unit_id", "election_id", "phone", "channel", "started_at")
OUTCOME = ("outcome", "note", "outcome_at")

GUARD = f"""
CREATE OR REPLACE FUNCTION agent_calls_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'agent calls are never deleted';
    END IF;
    IF {" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FIXED)} THEN
        RAISE EXCEPTION 'what a call was started with is never changed';
    END IF;
    IF OLD.outcome IS NOT NULL AND ({" OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in OUTCOME)}) THEN
        RAISE EXCEPTION 'a call outcome is recorded once and never changed';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column("users", sa.Column("phone_suspect_since", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "agent_calls",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("caller_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=True),
        sa.Column("election_id", sa.Uuid(), nullable=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("channel", sa.String(20), server_default="phone_link", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=True),
        sa.Column("note", sa.String(280), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_ref", sa.String(100), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('reached', 'no_answer', 'switched_off', 'busy', 'wrong_number')",
            name="ck_agent_calls_outcome",
        ),
        sa.CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_agent_calls_outcome_at"),
        sa.CheckConstraint("note IS NULL OR outcome IS NOT NULL", name="ck_agent_calls_note_with_outcome"),
        sa.CheckConstraint("channel IN ('phone_link', 'provider')", name="ck_agent_calls_channel"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["caller_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_calls_caller_id", "agent_calls", ["caller_id"])
    op.create_index("ix_agent_calls_agent_started", "agent_calls", ["agent_id", sa.text("started_at DESC")])
    op.create_index("ix_agent_calls_pu_started", "agent_calls", ["polling_unit_id", sa.text("started_at DESC")])
    op.create_index(
        "ix_agent_calls_reached", "agent_calls", ["agent_id", "started_at"],
        postgresql_where=sa.text("outcome = 'reached'"),
    )
    op.execute(GUARD)
    op.execute(
        "CREATE TRIGGER agent_calls_guard BEFORE UPDATE OR DELETE ON agent_calls "
        "FOR EACH ROW EXECUTE FUNCTION agent_calls_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS agent_calls_guard ON agent_calls")
    op.execute("DROP FUNCTION IF EXISTS agent_calls_guard()")
    op.drop_table("agent_calls")
    op.drop_column("users", "phone_suspect_since")
