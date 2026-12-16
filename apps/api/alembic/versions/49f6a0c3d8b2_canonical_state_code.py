"""Store the state code in its two-digit form ("31"), as the PU codes are.

A state imported earlier as "031" is rewritten to "31". If both a "031" and a
"31" row exist (the same state imported twice), the migration stops instead of
guessing which row to keep.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "49f6a0c3d8b2"
down_revision: Union[str, Sequence[str], None] = "38e5d9b2f7a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM states a JOIN states b ON b.code = substr(a.code, 2)
                WHERE a.code ~ '^0[0-9]{2}$'
            ) THEN
                RAISE EXCEPTION 'Both the 0NN and NN form of a state code exist (e.g. 031 and 31); merge the two state rows first.';
            END IF;
        END $$;
        """
    )
    op.execute("UPDATE states SET code = substr(code, 2) WHERE code ~ '^0[0-9]{2}$'")


def downgrade() -> None:
    # Two-digit codes are what both importers expect; nothing to undo.
    pass
