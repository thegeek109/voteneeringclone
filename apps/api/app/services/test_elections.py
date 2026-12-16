"""Test elections: rehearsals with synthetic data that never mix with real ones.

A test day (``ElectionDay.is_test``) and its elections (``Election.is_test``)
are marked when created and never change (database trigger, migration
d1f3a5c7e9b2). What keeps them apart:

  - dates: a test day never shares a date or overlaps the window of a real
    day, so check-ins, the agent's day and the PU page never mix them
    (``election_days._check_separate`` and the trigger);
  - totals: every total is per election, and the room never opens on a test
    election by itself: a test day is never current, and the pickers and
    the Wall skip test days unless one is asked for;
  - agents: only those on a test election's own list get its form;
  - SMS: test agents never receive one (``is_test_agent``, used by
    ``app.services.sms.send_to_agent``);
  - IReV: a test election is never fetched from INEC's IReV unless an admin
    ticks "Fetch from IReV for this test election" (audited,
    ``set_irev_test_fetch``; the fetcher asks ``irev_fetch_allowed``);
  - labels: names start "TEST", the API says ``is_test`` and the screens and
    exported files say TEST.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app.models.agents import AgentAssignment
from app.models.auth import User
from app.models.collation import CoalitionAssignment
from app.models.election import Election, ElectionDay
from app.services import audit

TEST_NOTICE = "Test election: synthetic data, not real figures. Never counted with real elections."
# The block the synthetic agent files use (0700 000 xxxx): not a mobile
# range. Numbers in it never receive an SMS, whatever list they are on.
SYNTHETIC_PHONE_PREFIX = "+234700000"
NO_SMS_FOR_TEST_AGENTS = "This is a test agent. Test agents never receive SMS: show the PIN instead."


def is_test_agent(db: Session, agent: User) -> bool:
    """A synthetic number, or an agent on a test election's list (now or
    before) who holds nothing on a real election's list now. Coalition
    agents (ward / LGA) the same way, by their test or real election day."""
    if agent.phone and agent.phone.startswith(SYNTHETIC_PHONE_PREFIX):
        return True
    on_test = db.scalar(select(exists().where(
        AgentAssignment.agent_id == agent.id,
        AgentAssignment.election_id == Election.id, Election.is_test.is_(True))))
    on_test_day = db.scalar(select(exists().where(
        CoalitionAssignment.agent_id == agent.id,
        CoalitionAssignment.election_day_id == ElectionDay.id, ElectionDay.is_test.is_(True))))
    if not (on_test or on_test_day):
        return False
    on_real = db.scalar(select(exists().where(
        AgentAssignment.agent_id == agent.id, AgentAssignment.ended_at.is_(None),
        or_(AgentAssignment.election_id.is_(None),
            exists().where(and_(Election.id == AgentAssignment.election_id, Election.is_test.is_(False)))))))
    on_real_day = db.scalar(select(exists().where(
        CoalitionAssignment.agent_id == agent.id, CoalitionAssignment.ended_at.is_(None),
        CoalitionAssignment.election_day_id == ElectionDay.id, ElectionDay.is_test.is_(False))))
    return not (on_real or on_real_day)


def irev_fetch_allowed(election: Election) -> bool:
    """May the IReV fetcher fetch for this election? A real election: yes
    (its own on/off switch decides). A test election: only with the
    audited tick."""
    return not election.is_test or election.irev_test_allowed_at is not None


class TestElectionError(ValueError):
    pass


def set_irev_test_fetch(db: Session, election: Election, allowed: bool, *, actor_id: uuid.UUID | None,
                        ip: str | None = None) -> bool:
    """Tick or untick "Fetch from IReV for this test election". Test
    elections only. Audited. False if nothing changed."""
    if not election.is_test:
        raise TestElectionError("Only a test election has this setting: a real election is fetched from IReV "
                                "when its IReV link is switched on.")
    if allowed == (election.irev_test_allowed_at is not None):
        return False
    if allowed:
        election.irev_test_allowed_at, election.irev_test_allowed_by_id = datetime.now(timezone.utc), actor_id
    else:
        election.irev_test_allowed_at, election.irev_test_allowed_by_id = None, None
    db.flush()
    audit.record(db, "election.irev_test_fetch_allowed" if allowed else "election.irev_test_fetch_withdrawn",
                 actor_id=actor_id, entity_type="election", entity_id=election.id, ip=ip,
                 details={"election": election.name, "allowed": allowed})
    return True


def export_name(election: Election | None, filename: str) -> str:
    """A downloaded file's name: "TEST-" in front for a test election."""
    return f"TEST-{filename}" if election is not None and election.is_test else filename


def export_heading(election: Election | None) -> list[str] | None:
    """The first line of an exported CSV for a test election (None: real)."""
    if election is None or not election.is_test:
        return None
    return [f"TEST ELECTION: {election.name}. {TEST_NOTICE}"]
