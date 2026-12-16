"""auth, agents, assignments, audit log; PU full code

Revision ID: a1c3e5f70b21
Revises: fc661bf4c28c
Create Date: 2026-11-11 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "a1c3e5f70b21"
down_revision: Union[str, Sequence[str], None] = "fc661bf4c28c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id",
        sa.Uuid(),
        server_default=sa.text("gen_random_uuid()"),
        nullable=False,
    )


def _ts(name: str, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if default else None,
        nullable=nullable,
    )


def upgrade() -> None:
    # --- polling_units: full INEC code as text + registered voters --------
    op.add_column(
        "polling_units", sa.Column("full_code", sa.String(20), nullable=True)
    )
    op.add_column(
        "polling_units",
        sa.Column("registered_voters", sa.Integer(), nullable=True),
    )
    op.execute(
        """
        UPDATE polling_units pu
        SET full_code = s.code || '-' || l.code || '-' || w.code || '-' || pu.code
        FROM wards w
        JOIN lgas l ON l.id = w.lga_id
        JOIN states s ON s.id = l.state_id
        WHERE w.id = pu.ward_id
        """
    )
    op.alter_column("polling_units", "full_code", nullable=False)
    op.create_unique_constraint(
        "uq_polling_units_full_code", "polling_units", ["full_code"]
    )
    op.create_check_constraint(
        "ck_polling_units_full_code_format",
        "polling_units",
        "full_code ~ '^[0-9]{3}-[0-9]{2}-[0-9]{2}-[0-9]{3}$'",
    )
    op.create_check_constraint(
        "ck_polling_units_registered_voters_non_negative",
        "polling_units",
        "registered_voters IS NULL OR registered_voters >= 0",
    )

    # --- users -------------------------------------------------------------
    op.create_table(
        "users",
        _uuid_pk(),
        sa.Column(
            "role",
            sa.Enum(
                "agent",
                "coordinator",
                "admin",
                "super_admin",
                name="user_role_enum",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("phone", sa.String(20), nullable=True),
        sa.Column("email", sa.String(254), nullable=True),
        sa.Column("pin_hash", sa.Text(), nullable=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("mfa_secret_encrypted", sa.Text(), nullable=True),
        _ts("mfa_enabled_at", nullable=True, default=False),
        sa.Column("mfa_last_step", sa.Integer(), nullable=True),
        sa.Column("scope_lga_id", sa.Uuid(), nullable=True),
        sa.Column("scope_ward_id", sa.Uuid(), nullable=True),
        _ts("phone_verified_at", nullable=True, default=False),
        sa.Column(
            "failed_attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        _ts("locked_until", nullable=True, default=False),
        _ts("last_login_at", nullable=True, default=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "length(trim(full_name)) > 0", name="ck_users_full_name_not_empty"
        ),
        sa.CheckConstraint(
            "role <> 'agent' OR phone IS NOT NULL",
            name="ck_users_agent_has_phone",
        ),
        sa.CheckConstraint(
            "role = 'agent' OR email IS NOT NULL",
            name="ck_users_staff_has_email",
        ),
        sa.CheckConstraint(
            "email IS NULL OR email = lower(email)",
            name="ck_users_email_lowercase",
        ),
        sa.CheckConstraint(
            "(role = 'coordinator' AND "
            "(scope_lga_id IS NULL) <> (scope_ward_id IS NULL)) "
            "OR (role <> 'coordinator' AND scope_lga_id IS NULL "
            "AND scope_ward_id IS NULL)",
            name="ck_users_coordinator_scope",
        ),
        sa.ForeignKeyConstraint(
            ["scope_lga_id"], ["lgas.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["scope_ward_id"], ["wards.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_users_role", "users", ["role"])
    op.create_index("ix_users_scope_lga_id", "users", ["scope_lga_id"])
    op.create_index("ix_users_scope_ward_id", "users", ["scope_ward_id"])

    # --- auth_sessions -----------------------------------------------------
    op.create_table(
        "auth_sessions",
        _uuid_pk(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column(
            "is_mfa_pending",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        _ts("created_at"),
        _ts("expires_at", default=False),
        _ts("revoked_at", nullable=True, default=False),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(500), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_auth_sessions_user_id", "auth_sessions", ["user_id"]
    )

    # --- one_time_codes ----------------------------------------------------
    op.create_table(
        "one_time_codes",
        _uuid_pk(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "purpose",
            sa.Enum(
                "set_pin",
                name="one_time_code_purpose_enum",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("code_hash", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("expires_at", default=False),
        sa.Column(
            "attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        _ts("used_at", nullable=True, default=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_one_time_codes_user_id", "one_time_codes", ["user_id"]
    )

    # --- agent_assignments -------------------------------------------------
    op.create_table(
        "agent_assignments",
        _uuid_pk(),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("polling_unit_id", sa.Uuid(), nullable=False),
        sa.Column("assigned_by_id", sa.Uuid(), nullable=True),
        _ts("assigned_at"),
        _ts("ended_at", nullable=True, default=False),
        sa.Column("ended_by_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["polling_unit_id"], ["polling_units.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["ended_by_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_agent_assignments_active_pu",
        "agent_assignments",
        ["polling_unit_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index(
        "uq_agent_assignments_active_agent",
        "agent_assignments",
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )

    # --- audit_log ---------------------------------------------------------
    op.create_table(
        "audit_log",
        _uuid_pk(),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=True),
        sa.Column("entity_id", sa.String(64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("ip", sa.String(64), nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_log_actor_id", "audit_log", ["actor_id"])
    op.create_index(
        "ix_audit_log_entity", "audit_log", ["entity_type", "entity_id"]
    )
    op.create_index("ix_audit_log_created_at", "audit_log", ["created_at"])


def downgrade() -> None:
    op.drop_table("audit_log")
    op.drop_table("agent_assignments")
    op.drop_table("one_time_codes")
    op.drop_table("auth_sessions")
    op.drop_table("users")
    op.drop_constraint(
        "ck_polling_units_registered_voters_non_negative",
        "polling_units",
        type_="check",
    )
    op.drop_constraint(
        "ck_polling_units_full_code_format", "polling_units", type_="check"
    )
    op.drop_constraint(
        "uq_polling_units_full_code", "polling_units", type_="unique"
    )
    op.drop_column("polling_units", "registered_voters")
    op.drop_column("polling_units", "full_code")
