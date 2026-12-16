import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import Select, String, and_, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.api.deps import client_ip, get_db, not_found, require_admin, require_staff
from app.api.v1.geography import PollingUnitRow, resolve_day, resolve_election
from app.api.v1.sms import SmsMessageOut, sms_message_out
from app.api.v1.schemas import AgentOut, AgentRef, AliasOut, AssignmentOut, CallOut, ElectionChipOut, Page, PollingUnitRef
from app.core.security import normalize_phone, pu_code_search_term
from app.models.agents import AgentAssignment
from app.models.auth import User, UserRole
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, State, Ward
from app.services import agents as agent_service
from app.services import audit, scope
from app.services import calls as call_service
from app.services import checkins as checkin_service
from app.services import auth as auth_service
from app.services import pins as pin_service
from app.services import voice_match
from app.services.auth import revoke_all_sessions

router = APIRouter(tags=["Agents and assignments"])


# --- Agents ----------------------------------------------------------------

class AgentCreateIn(BaseModel):
    full_name: str
    phone: str
    pu_code: str | None = None
    replace: bool = False
    # The elections (of one day) to cover at the PU (default: the current one).
    election_ids: list[uuid.UUID] | None = Field(None, max_length=5)
    # polling_unit (default), ward or lga. A coalition agent gets a ward or
    # LGA code ("31-12-02" / "31-12", text) for an election day (default:
    # the room's day) instead of a polling unit.
    agent_type: Literal["polling_unit", "ward", "lga"] = "polling_unit"
    area_code: str | None = Field(None, max_length=20)
    election_day_id: uuid.UUID | None = None


class AgentUpdateIn(BaseModel):
    full_name: str | None = None
    phone: str | None = None
    is_active: bool | None = None


_LOAD_ASSIGNMENT_PU = joinedload(AgentAssignment.polling_unit).joinedload(
    PollingUnit.ward
).joinedload(Ward.lga)
_LOAD_PU_AREA = joinedload(PollingUnit.ward).joinedload(Ward.lga)


def _page_rows(db: Session, page: list, model, extra: list, assignment_options) -> list[tuple]:
    """Load only the page's rows, from (id, assignment id) pairs already in
    order. Eager-loading before the limit made the database sort every row in
    scope (116,844 unassigned polling units at national size: 2.6 s)."""
    ids = [first for first, _ in page]
    asg_ids = [a for _, a in page if a is not None]
    objs = {o.id: o for o in db.scalars(select(model).where(model.id.in_(ids)).options(*extra))} if ids else {}
    asgs = ({a.id: a for a in db.scalars(select(AgentAssignment).where(AgentAssignment.id.in_(asg_ids))
                                         .options(*assignment_options))} if asg_ids else {})
    return [(objs[first], asgs.get(a)) for first, a in page]


