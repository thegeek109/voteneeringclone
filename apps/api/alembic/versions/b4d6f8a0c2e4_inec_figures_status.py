"""INEC comparison pages: each unit's figures status, kept with its comparison.

inec_comparisons gains
  figures_status  match | differs | waiting | no_agent: the agent's current
                  figures against INEC's, on the party figures and the total
                  valid votes only (the S/N and the other lines are left to
                  the older comparison status)
  figures_gap     the largest difference on those lines (for "largest gaps")

irev_sources gains manual_checks: {scope key: when "Check INEC now" was last
accepted for it}, for the two-minute cooldown (every press is also in the
audit log, with who pressed it).

The two new columns are computed from the lines already stored, here for existing rows and by
inec.refresh from now on. Polling units with no comparison row have no agent
result and nothing from INEC. No figure is changed.

Revision ID: b4d6f8a0c2e4
Revises: 8e6a0c2d4f7b
Create Date: 2026-12-01 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision: str = "b4d6f8a0c2e4"
down_revision: Union[str, Sequence[str], None] = "8e6a0c2d4f7b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The compared lines: every party and the total valid votes (line 7).
COMPARED = "(l->>'kind' = 'party' OR (l->>'kind' = 'field' AND l->>'key' = 'valid'))"

# The same rule as inec.figures_status, for rows already stored (a test runs it).
BACKFILL = f"""
        UPDATE inec_comparisons c SET
          figures_status = CASE
            WHEN c.result_version_id IS NULL THEN 'no_agent'
            WHEN c.irev_reading_id IS NULL THEN 'waiting'
            WHEN EXISTS (SELECT 1 FROM jsonb_array_elements(c.lines) l WHERE {COMPARED}
                         AND (coalesce((l->>'missing')::boolean, false) OR coalesce((l->>'unsure')::boolean, false)))
              THEN 'waiting'
            WHEN EXISTS (SELECT 1 FROM jsonb_array_elements(c.lines) l WHERE {COMPARED}
                         AND coalesce((l->>'differs')::boolean, false))
              THEN 'differs'
            ELSE 'match' END,
          figures_gap = coalesce((SELECT max(abs((l->>'difference')::numeric))::int
                                  FROM jsonb_array_elements(c.lines) l
                                  WHERE {COMPARED} AND coalesce((l->>'differs')::boolean, false)), 0)
"""


def upgrade() -> None:
    op.add_column("inec_comparisons", sa.Column(
        "figures_status", sa.String(10), server_default="no_agent", nullable=False))
    op.add_column("inec_comparisons", sa.Column(
        "figures_gap", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.create_check_constraint(
        "ck_inec_comparisons_figures_status", "inec_comparisons",
        "figures_status IN ('match', 'differs', 'waiting', 'no_agent')")
    op.execute(BACKFILL)
    op.create_index("ix_inec_comparisons_figures", "inec_comparisons",
                    ["election_id", "figures_status", "figures_gap"])
    op.add_column("irev_sources", sa.Column(
        "manual_checks", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))


def downgrade() -> None:
    op.drop_column("irev_sources", "manual_checks")
    op.drop_index("ix_inec_comparisons_figures", table_name="inec_comparisons")
    op.drop_constraint("ck_inec_comparisons_figures_status", "inec_comparisons", type_="check")
    op.drop_column("inec_comparisons", "figures_gap")
    op.drop_column("inec_comparisons", "figures_status")
