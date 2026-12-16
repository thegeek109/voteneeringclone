
"""create geographic master data

Revision ID: f8aed555a583
Revises:
Create Date: 2026-11-02 09:53:18.121093
"""

from typing import Sequence, Union

import geoalchemy2
import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f8aed555a583"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create geographic master data tables."""

    # Ensure PostGIS is available before creating spatial columns.
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    # States
    op.create_table(
        "states",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column(
            "boundary",
            geoalchemy2.types.Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                spatial_index=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(code) <> ''",
            name="ck_states_code_not_empty",
        ),
        sa.CheckConstraint(
            "btrim(name) <> ''",
            name="ck_states_name_not_empty",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
        sa.UniqueConstraint("name"),
    )

    # Local Government Areas
    op.create_table(
        "lgas",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("state_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column(
            "boundary",
            geoalchemy2.types.Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                spatial_index=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(code) <> ''",
            name="ck_lgas_code_not_empty",
        ),
        sa.CheckConstraint(
            "btrim(name) <> ''",
            name="ck_lgas_name_not_empty",
        ),
        sa.ForeignKeyConstraint(
            ["state_id"],
            ["states.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "state_id",
            "code",
            name="uq_lgas_state_code",
        ),
    )

    op.create_index(
        op.f("ix_lgas_state_id"),
        "lgas",
        ["state_id"],
        unique=False,
    )

    # Wards
    op.create_table(
        "wards",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("lga_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column(
            "boundary",
            geoalchemy2.types.Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                spatial_index=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(code) <> ''",
            name="ck_wards_code_not_empty",
        ),
        sa.CheckConstraint(
            "btrim(name) <> ''",
            name="ck_wards_name_not_empty",
        ),
        sa.ForeignKeyConstraint(
            ["lga_id"],
            ["lgas.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "lga_id",
            "code",
            name="uq_wards_lga_code",
        ),
    )

    op.create_index(
        op.f("ix_wards_lga_id"),
        "wards",
        ["lga_id"],
        unique=False,
    )

    # Polling Units
    op.create_table(
        "polling_units",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("ward_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "location",
            geoalchemy2.types.Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                from_text="ST_GeogFromText",
                name="geography",
                spatial_index=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(code) <> ''",
            name="ck_polling_units_code_not_empty",
        ),
        sa.CheckConstraint(
            "btrim(name) <> ''",
            name="ck_polling_units_name_not_empty",
        ),
        sa.ForeignKeyConstraint(
            ["ward_id"],
            ["wards.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "ward_id",
            "code",
            name="uq_polling_units_ward_code",
        ),
    )

    op.create_index(
        "ix_polling_units_name",
        "polling_units",
        ["name"],
        unique=False,
    )

    op.create_index(
        op.f("ix_polling_units_ward_id"),
        "polling_units",
        ["ward_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove geographic master data tables."""

    # Drop ordinary indexes before their tables.
    op.drop_index(
        op.f("ix_polling_units_ward_id"),
        table_name="polling_units",
    )
    op.drop_index(
        "ix_polling_units_name",
        table_name="polling_units",
    )
    op.drop_table("polling_units")

    op.drop_index(
        op.f("ix_wards_lga_id"),
        table_name="wards",
    )
    op.drop_table("wards")

    op.drop_index(
        op.f("ix_lgas_state_id"),
        table_name="lgas",
    )
    op.drop_table("lgas")

    op.drop_table("states")

    # Do not drop PostGIS or its system tables.