def _agent_query(user: User, election: Election | None) -> Select:
    """Agents with their assignment on the election's list, limited to the
    user's scope.

    Coordinators only see agents with a PU in their area for that election.
    """
    stmt = (
        select(User, AgentAssignment)
        .outerjoin(
            AgentAssignment,
            and_(
                AgentAssignment.agent_id == User.id,
                AgentAssignment.ended_at.is_(None),
                agent_service.list_clause(election),
            ),
        )
        .outerjoin(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
        .outerjoin(Ward, Ward.id == PollingUnit.ward_id)
        .outerjoin(LGA, LGA.id == Ward.lga_id)
        .outerjoin(State, State.id == LGA.state_id)
        .where(User.role == UserRole.AGENT)
    )
    if not user.is_admin:
        stmt = stmt.where(
            AgentAssignment.id.is_not(None), scope.polling_unit_clause(user)
        )
    return stmt


def _day_query(user: User, day_id: uuid.UUID | None) -> Select:
    """Agents on any of the day's lists (one row each: their first
    election's assignment), limited to the user's scope."""
    first = (select(func.min(cast(AgentAssignment.id, String)).label("id"))
             .where(AgentAssignment.ended_at.is_(None), agent_service.day_clause(day_id))
             .group_by(AgentAssignment.agent_id).subquery())
    stmt = (
        select(User, AgentAssignment)
        .join(AgentAssignment, AgentAssignment.agent_id == User.id)
        .join(first, first.c.id == cast(AgentAssignment.id, String))
        .join(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .where(User.role == UserRole.AGENT)
    )
    if not user.is_admin:
        stmt = stmt.where(scope.polling_unit_clause(user))
    return stmt


def _coalition_scope(user: User):
    """A coalition assignment (joined with LGA and, outer, Ward) in a coordinator's area."""
    if user.scope_ward_id is not None:
        return Ward.id == user.scope_ward_id
    if user.scope_lga_id is not None:
        return LGA.id == user.scope_lga_id
    return scope.ward_clause(user)


def _get_agent_in_scope(
    db: Session, user: User, agent_id: uuid.UUID, election_id: uuid.UUID | None = None,
) -> tuple[User, AgentAssignment | None]:
    """The agent with their assignment on the election's list (default: the
    current election). A coordinator reaches an agent who has a polling unit
    in their area on any list."""
    election = resolve_election(db, election_id)
    if not user.is_admin:
        held = db.scalar(
            select(AgentAssignment.id)
            .join(PollingUnit, PollingUnit.id == AgentAssignment.polling_unit_id)
            .join(Ward, Ward.id == PollingUnit.ward_id)
            .where(AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None),
                   scope.polling_unit_clause(user))
            .limit(1)
        )
        if held is None:
            # A ward or LGA coalition agent in their area (voice calling, spec 8.22).
            from app.models.collation import CoalitionAssignment

            held = db.scalar(
                select(CoalitionAssignment.id)
                .join(LGA, LGA.id == CoalitionAssignment.lga_id)
                .outerjoin(Ward, Ward.id == CoalitionAssignment.ward_id)
                .where(CoalitionAssignment.agent_id == agent_id, CoalitionAssignment.ended_at.is_(None),
                       _coalition_scope(user))
                .limit(1)
            )
        if held is None:
            raise not_found("Agent not found.")
    agent = db.scalar(select(User).where(User.id == agent_id, User.role == UserRole.AGENT))
    if agent is None:
        raise not_found("Agent not found.")
    assignment = db.scalar(
        select(AgentAssignment)
        .where(AgentAssignment.agent_id == agent_id, AgentAssignment.ended_at.is_(None),
               agent_service.list_clause(election))
        .options(_LOAD_ASSIGNMENT_PU)
    )
    return agent, assignment


def aliases_of(db: Session, agent_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[AliasOut]]:
    """Each agent's other names (spec 8.22), oldest first. Staff screens only."""
    from app.models.aliases import AgentAlias

    out: dict[uuid.UUID, list[AliasOut]] = {}
    if not agent_ids:
        return out
    for a in db.scalars(select(AgentAlias).where(AgentAlias.agent_id.in_(agent_ids))
                        .order_by(AgentAlias.created_at, AgentAlias.id)):
        out.setdefault(a.agent_id, []).append(AliasOut(id=a.id, alias=a.alias, created_at=a.created_at))
    return out


def election_chips(db: Session, rows: list[tuple[User, AgentAssignment | None]]) -> dict[uuid.UUID, list[ElectionChipOut]]:
    """Agent id -> every election they cover at their polling unit on that
    assignment's day, in the day's order (one query for a page)."""
    from app.services.election_days import ordered, short_label
    from app.services.elections import election_type_key

    wanted = {(a.agent_id, a.election_day_id, a.polling_unit_id) for _, a in rows
              if a is not None and a.election_day_id is not None and a.election_id is not None}
    if not wanted:
        return {}
    held: dict[uuid.UUID, list[Election]] = {}
    for agent_id, day_id, pu_id, election in db.execute(
            select(AgentAssignment.agent_id, AgentAssignment.election_day_id, AgentAssignment.polling_unit_id,
                   Election)
            .join(Election, Election.id == AgentAssignment.election_id)
            .where(AgentAssignment.agent_id.in_({w[0] for w in wanted}), AgentAssignment.ended_at.is_(None),
                   AgentAssignment.election_id.is_not(None), Election.archived_at.is_(None))):
        if (agent_id, day_id, pu_id) in wanted:
            held.setdefault(agent_id, []).append(election)
    return {aid: [ElectionChipOut(id=e.id, type=election_type_key(e), short_label=short_label(e))
                  for e in ordered(es)] for aid, es in held.items()}


def _agent_out(db: Session, agent: User, assignment: AgentAssignment | None) -> AgentOut:
    """One agent with their last call and their elections."""
    return AgentOut.of(agent, assignment, call_service.last_calls(db, [agent.id]).get(agent.id),
                       election_chips(db, [(agent, assignment)]).get(agent.id))


def _within(raw: list[str]) -> dict[str, uuid.UUID]:
    """``level:id`` filters (the Agents screen's area: lga, ward, state
    constituency...)."""
    from app.services.results_national import AREA_COLUMN

    out: dict[str, uuid.UUID] = {}
    for item in raw:
        level, _, value = item.partition(":")
        if level not in AREA_COLUMN or level == "polling_unit":
            raise HTTPException(422, f"{level!r} is not an area level.")
        try:
            out[level] = uuid.UUID(value)
        except ValueError:
            raise HTTPException(422, f"{value!r} is not an area id.") from None
    return out


def _fail(exc: agent_service.AgentError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


@router.get("/agents", response_model=Page[AgentOut])
def list_agents(
    lga_id: uuid.UUID | None = None,
    ward_id: uuid.UUID | None = None,
    assigned: bool | None = None,
    active: bool | None = True,
    q: str | None = Query(None, max_length=100),
    call: Literal["not_reached_2h", "never_called", "wrong_number"] | None = Query(
        None, description="Follow-up: no Reached call in 2 hours, never called, or phone may be wrong."),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    election: uuid.UUID | None = Query(None, description="Election whose agent list to use (default: the current election)."),
    within: list[str] = Query([], description="Area filters, level:id (lga, ward, state_constituency, ...)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    from app.services.results_national import AREA_COLUMN

    chosen = resolve_election(db, election)
    stmt = _agent_query(user, chosen)
    for level, area_id in _within(within).items():
        stmt = stmt.where(AREA_COLUMN[level] == area_id)
    if call is not None:
        stmt = stmt.where(call_service.filter_clause(call))
    if lga_id is not None:
        stmt = stmt.where(Ward.lga_id == lga_id)
    if ward_id is not None:
        stmt = stmt.where(Ward.id == ward_id)
    if assigned is True:
        stmt = stmt.where(AgentAssignment.id.is_not(None))
    elif assigned is False:
        stmt = stmt.where(AgentAssignment.id.is_(None))
    if active is not None:
        stmt = stmt.where(User.is_active.is_(active))
    if q:
        term = f"%{q.strip()}%"
        code_term = f"%{pu_code_search_term(q)}%"
        stmt = stmt.where(
            or_(
                User.full_name.ilike(term),
                User.phone.ilike(term),
                PollingUnit.full_code.ilike(code_term),
            )
        )
    total = db.scalar(
        select(func.count()).select_from(
            stmt.with_only_columns(User.id).order_by(None).subquery()
        )
    )
    page = db.execute(
        stmt.with_only_columns(User.id, AgentAssignment.id)
        .order_by(User.full_name, User.id)
        .limit(limit)
        .offset(offset)
    ).all()
    rows = _page_rows(db, page, User, [], [_LOAD_ASSIGNMENT_PU])
    last = call_service.last_calls(db, [u.id for u, _ in rows])
    chips = election_chips(db, rows)
    came = checkin_service.arrivals(db, chosen, [u.id for u, _ in rows]) if chosen is not None else {}
    names = aliases_of(db, [u.id for u, _ in rows])
    items = [AgentOut.of(u, a, last.get(u.id), chips.get(u.id), came.get(u.id)) for u, a in rows]
    for item in items:
        item.aliases = names.get(item.id, [])
    return Page[AgentOut](total=total or 0, items=items)


class FoundAgentOut(BaseModel):
    agent: AgentOut
    # Why it matched: name, pu_name, pu_code or phone (last digits).
    matched: str


QUICK_FIND_LIMIT = 8


@router.get("/agents/find", response_model=list[FoundAgentOut])
def find_agents(
    q: str = Query(..., min_length=2, max_length=100),
    election: uuid.UUID | None = Query(None, description="Election whose agent list to use (default: every election of the room's day)."),
    day: uuid.UUID | None = Query(None, description="With no election: the election day whose lists to search (default: the day in progress, else the current day)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Quick find for calling: active agents in scope by name, PU name, PU
    code, or the last digits of the phone (3-4 digits). Legal: refused."""
    text = " ".join(q.split())
    digits = "".join(ch for ch in text if ch.isdigit())
    conditions = []
    term = f"%{text}%"
    conditions.append(("name", User.full_name.ilike(term)))
    conditions.append(("pu_name", PollingUnit.name.ilike(term)))
    if "-" in text or (digits and len(digits) >= 5):
        conditions.append(("pu_code", PollingUnit.full_code.ilike(f"%{pu_code_search_term(text)}%")))
    if digits and len(digits) in (3, 4) and digits == text:
        conditions.append(("phone", User.phone.like(f"%{digits}")))
    if election is not None:
        stmt = _agent_query(user, resolve_election(db, election))
    else:
        stmt = _day_query(user, resolve_day(db, day))
    stmt = (
        stmt.where(User.is_active.is_(True), or_(*(c for _, c in conditions)))
        .options(_LOAD_ASSIGNMENT_PU)
        .order_by(User.full_name, User.id)
        .limit(QUICK_FIND_LIMIT)
    )
    rows = db.execute(stmt).all()
    last = call_service.last_calls(db, [u.id for u, _ in rows])
    chips = election_chips(db, rows)
    lowered = text.lower()
    out = []
    for u, a in rows:
        pu = a.polling_unit if a else None
        if lowered in u.full_name.lower():
            why = "name"
        elif pu is not None and lowered in pu.name.lower():
            why = "pu_name"
        elif digits and u.phone and u.phone.endswith(digits) and digits == text:
            why = "phone"
        else:
            why = "pu_code"
        out.append(FoundAgentOut(agent=AgentOut.of(u, a, last.get(u.id), chips.get(u.id)), matched=why))
    return out


class VoiceMatchOut(BaseModel):
    """One agent to call. Never the full number: the last 4 digits only (the
    number to dial comes back only when the call is started and logged)."""
    agent_id: uuid.UUID
    full_name: str
    agent_type: str
    # "31-12-02-006 · GARKAWA PRI. SCH." or "Ward agent · GARKAWA CENTRAL · Mikang".
    where: str
    phone_last4: str | None
    phone_may_be_wrong: bool
    last_call: CallOut | None
    # 0-100; the room dials on its own only when one match is well above the next.
    score: int
    # In the area on screen (near=).
    in_area: bool
    # What matched: name, alias, pu_code, pu_name or ward.
    matched: str
    # The other name that matched (matched = alias).
    alias: str | None = None


_NEAR_LEVELS = ("polling_unit", "ward", "lga")


def _near(value: str | None) -> voice_match.Near | None:
    if not value:
        return None
    level, _, ident = value.partition(":")
    if level not in _NEAR_LEVELS or not ident.strip():
        raise HTTPException(422,
                            "near must be polling_unit:<id or code>, ward:<id> or lga:<id>.")
    return voice_match.Near(level, ident.strip())


def _voice_candidates(db: Session, user: User, election: uuid.UUID | None,
                      day: uuid.UUID | None) -> list[voice_match.Candidate]:
    """Every active agent on the day's lists (or the chosen election's) in the
    caller's scope, polling-unit agents and ward agents, with their other names."""
    from app.models.aliases import AgentAlias
    from app.models.collation import CoalitionAssignment

    chosen = resolve_election(db, election) if election is not None else None
    stmt = _agent_query(user, chosen).where(AgentAssignment.id.is_not(None)) if chosen is not None \
        else _day_query(user, resolve_day(db, day))
    cols = (User.id, User.full_name, PollingUnit.id, PollingUnit.full_code, PollingUnit.name, Ward.id, Ward.lga_id)
    out: list[voice_match.Candidate] = []
    seen: set[uuid.UUID] = set()
    for aid, name, pu_id, code, pu_name, ward_id, lga_id in db.execute(
        stmt.where(User.is_active.is_(True)).with_only_columns(*cols).order_by(None)
    ).all():
        if aid in seen:
            continue
        seen.add(aid)
        out.append(voice_match.Candidate(aid, name, "polling_unit", pu_id, code, pu_name, ward_id, None, lga_id))
    day_id = chosen.election_day_id if chosen is not None and chosen.election_day_id else resolve_day(db, day)
    wstmt = (
        select(User.id, User.full_name, Ward.id, Ward.name, LGA.id)
        .join(CoalitionAssignment, CoalitionAssignment.agent_id == User.id)
        .join(Ward, Ward.id == CoalitionAssignment.ward_id)
        .join(LGA, LGA.id == Ward.lga_id)
        .where(User.role == UserRole.AGENT, User.is_active.is_(True), CoalitionAssignment.level == "ward",
               CoalitionAssignment.ended_at.is_(None), scope.ward_clause(user))
    )
    if day_id is not None:
        wstmt = wstmt.where(CoalitionAssignment.election_day_id == day_id)
    for aid, name, ward_id, ward_name, lga_id in db.execute(wstmt).all():
        if aid in seen:
            continue
        seen.add(aid)
        out.append(voice_match.Candidate(aid, name, "ward", ward_id=ward_id, ward_name=ward_name, lga_id=lga_id))
    if out:
        by_id = {c.agent_id: c for c in out}
        for aid, alias in db.execute(select(AgentAlias.agent_id, AgentAlias.alias)).all():
            c = by_id.get(aid)
            if c is not None:
                c.aliases.append(alias)
    return out


def _last4(phone: str | None) -> str | None:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return digits[-4:] if len(digits) >= 4 else None


@router.get("/agents/voice-find", response_model=list[VoiceMatchOut])
def voice_find(
    q: list[str] = Query(..., description="What was heard: up to 5 alternatives, best first (repeat q=)."),
    kind: Literal["agent", "polling_unit", "ward"] | None = Query(
        None, description="Older clients: what the words are about. The words themselves may say it."),
    near: str | None = Query(None, max_length=80, description="The area on screen: polling_unit:<id or code>, "
                             "ward:<id> or lga:<id>. Matches there rank first."),
    election: uuid.UUID | None = Query(None, description="Election whose agent list to use (default: the day's lists)."),
    day: uuid.UUID | None = Query(None, description="With no election: the election day (default: the day in progress)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Voice and typed calling (spec 8.22): "call <name>", "call polling unit
    <code or name>" (a code may be spoken digit by digit or as words), "call
    ward agent <ward>". Agents on the day's lists in the caller's scope,
    ranked by a loose match on names, other names and places; the best 3 at
    or above the floor, each with the last 4 digits of the number only.
    Legal team and executives: refused."""
    said = [s for s in (" ".join(x.split()) for x in q) if s]
    if not said or len(q) > 5 or any(len(s) > 100 for s in said):
        raise HTTPException(422, "Send 1 to 5 alternatives of at most 100 characters.")
    where_near = _near(near)
    queries = [p for p in (voice_match.parse(s, kind) for s in said) if p is not None]
    if not queries:
        return []
    found = voice_match.rank(_voice_candidates(db, user, election, day), queries, where_near)
    if not found:
        return []
    ids = [m.candidate.agent_id for m in found]
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))}
    last = call_service.last_calls(db, ids)
    lgas = {lga.id: lga.name for lga in db.scalars(
        select(LGA).where(LGA.id.in_([m.candidate.lga_id for m in found if m.candidate.kind == "ward"])))}
    out: list[VoiceMatchOut] = []
    for m in found:
        c, u = m.candidate, users[m.candidate.agent_id]
        where = (f"Ward agent · {c.ward_name} · {lgas.get(c.lga_id, '')}".rstrip(" ·") if c.kind == "ward"
                 else f"{c.pu_code} · {c.pu_name}")
        lc = last.get(u.id)
        out.append(VoiceMatchOut(
            agent_id=u.id, full_name=u.full_name, agent_type=u.agent_type or "polling_unit", where=where,
            phone_last4=_last4(u.phone), phone_may_be_wrong=u.phone_suspect_since is not None,
            last_call=CallOut.of(lc) if lc else None, score=m.score, in_area=m.in_area,
            matched=m.matched, alias=m.alias,
        ))
    return out


# --- Other names (spec 8.22) ---------------------------------------------------

class AliasIn(BaseModel):
    alias: str = Field(min_length=1, max_length=200)


def _alias_text(raw: str) -> str:
    text = " ".join(raw.split())
    if not 1 <= len(text) <= 80:
        raise HTTPException(422, "Another name is 1 to 80 characters.")
    return text


@router.get("/agents/{agent_id}/aliases", response_model=list[AliasOut])
def list_aliases(agent_id: uuid.UUID, user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """The agent's other names (staff in scope). Never on the live site or to executives."""
    from app.models.aliases import AgentAlias

    agent, _ = _get_agent_in_scope(db, user, agent_id)
    rows = db.scalars(select(AgentAlias).where(AgentAlias.agent_id == agent.id).order_by(AgentAlias.created_at))
    return [AliasOut(id=a.id, alias=a.alias, created_at=a.created_at) for a in rows]


@router.post("/agents/{agent_id}/aliases", response_model=AliasOut, status_code=status.HTTP_201_CREATED)
def add_alias(agent_id: uuid.UUID, body: AliasIn, request: Request, response: Response,
              user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Save another name for an agent (admins, super admins, coordinators in
    their area). Audited agent.alias_added. The same name again (any letter
    case) returns the saved one (200) and is not saved twice."""
    from app.models.aliases import AgentAlias

    agent, _ = _get_agent_in_scope(db, user, agent_id)
    text = _alias_text(body.alias)
    # One at a time per agent, so two taps never race past the check.
    db.execute(select(User.id).where(User.id == agent.id).with_for_update())
    same = db.scalar(select(AgentAlias).where(AgentAlias.agent_id == agent.id,
                                              func.lower(AgentAlias.alias) == text.lower()))
    if same is not None:
        db.rollback()
        response.status_code = status.HTTP_200_OK
        return AliasOut(id=same.id, alias=same.alias, created_at=same.created_at)
    row = AgentAlias(id=uuid.uuid4(), agent_id=agent.id, alias=text, created_by_id=user.id)
    db.add(row)
    db.flush()
    audit.record(db, "agent.alias_added", actor_id=user.id, entity_type="user", entity_id=agent.id,
                 details={"alias_id": str(row.id), "alias": text}, ip=client_ip(request))
    db.commit()
    db.refresh(row)
    return AliasOut(id=row.id, alias=row.alias, created_at=row.created_at)


@router.delete("/agents/{agent_id}/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_alias(agent_id: uuid.UUID, alias_id: uuid.UUID, request: Request,
                 user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Remove another name (admins, super admins, coordinators in their area). Audited agent.alias_removed."""
    from app.models.aliases import AgentAlias

    agent, _ = _get_agent_in_scope(db, user, agent_id)
    row = db.scalar(select(AgentAlias).where(AgentAlias.id == alias_id, AgentAlias.agent_id == agent.id))
    if row is None:
        raise not_found("Other name not found.")
    audit.record(db, "agent.alias_removed", actor_id=user.id, entity_type="user", entity_id=agent.id,
                 details={"alias_id": str(row.id), "alias": row.alias}, ip=client_ip(request))
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(
    agent_id: uuid.UUID,
    election: uuid.UUID | None = Query(None, description="Election whose agent list to use (default: the current election)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return _agent_out(db, *_get_agent_in_scope(db, user, agent_id, election))


@router.post("/agents", response_model=AgentOut, status_code=status.HTTP_201_CREATED)
def create_agent(
    body: AgentCreateIn,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ip = client_ip(request)
    if body.agent_type != "polling_unit":
        if body.pu_code:
            raise HTTPException(422, "A coalition agent gets a ward or local government code, not a polling unit.")
        if not body.area_code:
            raise HTTPException(422, "Enter the ward or local government code (e.g. 31-12-02 or 31-12).")
    elif body.area_code:
        raise HTTPException(422, "A polling-unit agent gets a polling-unit code, not a ward or local government.")
    try:
        agent = agent_service.create_agent(
            db, full_name=body.full_name, phone=body.phone,
            actor_id=user.id, ip=ip,
        )
        assignment = None
        if body.agent_type != "polling_unit":
            from app.api.v1.collation import assign_area
            from app.services import coalition

            try:
                coalition.set_type(db, agent, body.agent_type, actor_id=user.id, ip=ip)
                assign_area(db, agent, body.agent_type, body.area_code, body.election_day_id, body.replace, user, ip)
            except coalition.CoalitionError as exc:
                raise agent_service.AgentError(exc.message, exc.status_code) from None
        elif body.pu_code:
            pu = agent_service.find_pu(db, body.pu_code)
            if pu is None:
                raise agent_service.AgentError(
                    f"{body.pu_code!r} is not a known polling unit.", 422
                )
            assignment = agent_service.assign(
                db, agent, pu, elections=_elections(db, body.election_ids), actor_id=user.id,
                replace=body.replace, ip=ip,
            )
        db.commit()
    except agent_service.AgentError as exc:
        db.rollback()
        raise _fail(exc)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Someone else changed this at the same time. Try again.")
    return _agent_out(db, agent, assignment)


@router.patch("/agents/{agent_id}", response_model=AgentOut)
def update_agent(
    agent_id: uuid.UUID,
    body: AgentUpdateIn,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    agent, _ = _get_agent_in_scope(db, user, agent_id)
    ip = client_ip(request)
    changes: dict[str, object] = {}
    if body.full_name is not None:
        name = " ".join(body.full_name.split())
        if not name:
            raise HTTPException(422, "Enter the agent's name.")
        if name != agent.full_name:
            agent.full_name = changes["full_name"] = name
    if body.phone is not None:
        phone = normalize_phone(body.phone)
        if phone is None:
            raise HTTPException(422, f"{body.phone!r} is not a valid Nigerian mobile number.")
        if phone != agent.phone:
            if db.scalar(select(User.id).where(User.phone == phone)):
                raise HTTPException(409, f"{phone} is already registered.")
            agent.phone = changes["phone"] = phone
            # The PIN stays (it was given to the person); sessions end.
            revoke_all_sessions(db, agent.id)
            # A caller's "Wrong number" was about the old number.
            if call_service.clear_phone_flag_on_change(agent):
                changes["phone_flag"] = "cleared"
    if body.is_active is not None and body.is_active != agent.is_active:
        changes["is_active"] = body.is_active
        if body.is_active:
            agent.is_active = True
        else:
            agent_service.deactivate_agent(db, agent, actor_id=user.id, ip=ip)
    if changes:
        audit.record(
            db, "agent.update", actor_id=user.id, entity_type="user",
            entity_id=agent.id, details=changes, ip=ip,
        )
    db.commit()
    return _agent_out(db, *_get_agent_in_scope(db, user, agent_id))


# --- PINs -----------------------------------------------------------------
# Admins and super admins only. A PIN is in a response once, when it is made,
# and never again; responses carrying one are not stored by browsers or proxies.

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class PinIn(BaseModel):
    deliver: Literal["show", "sms"] = "show"


class PinOut(BaseModel):
    agent_id: uuid.UUID
    full_name: str
    phone: str | None
    deliver: Literal["show", "sms"]
    # The new PIN, for "show" only. It is not shown again.
    pin: str | None
    # "sms": the queued message; the room follows it at GET /sms/messages/{id}.
    sms: "SmsMessageOut | None" = None


class PinsIn(BaseModel):
    lga_id: uuid.UUID | None = None
    ward_id: uuid.UUID | None = None
    # An LGA or ward means the agents with a PU there on this day's list, and
    # the day's ward (and LGA) coalition agents there. The day chosen on the
    # screen, TEST days included (default: the room's day).
    day_id: uuid.UUID | None = None
    # With an LGA: only its LGA coalition agent (after issuing it ward by ward).
    lga_agents_only: bool = False
    agent_ids: list[uuid.UUID] | None = Field(None, max_length=pin_service.BULK_LIMIT)
    only_without_pin: bool = False
    deliver: Literal["show", "sms"] = "show"
    # "sms": the screen's batch, so its calls (one per ward) are followed together.
    batch_id: uuid.UUID | None = None


class IssuedPinOut(BaseModel):
    agent_id: uuid.UUID
    full_name: str
    phone: str | None
    pu_code: str | None
    pu_name: str | None
    ward_name: str | None
    lga_name: str | None
    # "pu" (polling-unit agent), "ward" or "lga" (coalition agent).
    level: str
    # "show" only. Never with "sms".
    pin: str | None
    sms_message_id: uuid.UUID | None = None
    # "sms": queued, or not_sent (sms_reason says why: no phone, test agent).
    sms_status: str | None = None
    sms_reason: str | None = None


class PinsOut(BaseModel):
    count: int
    items: list[IssuedPinOut]
    batch_id: uuid.UUID | None = None


def _pin_fail(exc: pin_service.PinError) -> HTTPException:
    return HTTPException(exc.status_code, exc.message)


@router.post("/agents/pins", response_model=PinsOut)
def issue_agent_pins(
    body: PinsIn,
    request: Request,
    response: Response,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """New PINs for every active agent in one LGA or ward (by current polling
    unit) or named by id: at most 1,000 per call. Shown once."""
    response.headers.update(NO_STORE)
    try:
        batch_id = body.batch_id or (uuid.uuid4() if body.deliver == "sms" else None)
        issued = pin_service.issue_pins(
            db, lga_id=body.lga_id, ward_id=body.ward_id, agent_ids=body.agent_ids,
            only_without_pin=body.only_without_pin, actor_id=user.id, ip=client_ip(request),
            day_id=resolve_day(db, body.day_id), lga_agents_only=body.lga_agents_only,
            deliver=body.deliver, batch_id=batch_id,
        )
    except pin_service.PinError as exc:
        raise _pin_fail(exc)
    return PinsOut(count=len(issued), items=[IssuedPinOut(**vars(x)) for x in issued],
                   batch_id=batch_id if body.deliver == "sms" else None)


@router.post("/agents/{agent_id}/pin", response_model=PinOut)
def issue_agent_pin(
    agent_id: uuid.UUID,
    body: PinIn,
    request: Request,
    response: Response,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """A new PIN for one agent: replaces the old one, signs the agent out
    everywhere and lifts any lock. "show" returns it once; "sms" queues it
    by SMS (it takes effect when eBulkSMS accepts the message; refused until
    an SMS provider is set up, and for test agents)."""
    response.headers.update(NO_STORE)
    agent, _ = _get_agent_in_scope(db, user, agent_id)
    try:
        issued = pin_service.issue_pin(db, agent, deliver=body.deliver, actor_id=user.id,
                                       ip=client_ip(request))
    except pin_service.PinError as exc:
        raise _pin_fail(exc)
    return PinOut(agent_id=agent.id, full_name=agent.full_name, phone=agent.phone,
                  deliver=body.deliver, pin=issued.pin,
                  sms=sms_message_out(db, issued.message) if issued.message else None)


@router.post("/agents/{agent_id}/unlock", status_code=status.HTTP_204_NO_CONTENT)
def unlock_agent(
    agent_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Lift every sign-in lock on the agent's account (audited)."""
    agent, _ = _get_agent_in_scope(db, user, agent_id)
    auth_service.unlock(db, agent, actor_id=user.id, ip=client_ip(request))
    db.commit()


@router.post("/agents/{agent_id}/sign-out-everywhere", status_code=status.HTTP_204_NO_CONTENT)
def sign_agent_out(
    agent_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    agent, _ = _get_agent_in_scope(db, user, agent_id)
    revoke_all_sessions(db, agent.id)
    audit.record(
        db, "agent.sign_out_everywhere", actor_id=user.id, entity_type="user",
        entity_id=agent.id, ip=client_ip(request),
    )
    db.commit()


# --- Assignments -----------------------------------------------------------

class AssignIn(BaseModel):
    agent_id: uuid.UUID
    pu_code: str
    # Take the PU's election(s) from the agent who has them now.
    replace: bool = False
    # The elections (of one day) to cover at the PU (default: the current one).
    election_ids: list[uuid.UUID] | None = Field(None, max_length=5)


def _elections(db: Session, ids: list[uuid.UUID] | None) -> list[Election] | None:
    """The elections to assign for: those named (of one day, covering is
    checked by assign's caller), else the current one; None: the day-less
    list (an earlier rehearsal, or no election)."""
    if ids:
        found = list(db.scalars(select(Election).where(Election.id.in_(set(ids)))))
        if len(found) != len(set(ids)):
            raise agent_service.AgentError("Election not found.", 404)
        if any(e.archived_at is not None for e in found):
            raise agent_service.AgentError("That election is archived.", 409)
        return found if all(e.election_day_id is not None for e in found) else None
    current = resolve_election(db, None)
    return [current] if current is not None and current.election_day_id is not None else None


@router.get("/assignments", response_model=Page[PollingUnitRow])
def list_assignments(
    lga_id: uuid.UUID | None = None,
    ward_id: uuid.UUID | None = None,
    unassigned: bool = False,
    q: str | None = Query(None, max_length=100),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    election: uuid.UUID | None = Query(None, description="Election whose agent list to use (default: the current election)."),
    user: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Every polling unit in scope with its agent on the election's list (or none)."""
    stmt = (
        select(PollingUnit, AgentAssignment)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .outerjoin(AgentAssignment, and_(AgentAssignment.polling_unit_id == PollingUnit.id,
                                         AgentAssignment.ended_at.is_(None),
                                         agent_service.list_clause(resolve_election(db, election))))
        .outerjoin(User, User.id == AgentAssignment.agent_id)
        .where(PollingUnit.is_active.is_(True), scope.polling_unit_clause(user))
    )
    if lga_id is not None:
        stmt = stmt.where(Ward.lga_id == lga_id)
    if ward_id is not None:
        stmt = stmt.where(Ward.id == ward_id)
    if unassigned:
        stmt = stmt.where(AgentAssignment.id.is_(None))
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                PollingUnit.full_code.ilike(f"%{pu_code_search_term(q)}%"),
                PollingUnit.name.ilike(term),
                User.full_name.ilike(term),
                User.phone.ilike(term),
            )
        )
    total = db.scalar(
        select(func.count()).select_from(
            stmt.with_only_columns(PollingUnit.id).order_by(None).subquery()
        )
    )
    page = db.execute(
        stmt.with_only_columns(PollingUnit.id, AgentAssignment.id)
        .order_by(PollingUnit.full_code)
        .limit(limit)
        .offset(offset)
    ).all()
    rows = _page_rows(db, page, PollingUnit, [_LOAD_PU_AREA], [joinedload(AgentAssignment.agent)])
    return Page[PollingUnitRow](
        total=total or 0,
        items=[
            PollingUnitRow(
                polling_unit=PollingUnitRef.of(pu),
                agent=AgentRef.of(a.agent) if a else None,
                assignment_id=a.id if a else None,
            )
            for pu, a in rows
        ],
    )


@router.put("/assignments", response_model=AssignmentOut)
def set_assignment(
    body: AssignIn,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    agent = db.get(User, body.agent_id)
    if agent is None or agent.role != UserRole.AGENT:
        raise not_found("Agent not found.")
    pu = agent_service.find_pu(db, body.pu_code)
    if pu is None:
        raise not_found(f"{body.pu_code!r} is not a known polling unit.")
    try:
        elections = _elections(db, body.election_ids)
        from app.services.election_days import covers

        for e in elections or []:
            if not covers(db, e, pu.id):
                raise agent_service.AgentError(f"{pu.full_code} has no {e.name} election.", 422)
        assignment = agent_service.assign(
            db, agent, pu, elections=elections, actor_id=user.id,
            replace=body.replace, ip=client_ip(request),
        )
        db.commit()
    except agent_service.AgentError as exc:
        db.rollback()
        raise _fail(exc)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Someone else changed this at the same time. Try again.")
    return AssignmentOut.of(assignment)


@router.delete("/assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_assignment(
    assignment_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    assignment = db.get(AgentAssignment, assignment_id)
    if assignment is None or assignment.ended_at is not None:
        raise not_found("Assignment not found.")
    agent_service.end_assignment(
        db, assignment, actor_id=user.id, ip=client_ip(request)
    )
    db.commit()
