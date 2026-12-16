"""Election days and election areas.

election_days           a day with several elections: name, date, check-in
                        start, late time, results close, current flag
election_day_parties    the day's parties in ballot order
elections.election_day_id
                        the day an election is held on (None: an older
                        election that follows its date, as before)
election_constituencies.{state,senatorial_district,federal_constituency,
                        state_constituency}_id
                        the national area each contest is for
election_constituencies.left_out_{at,reason,by_id}
                        an area left out of an election (e.g. postponed)
election_constituencies.not_contested_reason
                        no election there on this day (off-cycle state, FCT)
election_constituencies.candidate_count
                        how many candidates stand in the area
elections.seats_official
                        INEC's seat count (109, 360, 28, 1,019)

Revision ID: 3e5a7c9b1d2f
Revises: 2d4f6a8c0e1b
Create Date: 2026-11-24 18:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "3e5a7c9b1d2f"
down_revision: Union[str, Sequence[str], None] = "2d4f6a8c0e1b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

AREAS = (("state_id", "states", "state"), ("senatorial_district_id", "senatorial_districts", "district"),
         ("federal_constituency_id", "federal_constituencies", "federal"),
         ("state_constituency_id", "state_constituencies", "assembly"))


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "election_days",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("day_date", sa.Date(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("late_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_election_days_name_not_empty"),
        sa.CheckConstraint("starts_at < ends_at", name="ck_election_days_window"),
        sa.CheckConstraint("late_at >= starts_at AND late_at <= ends_at", name="ck_election_days_late_in_window"),
        sa.UniqueConstraint("name", "day_date", name="uq_election_days_name_date"),
    )
    op.create_index("ix_election_days_day_date", "election_days", ["day_date"])
    op.create_index("uq_election_days_one_current", "election_days", ["is_current"], unique=True,
                    postgresql_where=sa.text("is_current"))

    op.create_table(
        "election_day_parties",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("election_day_id", sa.Uuid(), nullable=False),
        sa.Column("party_id", sa.Uuid(), nullable=False),
        sa.Column("ballot_order", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["election_day_id"], ["election_days.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["party_id"], ["political_parties.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("election_day_id", "party_id", name="uq_election_day_parties_day_party"),
        sa.UniqueConstraint("election_day_id", "ballot_order", name="uq_election_day_parties_day_order"),
        sa.CheckConstraint("ballot_order >= 1", name="ck_election_day_parties_order_positive"),
    )
    op.create_index("ix_election_day_parties_party_id", "election_day_parties", ["party_id"])

    op.add_column("elections", sa.Column("election_day_id", sa.Uuid(), nullable=True))
    op.create_index("ix_elections_election_day_id", "elections", ["election_day_id"])
    op.create_foreign_key("fk_elections_election_day_id", "elections", "election_days", ["election_day_id"], ["id"],
                          ondelete="RESTRICT")
    op.create_index("uq_elections_day_type", "elections", ["election_day_id", "election_type"], unique=True,
                    postgresql_where=sa.text("election_day_id IS NOT NULL"))

    for column, table, short in AREAS:
        op.add_column("election_constituencies", sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(f"fk_election_constituencies_{column}", "election_constituencies", table,
                              [column], ["id"], ondelete="RESTRICT")
        op.create_index(f"ix_election_constituencies_{short}", "election_constituencies", ["election_id", column])
    op.add_column("election_constituencies", sa.Column("left_out_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("election_constituencies", sa.Column("left_out_reason", sa.String(500), nullable=True))
    op.add_column("election_constituencies", sa.Column("left_out_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_election_constituencies_left_out_by_id", "election_constituencies", "users",
                          ["left_out_by_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_election_constituencies_left_out_reason", "election_constituencies",
                               "(left_out_at IS NULL) = (left_out_reason IS NULL)")
    op.add_column("election_constituencies", sa.Column("not_contested_reason", sa.String(300), nullable=True))
    op.add_column("election_constituencies", sa.Column("candidate_count", sa.Integer(), nullable=True))
    op.create_check_constraint("ck_election_constituencies_candidate_count", "election_constituencies",
                               "candidate_count IS NULL OR candidate_count >= 0")
    op.add_column("elections", sa.Column("seats_official", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("elections", "seats_official")
    op.drop_constraint("ck_election_constituencies_candidate_count", "election_constituencies", type_="check")
    op.drop_column("election_constituencies", "candidate_count")
    op.drop_column("election_constituencies", "not_contested_reason")
    op.drop_constraint("ck_election_constituencies_left_out_reason", "election_constituencies", type_="check")
    op.drop_constraint("fk_election_constituencies_left_out_by_id", "election_constituencies", type_="foreignkey")
    for column in ("left_out_by_id", "left_out_reason", "left_out_at"):
        op.drop_column("election_constituencies", column)
    for column, _, short in AREAS:
        op.drop_index(f"ix_election_constituencies_{short}", table_name="election_constituencies")
        op.drop_constraint(f"fk_election_constituencies_{column}", "election_constituencies", type_="foreignkey")
        op.drop_column("election_constituencies", column)
    op.drop_index("uq_elections_day_type", table_name="elections")
    op.drop_constraint("fk_elections_election_day_id", "elections", type_="foreignkey")
    op.drop_index("ix_elections_election_day_id", table_name="elections")
    op.drop_column("elections", "election_day_id")
    op.drop_index("ix_election_day_parties_party_id", table_name="election_day_parties")
    op.drop_table("election_day_parties")
    op.drop_index("uq_election_days_one_current", table_name="election_days")
    op.drop_index("ix_election_days_day_date", table_name="election_days")
    op.drop_table("election_days")
