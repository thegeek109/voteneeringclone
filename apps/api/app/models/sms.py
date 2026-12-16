"""Text messages to agents (agent PINs) and the sending switch.

sms_messages   one row per message: who it is for (the agent; only the last
               4 digits of the number are kept here), our message id (the
               provider's ``msgid``, the same on every retry), what happened
               (queued / sent / delivered / failed / cancelled, the reason,
               units charged) and the delivery report. The message text is
               kept encrypted only until it is sent or given up, then wiped;
               the PIN's hash likewise (the PIN takes effect when the
               provider accepts the message, so a message that never goes
               changes nothing).
sms_control    one row: sending paused (out of credit, or a provider answer
               that needs a person), the last balance read, and the last send
               time (the rate limit).
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SmsStatus(str, Enum):
    QUEUED = "queued"  # waiting to be sent (or to be sent again, or paused)
    SENT = "sent"  # the provider accepted it; waiting for the delivery report
    DELIVERED = "delivered"  # the delivery report says it reached the phone
    FAILED = "failed"  # refused, undeliverable, or given up after retries
    CANCELLED = "cancelled"  # a newer PIN was issued before this one went


SMS_STATUSES = tuple(s.value for s in SmsStatus)
_STATUS_CHECK = "status IN (" + ", ".join(f"'{s}'" for s in SMS_STATUSES) + ")"


class SmsMessage(Base):
    __tablename__ = "sms_messages"

    __table_args__ = (
        CheckConstraint(_STATUS_CHECK, name="ck_sms_messages_status"),
        Index("ix_sms_messages_agent", "agent_id", "created_at"),
        Index("ix_sms_messages_batch", "batch_id"),
        Index("ix_sms_messages_status", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    # Ours, sent as the provider's msgid; the same on every retry.
    msgid: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False, default="agent_pin")
    phone_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default=SmsStatus.QUEUED.value)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # The provider's answer (SUCCESS, INVALID_RECIPIENT, ...) and units charged.
    provider_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    units: Mapped[float | None] = mapped_column(Numeric(12, 4), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # A send that may be tried again (network, 5xx, paused) or not (permanent).
    permanent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    # Sent although the agent is a test agent: their number is on SMS_TEST_ALLOWLIST.
    test_allowlisted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dlr_status: Mapped[str | None] = mapped_column(String(60), nullable=True)
    dlr_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The report as the provider gave it, phone numbers masked to the last 4 digits.
    dlr_raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Encrypted message text and the new PIN's hash: wiped once sent or given up.
    body_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pin_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SmsControl(Base):
    __tablename__ = "sms_control"

    __table_args__ = (CheckConstraint("id = 1", name="ck_sms_control_one_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The provider status that paused sending (INSUFFICIENT_CREDIT, AUTH_FAILURE, ...).
    paused_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    paused_message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resumed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    balance: Mapped[float | None] = mapped_column(Numeric(14, 4), nullable=True)
    balance_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    balance_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
