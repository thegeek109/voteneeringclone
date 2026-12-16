import uuid
from typing import Any
from datetime import datetime, timezone

from pydantic import BaseModel

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.geography import PollingUnit
from app.services.calls import CallView
from app.services.pu_import import RowError


class PollingUnitRef(BaseModel):
    id: uuid.UUID
    code: str  # full code as text, e.g. "031-12-02-006"
    name: str
    registered_voters: int | None
    ward_id: uuid.UUID
    ward_code: str
    ward_name: str
    lga_id: uuid.UUID
    lga_code: str
    lga_name: str

    @classmethod
    def of(cls, pu: PollingUnit) -> "PollingUnitRef":
        return cls(
            id=pu.id,
            code=pu.full_code,
            name=pu.name,
            registered_voters=pu.registered_voters,
            ward_id=pu.ward.id,
            ward_code=pu.ward.code,
            ward_name=pu.ward.name,
            lga_id=pu.ward.lga.id,
            lga_code=pu.ward.lga.code,
            lga_name=pu.ward.lga.name,
        )


class AgentRef(BaseModel):
    id: uuid.UUID
    full_name: str
    phone: str | None

    @classmethod
    def of(cls, user: User) -> "AgentRef":
        return cls(id=user.id, full_name=user.full_name, phone=user.phone)


class AssignmentOut(BaseModel):
    id: uuid.UUID
    assigned_at: datetime
    polling_unit: PollingUnitRef
    # The election this assignment is for (None: an older, day-less row).
    election_id: uuid.UUID | None = None

    @classmethod
    def of(cls, a: AgentAssignment) -> "AssignmentOut":
        return cls(
            id=a.id,
            assigned_at=a.assigned_at,
            polling_unit=PollingUnitRef.of(a.polling_unit),
            election_id=a.election_id,
        )


class ElectionChipOut(BaseModel):
    """One election an agent covers at their polling unit that day."""
    id: uuid.UUID
    type: str
    short_label: str  # "Senate", "House of Reps"


class CallOut(BaseModel):
    """A call from the room to an agent. Times are UTC; the room shows Lagos time."""
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str
    caller_name: str
    started_at: datetime
    outcome: str | None  # reached | no_answer | switched_off | busy | wrong_number | null
    outcome_label: str  # "No outcome recorded" when null
    note: str | None
    pu_code: str | None

    @classmethod
    def of(cls, c: CallView) -> "CallOut":
        return cls(**c.__dict__)


class ArrivalOut(BaseModel):
    """The agent's day on the election's date (Agents screen): "Arrived 07:42"
    or "Not arrived", and the status taps. Times as the phone recorded them."""

    arrived_at: datetime | None
    accreditation_started_at: datetime | None
    voting_started_at: datetime | None


class AliasOut(BaseModel):
    """Another name an agent is known by (spec 8.22). Staff only."""
    id: uuid.UUID
    alias: str
    created_at: datetime


class AgentOut(BaseModel):
    id: uuid.UUID
    full_name: str
    phone: str | None
    is_active: bool
    # Whether the agent has a PIN and when it was issued (null if unknown).
    # Nobody can see the PIN itself.
    has_pin: bool
    pin_set_at: datetime | None
    # Sign-in is locked (wrong PINs) on the owner's device or on unknown ones.
    locked: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    assignment: AssignmentOut | None
    # A caller recorded "Wrong number"; cleared by a new number or a Reached call.
    phone_may_be_wrong: bool = False
    last_call: CallOut | None = None
    # Every election they cover at that polling unit that day, in the day's
    # order (one person, several elections: shown once with these chips).
    elections: list[ElectionChipOut] = []
    # polling_unit, ward or lga (coalition agents hold a ward or LGA instead).
    agent_type: str = "polling_unit"
    # On the election's list, once check-in has opened: arrived or not, and the
    # taps. Null before check-in opens, or when the agent is not on the list.
    arrival: ArrivalOut | None = None
    # Other names, for voice and typed calling (filled on the Agents list only).
    aliases: list[AliasOut] = []

    @classmethod
    def of(
        cls, user: User, assignment: AgentAssignment | None, last_call: CallView | None = None,
        elections: list[ElectionChipOut] | None = None, arrival: Any = None,
    ) -> "AgentOut":
        now = datetime.now(timezone.utc)
        locks = [t for t in (user.locked_until, user.stranger_locked_until) if t and t > now]
        return cls(
            id=user.id,
            full_name=user.full_name,
            phone=user.phone,
            is_active=user.is_active,
            has_pin=user.pin_hash is not None,
            pin_set_at=user.pin_set_at,
            locked=bool(locks),
            locked_until=max(locks) if locks else None,
            last_login_at=user.last_login_at,
            agent_type=user.agent_type or "polling_unit",
            assignment=AssignmentOut.of(assignment) if assignment else None,
            phone_may_be_wrong=user.phone_suspect_since is not None,
            last_call=CallOut.of(last_call) if last_call else None,
            elections=elections or [],
            arrival=ArrivalOut(**arrival.__dict__) if arrival is not None and assignment is not None else None,
        )


class RowErrorOut(BaseModel):
    line: int
    pu_code: str
    message: str

    @classmethod
    def of(cls, e: RowError) -> "RowErrorOut":
        return cls(line=e.line, pu_code=e.pu_code, message=e.message)


class Page[T](BaseModel):
    total: int
    items: list[T]
