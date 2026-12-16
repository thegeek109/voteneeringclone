"""Agent lists by election day.

agent_assignments.election_day_id   the day the assignment is for (NULL: from
                                    before election days; the elections with
                                    no day use it, and it stays as history)
agent_assignments.copied_from_id    the day-less row it was copied from
agent_assignments.notes             the agent list's notes column
agent_list_uploads                  uploaded agent lists, read and reviewed in
                                    a job, written only on Confirm

One active agent per polling unit per day and one active polling unit per
agent per day (unique, NULLS NOT DISTINCT: the day-less rows count as one
more day).

Every active day-less assignment is copied to every election day that has
not ended yet (on staging: the two 2027 days), keeping the original row. Run
again, it copies nothing twice (copied_from_id), and it never takes a
polling unit or an agent that already has someone on that day. It prints
what it did and records it in the audit log.

Revision ID: 5b8d0f2a4c6e
Revises: 4a7c9e1b3d5f
Create Date: 2026-11-28 12:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5b8d0f2a4c6e"
down_revision: Union[str, Sequence[str], None] = "4a7c9e1b3d5f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_COPY = sa.text("""
    INSERT INTO agent_assignments
        (id, agent_id, polling_unit_id, election_day_id, copied_from_id, assigned_by_id, assigned_at)
    SELECT gen_random_uuid(), a.agent_id, a.polling_unit_id, :day, a.id, a.assigned_by_id, a.assigned_at
    FROM agent_assignments a
    JOIN users u ON u.id = a.agent_id
    WHERE a.election_day_id IS NULL AND a.ended_at IS NULL AND u.is_active
      AND NOT EXISTS (SELECT 1 FROM agent_assignments c
                      WHERE c.copied_from_id = a.id AND c.election_day_id = :day)
      AND NOT EXISTS (SELECT 1 FROM agent_assignments x
                      WHERE x.election_day_id = :day AND x.ended_at IS NULL
                        AND (x.polling_unit_id = a.polling_unit_id OR x.agent_id = a.agent_id))
""")

_ALREADY = sa.text("""
    SELECT count(*) FROM agent_assignments a
    WHERE a.election_day_id IS NULL AND a.ended_at IS NULL
      AND EXISTS (SELECT 1 FROM agent_assignments c WHERE c.copied_from_id = a.id AND c.election_day_id = :day)
""")


def copy_assignments(bind) -> list[dict]:
    """Copy the active day-less assignments to every day that has not ended.
    Returns one report per day: copied, already copied, not copied (the PU or
    the agent already has someone on that day). Safe to run again."""
    active = bind.execute(sa.text(
        "SELECT count(*) FROM agent_assignments a JOIN users u ON u.id = a.agent_id "
        "WHERE a.election_day_id IS NULL AND a.ended_at IS NULL AND u.is_active")).scalar_one()
    days = bind.execute(sa.text(
        "SELECT id, name, day_date FROM election_days WHERE ends_at > now() ORDER BY starts_at")).all()
    reports = []
    for day_id, name, day_date in days:
        already = bind.execute(_ALREADY, {"day": day_id}).scalar_one()
        copied = bind.execute(_COPY, {"day": day_id}).rowcount
        report = {"day": f"{name} · {day_date.isoformat()}", "day_id": str(day_id), "active_dayless": active,
                  "copied": copied, "already_copied": already, "not_copied": active - copied - already}
        reports.append(report)
        if copied:
            bind.execute(sa.text(
                "INSERT INTO audit_log (id, action, entity_type, entity_id, details) "
                "VALUES (gen_random_uuid(), 'assignment.copied_to_day', 'election_day', :id, CAST(:d AS jsonb))"),
                {"id": str(day_id), "d": __import__("json").dumps(report)})
    return reports


def upgrade() -> None:
    op.add_column("agent_assignments", sa.Column("election_day_id", sa.Uuid(), nullable=True))
    op.add_column("agent_assignments", sa.Column("copied_from_id", sa.Uuid(), nullable=True))
    op.add_column("agent_assignments", sa.Column("notes", sa.String(500), nullable=True))
    op.create_foreign_key("fk_agent_assignments_election_day_id_election_days", "agent_assignments",
                          "election_days", ["election_day_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_agent_assignments_copied_from_id_agent_assignments", "agent_assignments",
                          "agent_assignments", ["copied_from_id"], ["id"], ondelete="RESTRICT")
    op.drop_index("uq_agent_assignments_active_pu", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_agent", table_name="agent_assignments")
    op.create_index("uq_agent_assignments_active_pu_day", "agent_assignments",
                    ["polling_unit_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("uq_agent_assignments_active_agent_day", "agent_assignments",
                    ["agent_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("ix_agent_assignments_day_active", "agent_assignments",
                    ["election_day_id", "polling_unit_id"], postgresql_where=sa.text("ended_at IS NULL"))

    op.create_table(
        "agent_list_uploads",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("election_day_id", sa.Uuid(), nullable=False),
        sa.Column("state_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("phase", sa.String(80), nullable=True),
        sa.Column("progress_done", sa.Integer(), server_default="0", nullable=False),
        sa.Column("progress_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("review", postgresql.JSONB(), nullable=True),
        sa.Column("decisions", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("outcome", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by_id", sa.Uuid(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'reading', 'ready', 'confirming', 'confirmed', 'failed', 'abandoned')",
            name="ck_agent_list_uploads_status"),
        sa.ForeignKeyConstraint(["election_day_id"], ["election_days.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["state_id"], ["states.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["confirmed_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_list_uploads_day_state", "agent_list_uploads",
                    ["election_day_id", "state_id", "created_at"])

    for report in copy_assignments(op.get_bind()):
        print(f"agent assignments -> {report['day']}: {report['copied']} copied, "
              f"{report['already_copied']} already copied, {report['not_copied']} not copied "
              f"(of {report['active_dayless']} active day-less)")


def downgrade() -> None:
    op.drop_index("ix_agent_list_uploads_day_state", table_name="agent_list_uploads")
    op.drop_table("agent_list_uploads")
    # Day assignments cannot go back to "one per PU": they are ended, not deleted.
    op.execute("UPDATE agent_assignments SET ended_at = now() "
               "WHERE election_day_id IS NOT NULL AND ended_at IS NULL")
    op.drop_index("ix_agent_assignments_day_active", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_agent_day", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_pu_day", table_name="agent_assignments")
    op.create_index("uq_agent_assignments_active_pu", "agent_assignments", ["polling_unit_id"], unique=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("uq_agent_assignments_active_agent", "agent_assignments", ["agent_id"], unique=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.drop_constraint("fk_agent_assignments_copied_from_id_agent_assignments", "agent_assignments",
                       type_="foreignkey")
    op.drop_constraint("fk_agent_assignments_election_day_id_election_days", "agent_assignments",
                       type_="foreignkey")
    op.drop_column("agent_assignments", "notes")
    op.drop_column("agent_assignments", "copied_from_id")
    op.drop_column("agent_assignments", "election_day_id")
