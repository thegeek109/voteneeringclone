"""Agent lists by election.

agent_assignments.election_id     the election the agent covers at the PU
                                  (NULL: an older row; see below)
agent_list_uploads.election_ids   the elections ticked for an upload
agent_list_uploads.area_level/_id its area: a state, senatorial district,
                                  federal constituency or state constituency

Rules (per-election rows only):
- one active agent per polling unit per election (unique index);
- an agent holds one polling unit per day, for any number of that day's
  elections there, never two polling units (trigger, serialised per agent by a
  lock on their users row; not an exclusion constraint, whose GiST index made
  the planner look agents up through its third column, minutes per screen;
  not advisory locks, which a bulk insert holds until commit, one per row,
  until Postgres runs out of shared lock memory).
A check-in is one per agent per date, covering every election they hold that
day (unique index on agent_check_ins).

Every active per-day row (migration 5b8d0f2a4c6e) becomes one row per
election of its day that is not archived and covers the polling unit (a
Plateau polling unit: Presidential, Senate and House of Representatives on
16 Jan; Governorship and State House of Assembly on 6 Feb). The per-day rows
stay as they are, as history; nothing reads them any more. Run again, it
copies nothing twice (copied_from_id + election_id), and it never takes a
polling unit's election that already has an agent, nor gives an agent a
second polling unit on a day. It prints what it did and records it in the
audit log. The day-less rows (the earlier rehearsals) are not touched.

Revision ID: 7c4e9a1d3b5f
Revises: 5b8d0f2a4c6e
Create Date: 2026-11-29 12:00:00
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7c4e9a1d3b5f"
down_revision: Union[str, Sequence[str], None] = "5b8d0f2a4c6e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# The polling unit (pu, w, l) votes in election e: its area is in the election,
# not left out, with an election on this day (as election_areas.covered_clause).
_COVERS = """
    EXISTS (SELECT 1 FROM election_constituencies ec
            WHERE ec.election_id = e.id AND ec.left_out_at IS NULL AND ec.not_contested_reason IS NULL
              AND ((e.election_type = 'PRESIDENTIAL' AND ec.constituency_type = 'PRESIDENTIAL')
                OR (e.election_type = 'SENATORIAL' AND ec.senatorial_district_id = l.senatorial_district_id)
                OR (e.election_type = 'HOUSE_OF_REPRESENTATIVES'
                    AND ec.federal_constituency_id = w.federal_constituency_id)
                OR (e.election_type = 'GUBERNATORIAL' AND ec.state_id = l.state_id)
                OR (e.election_type = 'STATE_ASSEMBLY' AND ec.state_constituency_id = w.state_constituency_id)))
"""

# One polling unit per agent per day (per-election rows). Locking the agent's
# users row makes two saves for the same agent wait for each other, so both
# cannot pass; a row lock lives on the row, so a bulk insert of any size never
# fills the shared lock table (advisory locks did, at 225,000 rows). FOR NO
# KEY UPDATE does not block the foreign-key checks (KEY SHARE) or reads.
_ONE_PU_A_DAY = """
CREATE OR REPLACE FUNCTION agent_assignments_one_pu_a_day() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.election_id IS NULL OR NEW.ended_at IS NOT NULL THEN
        RETURN NEW;
    END IF;
    PERFORM 1 FROM users WHERE id = NEW.agent_id FOR NO KEY UPDATE;
    IF EXISTS (SELECT 1 FROM agent_assignments a
               WHERE a.agent_id = NEW.agent_id AND a.election_day_id = NEW.election_day_id
                 AND a.election_id IS NOT NULL AND a.ended_at IS NULL
                 AND a.polling_unit_id <> NEW.polling_unit_id AND a.id <> NEW.id) THEN
        RAISE EXCEPTION 'An agent holds one polling unit a day (agent %, day %).', NEW.agent_id, NEW.election_day_id
            USING ERRCODE = 'unique_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS agent_assignments_one_pu_a_day ON agent_assignments;
CREATE TRIGGER agent_assignments_one_pu_a_day
    BEFORE INSERT OR UPDATE OF agent_id, polling_unit_id, election_day_id, election_id, ended_at
    ON agent_assignments FOR EACH ROW EXECUTE FUNCTION agent_assignments_one_pu_a_day();
