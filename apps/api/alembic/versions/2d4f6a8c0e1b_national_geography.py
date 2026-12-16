"""National areas: geopolitical zones, state constituencies, and each ward's
federal and state constituency.

geopolitical_zones          the six zones; states.zone_id links a state to one
state_constituencies        State House of Assembly seats (one state each; none in the FCT)
wards.federal_constituency_id / wards.state_constituency_id
                            a ward is in one of each. Constituencies may cross
                            LGAs and senatorial districts, so the links are on
                            the ward, not the LGA. Existing wards take their
                            LGA's federal constituency (Plateau, until the
                            national import sets every ward).

Revision ID: 2d4f6a8c0e1b
Revises: 1c3e5a7b9d2f
Create Date: 2026-11-24 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "2d4f6a8c0e1b"
down_revision: Union[str, Sequence[str], None] = "1c3e5a7b9d2f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "geopolitical_zones",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("code", sa.String(10), nullable=False),
        sa.Column("name", sa.String(50), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_geopolitical_zones_code"),
        sa.UniqueConstraint("name", name="uq_geopolitical_zones_name"),
    )
    op.add_column("states", sa.Column("zone_id", sa.Uuid(), nullable=True))
    op.create_index("ix_states_zone_id", "states", ["zone_id"])
    op.create_foreign_key("fk_states_zone_id", "states", "geopolitical_zones", ["zone_id"], ["id"], ondelete="RESTRICT")

    op.create_table(
        "state_constituencies",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("state_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(150), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["state_id"], ["states.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_id", "code", name="uq_state_constituencies_state_code"),
    )
    op.create_index("ix_state_constituencies_state_id", "state_constituencies", ["state_id"])

    for column, table in (("federal_constituency_id", "federal_constituencies"),
                          ("state_constituency_id", "state_constituencies")):
        op.add_column("wards", sa.Column(column, sa.Uuid(), nullable=True))
        op.create_index(f"ix_wards_{column}", "wards", [column])
        op.create_foreign_key(f"fk_wards_{column}", "wards", table, [column], ["id"], ondelete="RESTRICT")
    # Existing wards (Plateau) keep answering "which federal constituency".
    op.execute("""
        UPDATE wards SET federal_constituency_id = lgas.federal_constituency_id
        FROM lgas WHERE lgas.id = wards.lga_id AND wards.federal_constituency_id IS NULL
    """)


def downgrade() -> None:
    for column in ("state_constituency_id", "federal_constituency_id"):
        op.drop_constraint(f"fk_wards_{column}", "wards", type_="foreignkey")
        op.drop_index(f"ix_wards_{column}", table_name="wards")
        op.drop_column("wards", column)
    op.drop_index("ix_state_constituencies_state_id", table_name="state_constituencies")
    op.drop_table("state_constituencies")
    op.drop_constraint("fk_states_zone_id", "states", type_="foreignkey")
    op.drop_index("ix_states_zone_id", table_name="states")
    op.drop_column("states", "zone_id")
    op.drop_table("geopolitical_zones")
