"""Text messages to agents (eBulkSMS) and the sending switch.

sms_messages   one row per message (agent PINs): our msgid, the agent, the
               last 4 digits of the number only, status (queued / sent /
               delivered / failed / cancelled), reason, provider answer, units
               charged, attempts, the delivery report (numbers masked), and,
               until it is sent or given up, the encrypted text and the new
               PIN's hash
sms_control    one row: paused (and why), the last balance read, the last
               send time (rate limit)

Additive: the code deployed before this never reads these tables.

Revision ID: 745107aeec38
Revises: a1c3e5f7b9d0
Create Date: 2026-12-12 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "745107aeec38"
down_revision: Union[str, Sequence[str], None] = "a1c3e5f7b9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sms_messages",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("msgid", sa.String(30), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column("phone_last4", sa.String(4), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(300), nullable=True),
        sa.Column("provider_status", sa.String(40), nullable=True),
        sa.Column("units", sa.Numeric(12, 4), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("permanent", sa.Boolean(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("test_allowlisted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dlr_status", sa.String(60), nullable=True),
        sa.Column("dlr_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dlr_raw", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("body_ciphertext", sa.Text(), nullable=True),
        sa.Column("pin_hash", sa.String(255), nullable=True),
        sa.Column("pin_applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'sent', 'delivered', 'failed', 'cancelled')", name="ck_sms_messages_status"
        ),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("msgid"),
    )
    op.create_index("ix_sms_messages_agent", "sms_messages", ["agent_id", "created_at"])
    op.create_index("ix_sms_messages_batch", "sms_messages", ["batch_id"])
    op.create_index("ix_sms_messages_status", "sms_messages", ["status", "created_at"])
    op.create_table(
        "sms_control",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_reason", sa.String(40), nullable=True),
        sa.Column("paused_message", sa.String(300), nullable=True),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resumed_by_id", sa.Uuid(), nullable=True),
        sa.Column("balance", sa.Numeric(14, 4), nullable=True),
        sa.Column("balance_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("balance_error", sa.String(200), nullable=True),
        sa.Column("last_send_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_sms_control_one_row"),
        sa.ForeignKeyConstraint(["resumed_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute("INSERT INTO sms_control (id) VALUES (1)")


def downgrade() -> None:
    op.drop_table("sms_control")
    op.drop_index("ix_sms_messages_status", table_name="sms_messages")
    op.drop_index("ix_sms_messages_batch", table_name="sms_messages")
    op.drop_index("ix_sms_messages_agent", table_name="sms_messages")
    op.drop_table("sms_messages")