"""

_DAY_ROWS = """
    FROM agent_assignments a
    JOIN users u ON u.id = a.agent_id AND u.is_active
    JOIN polling_units pu ON pu.id = a.polling_unit_id
    JOIN wards w ON w.id = pu.ward_id
    JOIN lgas l ON l.id = w.lga_id
    WHERE a.election_id IS NULL AND a.election_day_id = :day AND a.ended_at IS NULL
"""

_COPY = sa.text(f"""
    INSERT INTO agent_assignments (id, agent_id, polling_unit_id, election_day_id, election_id, copied_from_id,
                                   notes, assigned_by_id, assigned_at)
    SELECT gen_random_uuid(), a.agent_id, a.polling_unit_id, a.election_day_id, e.id, a.id,
           a.notes, a.assigned_by_id, a.assigned_at
    {_DAY_ROWS}
      AND e.id = :election
      AND {_COVERS}
      AND NOT EXISTS (SELECT 1 FROM agent_assignments c WHERE c.copied_from_id = a.id AND c.election_id = e.id)
      AND NOT EXISTS (SELECT 1 FROM agent_assignments x
                      WHERE x.election_id = e.id AND x.ended_at IS NULL AND x.polling_unit_id = a.polling_unit_id)
      AND NOT EXISTS (SELECT 1 FROM agent_assignments y
                      WHERE y.election_day_id = a.election_day_id AND y.election_id IS NOT NULL
                        AND y.ended_at IS NULL AND y.agent_id = a.agent_id AND y.polling_unit_id <> a.polling_unit_id)
""".replace("FROM agent_assignments a\n", "FROM agent_assignments a CROSS JOIN elections e\n", 1))

_COUNTS = sa.text(f"""
    SELECT count(*) FILTER (WHERE {_COVERS}),
           count(*) FILTER (WHERE {_COVERS} AND EXISTS (
               SELECT 1 FROM agent_assignments c WHERE c.copied_from_id = a.id AND c.election_id = e.id))
    {_DAY_ROWS}
      AND e.id = :election
