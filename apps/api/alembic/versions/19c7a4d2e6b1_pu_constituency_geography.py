"""Add constituency geography and retain two-digit Plateau PU prefixes."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "19c7a4d2e6b1"
down_revision: Union[str, Sequence[str], None] = "a7c9e1b3d5f6"
branch_labels = None
depends_on = None


def _area_table(name: str, constraint: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("state_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(150), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["state_id"], ["states.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_id", "code", name=constraint),
    )
    op.create_index(f"ix_{name}_state_id", name, ["state_id"])


def upgrade() -> None:
    _area_table("senatorial_districts", "uq_senatorial_districts_state_code")
    _area_table("federal_constituencies", "uq_federal_constituencies_state_code")
    op.add_column("lgas", sa.Column("senatorial_district_id", sa.Uuid(), nullable=True))
    op.add_column("lgas", sa.Column("federal_constituency_id", sa.Uuid(), nullable=True))
    op.create_index("ix_lgas_senatorial_district_id", "lgas", ["senatorial_district_id"])
    op.create_index("ix_lgas_federal_constituency_id", "lgas", ["federal_constituency_id"])
    op.create_foreign_key("fk_lgas_senatorial_district_id", "lgas", "senatorial_districts", ["senatorial_district_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_lgas_federal_constituency_id", "lgas", "federal_constituencies", ["federal_constituency_id"], ["id"], ondelete="RESTRICT")
    op.drop_constraint("ck_polling_units_full_code_format", "polling_units", type_="check")
    op.create_check_constraint("ck_polling_units_full_code_format", "polling_units", "full_code ~ '^[0-9]{2,3}-[0-9]{2}-[0-9]{2}-[0-9]{3}$'")


def downgrade() -> None:
    op.drop_constraint("ck_polling_units_full_code_format", "polling_units", type_="check")
    op.create_check_constraint("ck_polling_units_full_code_format", "polling_units", "full_code ~ '^[0-9]{3}-[0-9]{2}-[0-9]{2}-[0-9]{3}$'")
    op.drop_constraint("fk_lgas_federal_constituency_id", "lgas", type_="foreignkey")
    op.drop_constraint("fk_lgas_senatorial_district_id", "lgas", type_="foreignkey")
    op.drop_index("ix_lgas_federal_constituency_id", table_name="lgas")
    op.drop_index("ix_lgas_senatorial_district_id", table_name="lgas")
    op.drop_column("lgas", "federal_constituency_id")
    op.drop_column("lgas", "senatorial_district_id")
    op.drop_index("ix_federal_constituencies_state_id", table_name="federal_constituencies")
    op.drop_index("ix_senatorial_districts_state_id", table_name="senatorial_districts")
    op.drop_table("federal_constituencies")
    op.drop_table("senatorial_districts")
