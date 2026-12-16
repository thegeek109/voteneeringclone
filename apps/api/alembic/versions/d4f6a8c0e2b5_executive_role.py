"""The executive role (spec 8.24): a read-only dashboard for party leaders.

users.role         gains 'executive'.
users.exec_*       an executive's scope: all three empty (every election
                   and area) or all three set (one election plus one area:
                   the state, an LGA or a ward). Nobody else has them.

No foreign keys on purpose: if the election or area is ever removed, the
scope cannot fall back to "everything"; the executive just sees nothing.

Additive only: the code deployed before this keeps working.

Revision ID: d4f6a8c0e2b5
Revises: c2e4a6b8d0f1
Create Date: 2026-12-15 06:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4f6a8c0e2b5"
down_revision: Union[str, Sequence[str], None] = "c2e4a6b8d0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLES_BEFORE = ("agent", "coordinator", "admin", "super_admin", "legal")
ROLES_AFTER = (*ROLES_BEFORE, "executive")

SCOPE_CHECK = (
    "(role = 'executive' AND ("
    "(exec_election_id IS NULL AND exec_area_level IS NULL AND exec_area_id IS NULL) OR "
    "(exec_election_id IS NOT NULL AND exec_area_level IS NOT NULL AND exec_area_id IS NOT NULL))) "
    "OR (role <> 'executive' AND exec_election_id IS NULL AND exec_area_level IS NULL "
    "AND exec_area_id IS NULL)"
)


def _role_check(roles) -> str:
    return "role IN (" + ", ".join(f"'{r}'" for r in roles) + ")"


def upgrade() -> None:
    op.drop_constraint("user_role_enum", "users", type_="check")
    op.create_check_constraint("user_role_enum", "users", _role_check(ROLES_AFTER))
    op.add_column("users", sa.Column("exec_election_id", sa.Uuid(), nullable=True))
    op.add_column("users", sa.Column("exec_area_level", sa.String(10), nullable=True))
    op.add_column("users", sa.Column("exec_area_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        "ck_users_exec_area_level", "users",
        "exec_area_level IS NULL OR exec_area_level IN ('state', 'lga', 'ward')",
    )
    op.create_check_constraint("ck_users_executive_scope", "users", SCOPE_CHECK)


def downgrade() -> None:
    # Refuses (check violation) while an executive account exists: remove
    # them first. Nothing is dropped silently.
    op.drop_constraint("ck_users_executive_scope", "users", type_="check")
    op.drop_constraint("ck_users_exec_area_level", "users", type_="check")
    op.drop_column("users", "exec_area_id")
    op.drop_column("users", "exec_area_level")
    op.drop_column("users", "exec_election_id")
    op.drop_constraint("user_role_enum", "users", type_="check")
    op.create_check_constraint("user_role_enum", "users", _role_check(ROLES_BEFORE))
