"""Removing agents in bulk (for clearing dummy agents before the real list).

Only users with role = 'agent' are ever touched; staff never are, whatever
their agent_type column says. An agent with history (anything that points at
them or at their assignments other than their own assignments, sign-in
sessions and one-time codes) is never deleted: it is skipped and listed, and
can be deactivated instead with the existing deactivate_agent service.

What points at an agent is read from the database's own foreign keys, so a
table added later is covered without changing this file. Nothing here
switches off a trigger or needs the table owner: it only deletes rows the app
role may delete (assignments, sessions, codes, users), in one transaction,
with one audit entry under the named super admin.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.auth import User, UserRole
from app.models.collation import CoalitionAssignment
from app.services import audit
from app.services.agents import deactivate_agent

# The rows that belong to the agent and go with them.
OWNED = {("agent_assignments", "agent_id"), ("coalition_assignments", "agent_id"),
         ("auth_sessions", "user_id"), ("one_time_codes", "user_id")}
ASSIGNMENT_TABLES = ("agent_assignments", "coalition_assignments")


class AgentRemovalError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class Skipped:
    id: uuid.UUID
    full_name: str
    phone_last4: str
    is_active: bool
    history: dict[str, int]  # "table.column" -> rows
    released: bool = False  # the phone is already a released placeholder


@dataclass
class RemovalPlan:
    agents: int
    removable: list[uuid.UUID]
    skipped: list[Skipped]
    pu_assignments: int
    coalition_assignments: int
    sessions: int
    codes: int
    staff: dict[str, int] = field(default_factory=dict)


@dataclass
class RemovalDone:
    plan: RemovalPlan
    deleted_agents: int
    deleted_pu_assignments: int
    deleted_coalition_assignments: int
    deleted_sessions: int
    deleted_codes: int
    deactivated: list[uuid.UUID] = field(default_factory=list)
    released: list[dict[str, str]] = field(default_factory=list)


def _foreign_keys(db: Session, target: str) -> list[tuple[str, str]]:
    """Single-column foreign keys in public that point at ``target``."""
    rows = db.execute(text("""
        SELECT cl.relname, a.attname
        FROM pg_constraint con
        JOIN pg_class cl ON cl.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
        WHERE con.contype = 'f' AND n.nspname = 'public' AND array_length(con.conkey, 1) = 1
          AND con.confrelid = to_regclass(:target)
        ORDER BY 1, 2"""), {"target": f"public.{target}"}).all()
    return [(r[0], r[1]) for r in rows]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _history(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    found: dict[uuid.UUID, dict[str, int]] = {}
    if not ids:
        return found

    def add(rows, label: str) -> None:
        for agent_id, n in rows:
            found.setdefault(agent_id, {})[label] = int(n)

    for table, column in _foreign_keys(db, "users"):
        if (table, column) in OWNED:
            continue
        add(db.execute(text(f"SELECT x.{_q(column)}, count(*) FROM {_q(table)} x "
                            f"WHERE x.{_q(column)} = ANY(:ids) GROUP BY 1"), {"ids": ids}).all(),
            f"{table}.{column}")
    for parent in ASSIGNMENT_TABLES:
        for table, column in _foreign_keys(db, parent):
            # A row in the same table counts only when it is another agent's
            # (an agent's own copied rows go with them).
            other = " AND x.agent_id <> a.agent_id" if table == parent else ""
            add(db.execute(text(f"SELECT a.agent_id, count(*) FROM {_q(table)} x "
                                f"JOIN {_q(parent)} a ON a.id = x.{_q(column)} "
                                f"WHERE a.agent_id = ANY(:ids){other} GROUP BY 1"), {"ids": ids}).all(),
                f"{table}.{column}")
    return found


def _count(db: Session, sql: str, ids: list[uuid.UUID]) -> int:
    return int(db.scalar(text(sql), {"ids": ids}) or 0) if ids else 0


def plan(db: Session) -> RemovalPlan:
    """Lock every agent row (so nothing new can point at them until the
    transaction ends) and work out who can go. Writes nothing."""
    busy = db.scalar(text("SELECT count(*) FROM agent_list_uploads WHERE status = 'confirming'"))
    if busy:
        raise AgentRemovalError("An agent list is being confirmed right now. Wait for it to finish.")
    agents = db.scalars(select(User).where(User.role == UserRole.AGENT).order_by(User.id).with_for_update()).all()
    ids = [a.id for a in agents]
    history = _history(db, ids)
    removable = [a.id for a in agents if a.id not in history]
    skipped = [Skipped(a.id, a.full_name, "" if is_released(a.phone) else (a.phone or "")[-4:], a.is_active,
                       history[a.id], is_released(a.phone))
               for a in agents if a.id in history]
    staff = dict(db.execute(text("SELECT role::text, count(*) FROM users WHERE role <> 'agent' GROUP BY 1")).all())
    return RemovalPlan(
        agents=len(agents), removable=removable, skipped=skipped,
        pu_assignments=_count(db, "SELECT count(*) FROM agent_assignments WHERE agent_id = ANY(:ids)", removable),
        coalition_assignments=_count(db, "SELECT count(*) FROM coalition_assignments WHERE agent_id = ANY(:ids)",
                                     removable),
        sessions=_count(db, "SELECT count(*) FROM auth_sessions WHERE user_id = ANY(:ids)", removable),
        codes=_count(db, "SELECT count(*) FROM one_time_codes WHERE user_id = ANY(:ids)", removable),
        staff={k: int(v) for k, v in staff.items()},
    )


def find_actor(db: Session, email: str) -> User:
    actor = db.scalar(select(User).where(User.email == email.strip().lower()))
    if actor is None or actor.role != UserRole.SUPER_ADMIN or not actor.is_active:
        raise AgentRemovalError(f"{email} is not an active super admin.")
    return actor


def _delete(db: Session, sql: str, ids: list[uuid.UUID]) -> int:
    return db.execute(text(sql), {"ids": ids}).rowcount if ids else 0


RELEASED_PREFIX = "released:"


def released_phone(db: Session, agent_id: uuid.UUID) -> str:
    """A placeholder for a kept agent's phone: 20 characters at most, unique,
    with letters (so never a Nigerian number: normalize_phone refuses it, and
    sign-in looks agents up by the normalised number, so it never signs in)."""
    # The agent's own id first, then random ones (11 hex characters each).
    for tail in [agent_id.hex[:11]] + [uuid.uuid4().hex[:11] for _ in range(10)]:
        candidate = RELEASED_PREFIX + tail
        if not db.scalar(select(User.id).where(User.phone == candidate)):
            return candidate
    raise AgentRemovalError("Could not make a unique released number; nothing was changed.")


def is_released(phone: str | None) -> bool:
    return bool(phone and phone.startswith(RELEASED_PREFIX))


def remove(db: Session, actor: User, *, deactivate_skipped: bool = False, release_phones: bool = False,
           ip: str | None = None) -> RemovalDone:
    """Delete every agent without history (and their assignments, sessions and
    codes); optionally deactivate the skipped ones with deactivate_agent and
    release their phone numbers (a placeholder takes the number's place, so
    the number can be given to a new agent; the history stays on the old
    account). One transaction: the caller commits, or rolls back on any error."""
    if release_phones and not deactivate_skipped:
        raise AgentRemovalError("--release-phones needs --deactivate-skipped: a released account must be inactive.")
    p = plan(db)
    ids = p.removable
    sessions = _delete(db, "DELETE FROM auth_sessions WHERE user_id = ANY(:ids)", ids)
    codes = _delete(db, "DELETE FROM one_time_codes WHERE user_id = ANY(:ids)", ids)
    # PIN text messages are delivery records of the account, not election history.
    _delete(db, "DELETE FROM sms_messages WHERE agent_id = ANY(:ids)", ids)
    coalition_rows = _delete(db, "DELETE FROM coalition_assignments WHERE agent_id = ANY(:ids)", ids)
    # Copies point at the rows they came from (copied_from_id, RESTRICT):
    # delete the newest generation first, until none is left.
    pu_rows = 0
    while ids:
        n = _delete(db, "DELETE FROM agent_assignments a WHERE a.agent_id = ANY(:ids) AND NOT EXISTS "
                        "(SELECT 1 FROM agent_assignments c WHERE c.copied_from_id = a.id)", ids)
        if not n:
            break
        pu_rows += n
    left = _count(db, "SELECT count(*) FROM agent_assignments WHERE agent_id = ANY(:ids)", ids)
    if left:
        raise AgentRemovalError(f"{left} polling-unit assignments could not be removed; nothing was changed.")
    deleted = _delete(db, "DELETE FROM users WHERE role = 'agent' AND id = ANY(:ids)", ids)
    if deleted != len(ids):
        raise AgentRemovalError(f"Expected to remove {len(ids)} agents but removed {deleted}; nothing was changed.")
    deactivated: list[uuid.UUID] = []
    if deactivate_skipped:
        from app.services import coalition

        for s in p.skipped:
            agent = db.get(User, s.id)
            was_active = agent.is_active
            deactivate_agent(db, agent, actor_id=actor.id, ip=ip)
            for a in db.scalars(select(CoalitionAssignment).where(CoalitionAssignment.agent_id == agent.id,
                                                                   CoalitionAssignment.ended_at.is_(None))):
                coalition._end(db, a, actor.id, ip, "agent deactivated")
            if was_active:
                audit.record(db, "agent.update", actor_id=actor.id, entity_type="user", entity_id=agent.id,
                             details={"is_active": False}, ip=ip)
                deactivated.append(agent.id)
    released: list[dict[str, str]] = []
    if release_phones:
        for s in p.skipped:
            agent = db.get(User, s.id)
            if not agent.phone or is_released(agent.phone):
                continue
            last4 = agent.phone[-4:]
            agent.phone = released_phone(db, agent.id)
            agent.phone_verified_at = None
            db.flush()
            released.append({"id": str(agent.id), "last4": last4})
    details: dict[str, Any] = {
        "agents_removed": deleted, "pu_assignments_removed": pu_rows,
        "coalition_assignments_removed": coalition_rows, "sessions_removed": sessions, "codes_removed": codes,
        "skipped_with_history": [str(s.id) for s in p.skipped],
        "deactivated": [str(i) for i in deactivated],
        "phones_released": len(released),
        "released": released,  # the old number's last four digits only
        "removed_ids": [str(i) for i in ids],
    }
    audit.record(db, "agents.removed", actor_id=actor.id, entity_type="users", details=details, ip=ip)
    db.flush()
    return RemovalDone(p, deleted, pu_rows, coalition_rows, sessions, codes, deactivated, released)
