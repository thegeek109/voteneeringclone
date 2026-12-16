"""Test elections.

election_days.is_test          a test day (rehearsal with synthetic data)
elections.is_test              a test election (always its day's flag)
elections.irev_test_allowed_at the audited "Fetch from IReV for this test
elections.irev_test_allowed_by_id   election" tick (test elections only)

The database holds the rules, so no code path can break them:
  - the flag is set when the day or election is created and never changed;
  - a test election belongs to a test day, a real one never does;
  - a test day never shares a date or overlaps the window of a real day,
    whichever of the two is created or moved second;
  - a test day or election is never current;
  - only a test election may limit the presidential election to states (a
    PRESIDENTIAL area with a state); a real presidential election covers the
    whole country, as before.

Revision ID: d1f3a5c7e9b2
Revises: d7f9b1c3e5a7 (was 7c4e9a1d3b5f; re-pointed when merged onto the coalition-agents head)
Create Date: 2026-12-02 12:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d1f3a5c7e9b2"
down_revision: Union[str, Sequence[str], None] = "d7f9b1c3e5a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("election_days", sa.Column("is_test", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("elections", sa.Column("is_test", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("elections", sa.Column("irev_test_allowed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("elections", sa.Column("irev_test_allowed_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_elections_irev_test_allowed_by_id_users", "elections", "users",
                          ["irev_test_allowed_by_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_election_days_test_not_current", "election_days", "NOT (is_test AND is_current)")
    op.create_check_constraint("ck_elections_test_not_current", "elections", "NOT (is_test AND is_current)")
    op.create_check_constraint("ck_elections_irev_test_only_test", "elections",
                               "irev_test_allowed_at IS NULL OR is_test")

    op.execute("""
        CREATE OR REPLACE FUNCTION election_days_test_rules() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.is_test IS DISTINCT FROM OLD.is_test THEN
                RAISE EXCEPTION 'An election day''s test flag is set when it is created and cannot be changed.'
                    USING ERRCODE = 'check_violation';
            END IF;
            -- One writer at a time, so two days created together cannot both pass.
            PERFORM pg_advisory_xact_lock(hashtext('election_days_test_rules'));
            IF EXISTS (
                SELECT 1 FROM election_days d
                WHERE d.id <> NEW.id AND d.is_test <> NEW.is_test
                  AND (d.day_date = NEW.day_date
                       OR tstzrange(d.starts_at, d.ends_at) && tstzrange(NEW.starts_at, NEW.ends_at))
            ) THEN
                RAISE EXCEPTION 'A test day cannot share a date or overlap the window of a real election day.'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER election_days_test_rules BEFORE INSERT OR UPDATE ON election_days
        FOR EACH ROW EXECUTE FUNCTION election_days_test_rules();
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION elections_test_rules() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.is_test IS DISTINCT FROM OLD.is_test THEN
                RAISE EXCEPTION 'An election''s test flag is set when it is created and cannot be changed.'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.election_day_id IS NULL THEN
                IF NEW.is_test THEN
                    RAISE EXCEPTION 'A test election belongs to a test day.' USING ERRCODE = 'check_violation';
                END IF;
            ELSIF NEW.is_test <> (SELECT d.is_test FROM election_days d WHERE d.id = NEW.election_day_id) THEN
                RAISE EXCEPTION 'A test election belongs to a test day, and a real election to a real day.'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER elections_test_rules BEFORE INSERT OR UPDATE ON elections
        FOR EACH ROW EXECUTE FUNCTION elections_test_rules();
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION election_constituencies_test_rules() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.constituency_type = 'PRESIDENTIAL' AND NEW.state_id IS NOT NULL
               AND NOT COALESCE((SELECT e.is_test FROM elections e WHERE e.id = NEW.election_id), false) THEN
                RAISE EXCEPTION 'Only a test election can limit the presidential election to states.'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER election_constituencies_test_rules BEFORE INSERT OR UPDATE ON election_constituencies
        FOR EACH ROW EXECUTE FUNCTION election_constituencies_test_rules();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER election_constituencies_test_rules ON election_constituencies")
    op.execute("DROP FUNCTION election_constituencies_test_rules()")
    op.execute("DROP TRIGGER elections_test_rules ON elections")
    op.execute("DROP FUNCTION elections_test_rules()")
    op.execute("DROP TRIGGER election_days_test_rules ON election_days")
    op.execute("DROP FUNCTION election_days_test_rules()")
    op.drop_constraint("ck_elections_irev_test_only_test", "elections", type_="check")
    op.drop_constraint("ck_elections_test_not_current", "elections", type_="check")
    op.drop_constraint("ck_election_days_test_not_current", "election_days", type_="check")
    op.drop_constraint("fk_elections_irev_test_allowed_by_id_users", "elections", type_="foreignkey")
    op.drop_column("elections", "irev_test_allowed_by_id")
    op.drop_column("elections", "irev_test_allowed_at")
    op.drop_column("elections", "is_test")
    op.drop_column("election_days", "is_test")
