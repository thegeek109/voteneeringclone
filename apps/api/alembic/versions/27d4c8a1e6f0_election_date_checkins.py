"""Share check-ins across elections held on the same date."""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "27d4c8a1e6f0"
down_revision: Union[str, Sequence[str], None] = "19c7a4d2e6b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TRIGGER agent_check_ins_append_only ON agent_check_ins")
    op.add_column("agent_check_ins", sa.Column("election_date", sa.Date(), nullable=True))
    op.execute("UPDATE agent_check_ins SET election_date = elections.election_date FROM elections WHERE elections.id = agent_check_ins.election_id")
    op.alter_column("agent_check_ins", "election_date", nullable=False)
    op.drop_constraint("uq_agent_check_ins_assignment", "agent_check_ins", type_="unique")
    op.create_unique_constraint("uq_agent_check_ins_assignment_date", "agent_check_ins", ["election_date", "assignment_id"])
    op.drop_index("ix_agent_check_ins_pu", table_name="agent_check_ins")
    op.create_index("ix_agent_check_ins_pu", "agent_check_ins", ["election_date", "polling_unit_id"])
    op.execute("CREATE TRIGGER agent_check_ins_append_only BEFORE UPDATE OR DELETE ON agent_check_ins FOR EACH ROW EXECUTE FUNCTION agent_check_ins_guard()")


def downgrade() -> None:
    op.drop_index("ix_agent_check_ins_pu", table_name="agent_check_ins")
    op.create_index("ix_agent_check_ins_pu", "agent_check_ins", ["election_id", "polling_unit_id"])
    op.drop_constraint("uq_agent_check_ins_assignment_date", "agent_check_ins", type_="unique")
    op.create_unique_constraint("uq_agent_check_ins_assignment", "agent_check_ins", ["election_id", "assignment_id"])
    op.drop_column("agent_check_ins", "election_date")
