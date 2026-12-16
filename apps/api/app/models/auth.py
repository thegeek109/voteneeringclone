import uuid
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.geography import TimestampMixin


def _enum(enum_type: type[Enum], name: str) -> SAEnum:
    return SAEnum(
        enum_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda e: [member.value for member in e],
    )


class UserRole(str, Enum):
    AGENT = "agent"
    COORDINATOR = "coordinator"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"
    # The legal team: whole state, read-only on results. Sees the INEC
    # comparison, escalations and evidence, and moves escalations along.
    # Never agents, PINs, results review or setup.
    LEGAL = "legal"
    # Party leaders (spec 8.24): read-only, the executive dashboard only.
    # Scope: every election and area, or one election plus one area.
    EXECUTIVE = "executive"


class AgentType(str, Enum):
    """What an agent sends. Every agent is a polling-unit agent unless made
    one of the two coalition types (spec: three agent types)."""

    POLLING_UNIT = "polling_unit"  # Form EC8A at one polling unit (the default)
    WARD = "ward"  # ward coalition agent: the ward collation sheet (EC8B)
    LGA = "lga"  # local government coalition agent: the LGA collation sheet (EC8C)


AGENT_TYPES = tuple(t.value for t in AgentType)


# Situation-room operators. Every require_staff screen (agents, review,
# setup, results) is limited to these; legal is deliberately not one.
STAFF_ROLES = (UserRole.COORDINATOR, UserRole.ADMIN, UserRole.SUPER_ADMIN)
ADMIN_ROLES = (UserRole.ADMIN, UserRole.SUPER_ADMIN)
# Accounts that sign in with email + password + MFA.
ACCOUNT_ROLES = (*STAFF_ROLES, UserRole.LEGAL, UserRole.EXECUTIVE)
# An executive's area (spec 8.24).
# A whole state, a race's own area (Senate district, House of Reps or State
# House of Assembly constituency), an LGA or a ward (spec 8.24).
EXEC_AREA_LEVELS = ("state", "senatorial_district", "federal_constituency", "state_constituency", "lga", "ward")


class User(TimestampMixin, Base):
    """Every account: agents (phone + PIN) and staff (email + password + MFA)."""

    __tablename__ = "users"

    __table_args__ = (
        CheckConstraint(
            "length(trim(full_name)) > 0", name="ck_users_full_name_not_empty"
        ),
        CheckConstraint(
            "role <> 'agent' OR phone IS NOT NULL",
            name="ck_users_agent_has_phone",
        ),
        CheckConstraint(
            "role = 'agent' OR email IS NOT NULL",
            name="ck_users_staff_has_email",
        ),
        CheckConstraint(
            "email IS NULL OR email = lower(email)",
            name="ck_users_email_lowercase",
        ),
        # Coordinators have exactly one scope (an LGA or a ward); nobody else
        # has a scope.
        CheckConstraint(
            "(role = 'coordinator' AND "
            "(scope_lga_id IS NULL) <> (scope_ward_id IS NULL)) "
            "OR (role <> 'coordinator' AND scope_lga_id IS NULL "
            "AND scope_ward_id IS NULL)",
            name="ck_users_coordinator_scope",
        ),
        Index("ix_users_role", "role"),
        # Executives: no scope (everything) or election + area level + area;
        # nobody else has these. No foreign keys: a removed election or
        # area leaves the executive seeing nothing, never everything.
        CheckConstraint(
            "exec_area_level IS NULL OR exec_area_level IN ('state', 'senatorial_district', "
            "'federal_constituency', 'state_constituency', 'lga', 'ward')",
            name="ck_users_exec_area_level",
        ),
        CheckConstraint(
            "(role = 'executive' AND ("
            "(exec_election_id IS NULL AND exec_area_level IS NULL AND exec_area_id IS NULL) OR "
            "(exec_election_id IS NOT NULL AND exec_area_level IS NOT NULL AND exec_area_id IS NOT NULL))) "
            "OR (role <> 'executive' AND exec_election_id IS NULL AND exec_area_level IS NULL "
            "AND exec_area_id IS NULL)",
            name="ck_users_executive_scope",
        ),
        CheckConstraint(
            "agent_type IN ('polling_unit', 'ward', 'lga')", name="ck_users_agent_type"
        ),
        # Only an agent can be a coalition agent; staff stay polling_unit.
        CheckConstraint(
            "role = 'agent' OR agent_type = 'polling_unit'", name="ck_users_agent_type_role"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    role: Mapped[UserRole] = mapped_column(
        _enum(UserRole, "user_role_enum"), nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Agents only: polling_unit (EC8A), ward (EC8B) or lga (EC8C). Every
    # existing agent is polling_unit (server default), so older code that
    # never names it keeps working.
    agent_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default=AgentType.POLLING_UNIT.value,
        server_default=AgentType.POLLING_UNIT.value,
    )
    # E.164, e.g. "+2348031234567".
    phone: Mapped[str | None] = mapped_column(
        String(20), unique=True, nullable=True
    )
    email: Mapped[str | None] = mapped_column(
        String(254), unique=True, nullable=True
    )

    # Agents: a 6-digit PIN the system generates (an admin issues it), stored
    # only as a hash. pin_set_at: when the current PIN was issued (null for a
    # PIN set before this was recorded).
    pin_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    pin_set_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Agents: a caller recorded "Wrong number" (app/services/calls.py). Shown
    # as "Phone may be wrong" until the number is changed or a call reaches them.
    phone_suspect_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Staff: the password is a temporary one the system generated (new
    # account or a reset). At the next sign-in the person must set their own
    # before the authenticator step (app.services.auth.staff_set_password).
    password_must_change: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    mfa_enabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Last TOTP time-step accepted, so a code cannot be replayed.
    mfa_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)

    scope_lga_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lgas.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    scope_ward_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wards.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    exec_election_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    exec_area_level: Mapped[str | None] = mapped_column(String(30), nullable=True)
    exec_area_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    phone_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # failed_attempts / locked_until count wrong attempts from a device that
    # has signed in to this account before (its device cookie). These count
    # every other device, so a stranger's guesses never lock the owner out;
    # each lock lasts longer than the last (app.services.auth.STRANGER_LOCKS).
    stranger_failed_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    stranger_locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stranger_lock_level: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES

    @property
    def is_legal(self) -> bool:
        return self.role == UserRole.LEGAL

    @property
    def is_executive(self) -> bool:
        return self.role == UserRole.EXECUTIVE

    @property
    def sees_whole_state(self) -> bool:
        """Admins and the legal team have no LGA or ward limit."""
        return self.role in (*ADMIN_ROLES, UserRole.LEGAL)


class AuthSession(Base):
    """Server-side session. Only the SHA-256 of the cookie token is stored."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    # Staff password accepted, MFA code still needed. Grants no access.
    is_mfa_pending: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)

    user: Mapped["User"] = relationship()


class OneTimeCodePurpose(str, Enum):
    SET_PIN = "set_pin"


class OneTimeCode(Base):
    """SMS code for an agent's first login or a forgotten PIN. No longer used:
    admins issue agent PINs (app/services/pins.py). The table is kept."""

    __tablename__ = "one_time_codes"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purpose: Mapped[OneTimeCodePurpose] = mapped_column(
        _enum(OneTimeCodePurpose, "one_time_code_purpose_enum"),
        nullable=False,
    )
    code_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