""".replace("FROM agent_assignments a\n", "FROM agent_assignments a CROSS JOIN elections e\n", 1))


def copy_to_elections(bind) -> list[dict]:
    """Copy every active per-day row to each covering election of its day that
    is not archived. One report per election: the day's active rows, how many
    vote in it, copied now, copied before, not copied (the polling unit's
    election already has another agent, or the agent is at another polling
    unit that day). Safe to run again."""
    elections = bind.execute(sa.text("""
        SELECT e.id, e.name, d.id, d.name, d.day_date FROM elections e
        JOIN election_days d ON d.id = e.election_day_id
        WHERE e.archived_at IS NULL
        ORDER BY d.starts_at, CASE e.election_type WHEN 'PRESIDENTIAL' THEN 0 WHEN 'SENATORIAL' THEN 1
                 WHEN 'HOUSE_OF_REPRESENTATIVES' THEN 2 WHEN 'GUBERNATORIAL' THEN 3 WHEN 'STATE_ASSEMBLY' THEN 4
                 ELSE 5 END, e.name""")).all()
    reports = []
    for election_id, name, day_id, day_name, day_date in elections:
        day_rows = bind.execute(sa.text(f"SELECT count(*) {_DAY_ROWS}"), {"day": day_id}).scalar_one()
        votes, already = bind.execute(_COUNTS, {"day": day_id, "election": election_id}).one()
        copied = bind.execute(_COPY, {"day": day_id, "election": election_id}).rowcount
        report = {"day": f"{day_name} · {day_date.isoformat()}", "election": name, "election_id": str(election_id),
                  "day_rows": day_rows, "vote_in_election": votes, "copied": copied, "already_copied": already,
                  "not_copied": votes - copied - already}
        reports.append(report)
        if copied:
            bind.execute(sa.text(
                "INSERT INTO audit_log (id, action, entity_type, entity_id, details) "
                "VALUES (gen_random_uuid(), 'assignment.copied_to_election', 'election', :id, CAST(:d AS jsonb))"),
                {"id": str(election_id), "d": json.dumps(report)})
    return reports


def upgrade() -> None:
    op.add_column("agent_assignments", sa.Column("election_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_agent_assignments_election_id_elections", "agent_assignments", "elections",
                          ["election_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_agent_assignments_election_has_day", "agent_assignments",
                               "election_id IS NULL OR election_day_id IS NOT NULL")
    # The older rows keep their rules; the per-election rows get their own.
    op.drop_index("ix_agent_assignments_day_active", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_agent_day", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_pu_day", table_name="agent_assignments")
    op.create_index("uq_agent_assignments_active_pu_day", "agent_assignments",
                    ["polling_unit_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL AND election_id IS NULL"))
    op.create_index("uq_agent_assignments_active_agent_day", "agent_assignments",
                    ["agent_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL AND election_id IS NULL"))
    op.create_index("uq_agent_assignments_active_pu_election", "agent_assignments",
                    ["polling_unit_id", "election_id"], unique=True,
                    postgresql_where=sa.text("ended_at IS NULL AND election_id IS NOT NULL"))
    # "Copied before?" looks rows up by copied_from_id: without this index the
    # copy is quadratic (a national list took over 10 minutes).
    op.create_index("ix_agent_assignments_copied_from", "agent_assignments", ["copied_from_id"],
                    postgresql_where=sa.text("copied_from_id IS NOT NULL"))
    op.create_index("ix_agent_assignments_agent_day_active", "agent_assignments",
                    ["agent_id", "election_day_id"],
                    postgresql_where=sa.text("ended_at IS NULL AND election_id IS NOT NULL"))
    op.execute(_ONE_PU_A_DAY)

    op.create_unique_constraint("uq_agent_check_ins_agent_date", "agent_check_ins", ["election_date", "agent_id"])

    op.add_column("agent_list_uploads", sa.Column("election_ids", postgresql.JSONB(), nullable=True))
    op.add_column("agent_list_uploads", sa.Column("area_level", sa.String(32), nullable=True))
    op.add_column("agent_list_uploads", sa.Column("area_id", sa.Uuid(), nullable=True))

    for r in copy_to_elections(op.get_bind()):
        print(f"agent assignments -> {r['day']} · {r['election']}: {r['copied']} copied, "
              f"{r['already_copied']} already copied, {r['not_copied']} not copied "
              f"(of {r['vote_in_election']} that vote in it; {r['day_rows']} active on the day's list)")
    # Fresh statistics for the screens' queries after the copy.
    op.execute("ANALYZE agent_assignments")


def downgrade() -> None:
    # Per-election rows cannot go back to "one per PU per day": they are
    # ended, not deleted. The per-day rows were never touched.
    op.execute("UPDATE agent_assignments SET ended_at = now() WHERE election_id IS NOT NULL AND ended_at IS NULL")
    op.drop_column("agent_list_uploads", "area_id")
    op.drop_column("agent_list_uploads", "area_level")
    op.drop_column("agent_list_uploads", "election_ids")
    op.drop_constraint("uq_agent_check_ins_agent_date", "agent_check_ins", type_="unique")
    op.execute("DROP TRIGGER agent_assignments_one_pu_a_day ON agent_assignments")
    op.execute("DROP FUNCTION agent_assignments_one_pu_a_day()")
    op.drop_index("ix_agent_assignments_agent_day_active", table_name="agent_assignments")
    op.drop_index("ix_agent_assignments_copied_from", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_pu_election", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_agent_day", table_name="agent_assignments")
    op.drop_index("uq_agent_assignments_active_pu_day", table_name="agent_assignments")
    op.drop_constraint("ck_agent_assignments_election_has_day", "agent_assignments", type_="check")
    op.drop_constraint("fk_agent_assignments_election_id_elections", "agent_assignments", type_="foreignkey")
    op.drop_column("agent_assignments", "election_id")
    op.create_index("uq_agent_assignments_active_pu_day", "agent_assignments",
                    ["polling_unit_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("uq_agent_assignments_active_agent_day", "agent_assignments",
                    ["agent_id", "election_day_id"], unique=True, postgresql_nulls_not_distinct=True,
                    postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("ix_agent_assignments_day_active", "agent_assignments",
                    ["election_day_id", "polling_unit_id"], postgresql_where=sa.text("ended_at IS NULL"))
