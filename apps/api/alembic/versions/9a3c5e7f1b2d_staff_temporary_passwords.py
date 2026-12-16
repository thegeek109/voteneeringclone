"""Staff accounts: temporary passwords.

users.password_must_change  the password is a temporary one the system made
                            (new account or reset); the person sets their
                            own before anything else at the next sign-in.

Revision ID: 9a3c5e7f1b2d
Revises: f3b5d7e9a1c4 (re-pointed when merged into staging; first written after 1c3e5a7b9d2f)
Create Date: 2026-11-21 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "9a3c5e7f1b2d"
down_revision: Union[str, Sequence[str], None] = "f3b5d7e9a1c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "password_must_change",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "password_must_change")
