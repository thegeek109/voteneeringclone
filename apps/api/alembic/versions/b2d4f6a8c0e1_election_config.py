"""election configuration: current election, settings, ballot order, tracked parties

Revision ID: b2d4f6a8c0e1
Revises: a1c3e5f70b21
Create Date: 2026-11-12 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "b2d4f6a8c0e1"
down_revision: Union[str, Sequence[str], None] = "a1c3e5f70b21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- elections ----------------------------------------------------------
    op.add_column(
        "elections",
        sa.Column(
            "is_current",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "elections",
        sa.Column(
            "settings",
            postgresql.JSONB(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.create_index(
        "uq_elections_one_current",
        "elections",
        ["is_current"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )

    # --- political_parties ---------------------------------------------------
    op.create_check_constraint(
        "ck_political_parties_code_not_others",
        "political_parties",
        "upper(party_code) <> 'OTHERS'",
    )

    # --- election_parties ----------------------------------------------------
    op.add_column(
        "election_parties",
        sa.Column("ballot_order", sa.Integer(), nullable=True),
    )
    op.add_column(
        "election_parties",
        sa.Column(
            "is_tracked",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    # Existing rows (if any): number them alphabetically by party code, the
    # order INEC uses on the ballot. Reload the election file to correct it.
    op.execute(
        """
        UPDATE election_parties ep
        SET ballot_order = numbered.n
        FROM (
            SELECT ep2.id,
                   row_number() OVER (
                       PARTITION BY ep2.election_id ORDER BY pp.party_code
                   ) AS n
            FROM election_parties ep2
            JOIN political_parties pp ON pp.id = ep2.party_id
        ) AS numbered
        WHERE numbered.id = ep.id
        """
    )
    op.alter_column("election_parties", "ballot_order", nullable=False)
    op.create_unique_constraint(
        "uq_election_parties_election_ballot_order",
        "election_parties",
        ["election_id", "ballot_order"],
    )
    op.create_check_constraint(
        "ck_election_parties_ballot_order_positive",
        "election_parties",
        "ballot_order >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_election_parties_ballot_order_positive", "election_parties", type_="check"
    )
    op.drop_constraint(
        "uq_election_parties_election_ballot_order", "election_parties", type_="unique"
    )
    op.drop_column("election_parties", "is_tracked")
    op.drop_column("election_parties", "ballot_order")
    op.drop_constraint(
        "ck_political_parties_code_not_others", "political_parties", type_="check"
    )
    op.drop_index("uq_elections_one_current", table_name="elections")
    op.drop_column("elections", "settings")
    op.drop_column("elections", "is_current")
