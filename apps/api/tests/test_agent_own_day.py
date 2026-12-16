"""An agent's day is their own, not the room's current day (found on the
staging TEST election, 10 Dec 2026): an agent listed only on a TEST day, or
on a real day that is not current, checks in, taps, reports an incident,
presses danger, sends a photo and a result for their own polling unit. The
room's current day stays as it is (needs a test database)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.incidents import Incident
from app.services import election_days as days
from test_agent_lists import K1, K2, room  # noqa: F401
from test_coalition_agents import allow_no_photo
from test_election_days import _open_now
from test_incidents import danger, report
from test_overlapping_days import arrive, make_test_day, photo, pu_agent, pu_result, tap

API = "/api/v1"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _whole_day(c, db, agent, election, code, current_name):
    # The room's current election (no ?election=) is not theirs: no polling unit
    # there. The phone must never use it for this agent (the bug).
    default = c.get(f"{API}/me/election").json()
    assert default["name"] == current_name and default["polling_unit"] is None
    own = c.get(f"{API}/me/election", params={"election": str(election.id)}).json()
    assert own["id"] == str(election.id) and own["polling_unit"]["code"] == code

    day = c.get(f"{API}/me/election-day").json()
    assert [e["id"] for e in day["elections"]] == [str(election.id)], day
    assert day["listed"] and day["in_progress"] and day["message"] is None
    assert c.get(f"{API}/me/assignment").json()["polling_unit"]["code"] == code
    assert c.get(f"{API}/me/check-in").json()["state"] == "not_arrived"

    assert arrive(c, code).status_code == 201
    assert c.get(f"{API}/me/check-in").json()["state"] != "not_arrived"
    assert tap(c, code, "accreditation_started").status_code == 201
    assert tap(c, code, "voting_started").status_code == 201
    r = photo(c, election, code)
    assert r.status_code == 201, r.text
    r = pu_result(c, election, code)
    assert r.status_code == 201, r.text

    r = report(c, place=code)
    assert r.status_code == 201, r.text
    r = danger(c)
    assert r.status_code == 201, r.text
    got = db.scalars(select(Incident).where(Incident.reported_by_id == agent.id)).all()
    assert len(got) == 2
    assert {i.polling_unit.full_code for i in got} == {code}
    assert {i.election_day_id for i in got} == {election.election_day_id}


def test_an_agent_on_a_test_day_while_a_real_day_is_current(room, make_user, client_as):
    db = room["db"]
    days.make_current(db, room["day1"], actor_id=None)
    db.commit()
    tday, tpres = make_test_day(db, "TEST Rehearsal", now_utc() - timedelta(hours=1))
    allow_no_photo(db, tpres)
    a = pu_agent(room, make_user, "+2348031260001", K2, tpres)
    _whole_day(client_as(a), db, a, tpres, K2, room["pres"].name)
    db.refresh(tday)
    db.refresh(room["day1"])
    assert room["day1"].is_current and not tday.is_current


def test_an_agent_on_a_real_day_that_is_not_current(room, make_user, client_as):
    db = room["db"]
    days.make_current(db, room["day1"], actor_id=None)
    db.commit()
    _open_now(db, room["day2"])
    allow_no_photo(db, room["gov"])
    a = pu_agent(room, make_user, "+2348031260002", K1, room["gov"])
    _whole_day(client_as(a), db, a, room["gov"], K1, room["pres"].name)
    db.refresh(room["day1"])
    assert room["day1"].is_current
