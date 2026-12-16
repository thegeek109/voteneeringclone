"""Executive dashboard v2 (spec 8.24): race scopes and the lead over the evening.

users.exec_area_level   may now also be a race's own area: a Senate district
                        ('senatorial_district'), a House of Reps constituency
                        ('federal_constituency') or a State House of Assembly
                        constituency ('state_constituency'); widened to 30
                        characters to hold them.
exec_trend_points       one row per race about every 5 minutes while its day
                        is in progress, only when its approved figures
                        changed. Append-only (trigger). Deleting an election
                        (purge_election, migration f3b5d7e9a1c4) removes its
                        points with it: the purge's guard list gains this
                        table's guard, its row deletion and its counts one
                        line each. Every other guard and line is unchanged.

Additive only: the code deployed before this keeps working.

Revision ID: e6a8c0e2f4b7
Revises: d4f6a8c0e2b5
Create Date: 2026-12-15 14:00:00
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e6a8c0e2f4b7"
down_revision: Union[str, Sequence[str], None] = "d4f6a8c0e2b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEVELS_BEFORE = ("state", "lga", "ward")
LEVELS_AFTER = ("state", "senatorial_district", "federal_constituency", "state_constituency", "lga", "ward")

GUARD_SQL = """
CREATE OR REPLACE FUNCTION exec_trend_points_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'trend points are never deleted';
    END IF;
    RAISE EXCEPTION 'trend points are never changed';
END
$$ LANGUAGE plpgsql;
"""

NEW_GUARD = ("exec_trend_points", "exec_trend_points_guard")


def _module(filename: str, name: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _parts():
    warnings = _module("c2e4a6b8d0f1_sheet_warnings.py", "_sheet_warnings_c2e4a6b8d0f1")
    return warnings, warnings._purge(), warnings._incidents()


def _level_check(levels) -> str:
    return "exec_area_level IS NULL OR exec_area_level IN (" + ", ".join(f"'{x}'" for x in levels) + ")"


def _purge_sql(with_points: bool) -> list[str]:
    """The three purge functions as the sheet-warnings migration left them,
    plus this table when ``with_points``."""
    warnings, purge, incidents = _parts()
    extra = (warnings.NEW_GUARD, NEW_GUARD) if with_points else (warnings.NEW_GUARD,)
    guards = warnings._guards_sql(purge, incidents, extra)
    rows = warnings._rows_sql(purge, incidents, with_warnings=True)
    counts = warnings._counts_sql(purge, incidents, with_warnings=True)
    if with_points:
        rows = incidents._replace(rows, "    DELETE FROM sheet_warnings WHERE election_id = p_election;",
                                  "    DELETE FROM sheet_warnings WHERE election_id = p_election;\n"
                                  "    DELETE FROM exec_trend_points WHERE election_id = p_election;")
        counts = incidents._replace(
            counts,
            "        'sheet_warnings', (SELECT count(*) FROM sheet_warnings WHERE election_id = p_election),",
            "        'sheet_warnings', (SELECT count(*) FROM sheet_warnings WHERE election_id = p_election),\n"
            "        'exec_trend_points', (SELECT count(*) FROM exec_trend_points WHERE election_id = p_election),")
    return [guards, rows, counts, "REVOKE ALL ON FUNCTION _purge_guards(boolean) FROM PUBLIC", incidents.REGRANT]


def upgrade() -> None:
    op.alter_column("users", "exec_area_level", type_=sa.String(30), existing_type=sa.String(10),
                    existing_nullable=True)
    op.drop_constraint("ck_users_exec_area_level", "users", type_="check")
    op.create_check_constraint("ck_users_exec_area_level", "users", _level_check(LEVELS_AFTER))

    op.create_table(
        "exec_trend_points",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("election_id", sa.Uuid(), nullable=False),
        sa.Column("election_constituency_id", sa.Uuid(), nullable=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("our_party_code", sa.String(20), nullable=False),
        sa.Column("our_votes", sa.BigInteger(), nullable=False),
        sa.Column("rival_party_code", sa.String(20), nullable=True),
        sa.Column("rival_votes", sa.BigInteger(), nullable=False),
        sa.Column("approved_units", sa.Integer(), nullable=False),
        sa.Column("total_units", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["election_id"], ["elections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["election_constituency_id"], ["election_constituencies.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exec_trend_points_race", "exec_trend_points",
                    ["election_id", "election_constituency_id", "taken_at"])
    op.execute(GUARD_SQL)
    op.execute("CREATE TRIGGER exec_trend_points_guard BEFORE UPDATE OR DELETE ON exec_trend_points "
               "FOR EACH ROW EXECUTE FUNCTION exec_trend_points_guard()")
    for sql in _purge_sql(True):
        op.execute(sql)


def downgrade() -> None:
    for sql in _purge_sql(False):
        op.execute(sql)
    op.execute("DROP TRIGGER IF EXISTS exec_trend_points_guard ON exec_trend_points")
    op.execute("DROP FUNCTION IF EXISTS exec_trend_points_guard()")
    op.drop_table("exec_trend_points")
    # Refuses (check violation) while an executive has a race scope: change
    # them first. Nothing is narrowed silently.
    op.drop_constraint("ck_users_exec_area_level", "users", type_="check")
    op.create_check_constraint("ck_users_exec_area_level", "users", _level_check(LEVELS_BEFORE))
    op.alter_column("users", "exec_area_level", type_=sa.String(10), existing_type=sa.String(30),
                    existing_nullable=True)
