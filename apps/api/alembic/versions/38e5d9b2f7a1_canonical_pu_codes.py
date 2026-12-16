"""Store polling-unit codes in the canonical two-digit-state form ("31-05-01-001").

Codes imported earlier in the three-digit form ("031-05-01-001") are rewritten
by dropping the leading zero. If both forms of one code exist (the same PU
imported twice), the migration stops instead of guessing which row to keep.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "38e5d9b2f7a1"
down_revision: Union[str, Sequence[str], None] = "27d4c8a1e6f0"
branch_labels = None
depends_on = None

CANONICAL = "^[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3}$"
LOOSE = "^[0-9]{2,3}-[0-9]{2}-[0-9]{2}-[0-9]{3}$"


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM polling_units a
                JOIN polling_units b ON b.full_code = substr(a.full_code, 2)
                WHERE a.full_code ~ '^0[0-9]{2}-'
            ) THEN
                RAISE EXCEPTION 'Some polling units exist in both the 031- and 31- form of the same code; merge them first.';
            END IF;
            IF EXISTS (SELECT 1 FROM polling_units WHERE full_code ~ '^[1-9][0-9]{2}-') THEN
                RAISE EXCEPTION 'Some polling-unit codes have a three-digit state part that does not start with 0.';
            END IF;
        END $$;
        """
    )
    op.execute("UPDATE polling_units SET full_code = substr(full_code, 2) WHERE full_code ~ '^0[0-9]{2}-'")
    op.drop_constraint("ck_polling_units_full_code_format", "polling_units", type_="check")
    op.create_check_constraint("ck_polling_units_full_code_format", "polling_units", f"full_code ~ '{CANONICAL}'")


def downgrade() -> None:
    # Codes stay in the two-digit form, which the looser rule also allows.
    op.drop_constraint("ck_polling_units_full_code_format", "polling_units", type_="check")
    op.create_check_constraint("ck_polling_units_full_code_format", "polling_units", f"full_code ~ '{LOOSE}'")
