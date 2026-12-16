"""Other names for agents, for voice and typed calling (spec 8.22).

agent_aliases   one row per other name an agent is known by ("Mama Ngozi"):
                agent, the name (trimmed, 1-80 characters), who added it and
                when. Unique per agent ignoring letter case. Rows are
                removed when staff remove the name (audited); nothing else
                changes them.

Additive only: the code deployed before this keeps working.

Revision ID: f2b4d6e8a0c3
Revises: e6a8c0e2f4b7
Create Date: 2026-12-15 18:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2b4d6e8a0c3"
down_revision: Union[str, Sequence[str], None] = "e6a8c0e2f4b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_aliases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(length=80), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("char_length(alias) BETWEEN 1 AND 80 AND alias = btrim(alias)",
                           name="ck_agent_aliases_alias"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_agent_aliases_agent_alias", "agent_aliases", ["agent_id", sa.text("lower(alias)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_agent_aliases_agent_alias", table_name="agent_aliases")
    op.drop_table("agent_aliases")
