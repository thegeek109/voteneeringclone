"""agent check-ins and status updates (append-only)

Revision ID: f6b8d0a2c4e5
Revises: e5a7c9e1f3b4
Create Date: 2026-11-14 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6b8d0a2c4e5"
down_revision: Union[str, Sequence[str], None] = "e5a7c9e1f3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GUARD = """
CREATE OR REPLACE FUNCTION agent_check_ins_guard() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'check-ins and status updates are never edited or deleted';
END
$$ LANGUAGE plpgsql;
"""
TABLES = ("agent_check_ins", "agent_status_updates")


def upgrade() -> None:
    op.create_table(
        "agent_check_ins",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("on_ended_assignment", sa.Boolean(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("client_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
        sa.Column("distance_m", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL)", name="ck_agent_check_ins_position_pair"
        ),
        sa.CheckConstraint(
            "latitude IS NOT NULL OR (gps_accuracy_m IS NULL AND distance_m IS NULL)",
            name="ck_agent_check_ins_no_position",
        ),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assignment_id"], ["agent_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("election_id", "assignment_id", name="uq_agent_check_ins_assignment"),
    )
    op.create_index("ix_agent_check_ins_pu", "agent_check_ins", ["election_id", "polling_unit_id"])
    op.create_index("ix_agent_check_ins_agent", "agent_check_ins", ["agent_id"])

    op.create_table(
        "agent_status_updates",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("check_in_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "accreditation_started", "voting_started",
                name="agent_status_kind_enum", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("on_ended_assignment", sa.Boolean(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("client_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["check_in_id"], ["agent_check_ins.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("check_in_id", "kind", name="uq_agent_status_updates_kind"),
    )

    op.execute(GUARD)
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION agent_check_ins_guard()"
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
    op.execute("DROP FUNCTION IF EXISTS agent_check_ins_guard()")
    op.drop_table("agent_status_updates")
    op.drop_index("ix_agent_check_ins_agent", table_name="agent_check_ins")
    op.drop_index("ix_agent_check_ins_pu", table_name="agent_check_ins")
    op.drop_table("agent_check_ins")
