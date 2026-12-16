"""Test elections with coalition agents (merge of test-election onto the
three agent types): a coalition agent on a test day only gets that day's
sheets, marked TEST; a test election's collation sheets never appear in a
real election's ward results; a coalition agent only on test days is a test
agent (never an SMS), one who also holds a real day's area is not."""

from datetime import date

from app.models.election import ElectionType
from app.services import coalition
from app.services import election_days as days
from app.services import test_elections
from test_agent_lists import room  # noqa: F401
from test_coalition_agents import CHEDI, allow_no_photo, sheet, store_dir  # noqa: F401
from test_election_days import PARTIES, _open_now


def _test_day(db, when=date(2027, 1, 9)):
    day = days.create_day(db, name="Rehearsal", day_date=when, is_test=True, actor_id=None)
    days.set_day_parties(db, day, PARTIES, actor_id=None)
    gov = days.add_election(db, day, ElectionType.GUBERNATORIAL, actor_id=None)
    db.commit()
    return day, gov


def _agent(room, make_user, phone, day, code=CHEDI):
    db = room["db"]
    a = make_user("agent", phone=phone, full_name=f"Agent {phone[-4:]}", agent_type="ward")
    coalition.assign(db, a, coalition.find_area(db, code, "ward"), day, actor_id=room["admin"].id)
    db.commit()
    return a


def test_a_test_day_gives_its_coalition_agent_only_its_sheets_marked_test(room, make_user, client_as):
    db = room["db"]
    day, gov = _test_day(db)
    c = client_as(_agent(room, make_user, "+2348031250001", day))
    _open_now(db, day)
    sheets = c.get("/api/v1/me/election-day").json()["elections"]
    assert [(s["label"], s["is_test"]) for s in sheets] == [(gov.name, True)]
    assert gov.name.startswith("TEST")


def test_a_test_elections_sheets_never_reach_a_real_elections_ward_results(room, make_user, client_as):
    db = room["db"]
    day, test_gov = _test_day(db)
    allow_no_photo(db, test_gov)
    c = client_as(_agent(room, make_user, "+2348031250002", day))
    _open_now(db, day)
    r, _ = sheet(c, test_gov, CHEDI, valid=100)
    assert r.status_code == 201, r.text
    real = room["c"].get(f"/api/v1/collation-results?election={room['gov'].id}&level=ward&state=20").json()
    assert real["totals"]["reported"] == 0
    assert all(row["status"] == "not_reported" for row in real["rows"])
    test = room["c"].get(f"/api/v1/collation-results?election={test_gov.id}&level=ward&state=20").json()
    assert test["totals"]["reported"] == 1


def test_a_coalition_agent_only_on_test_days_is_a_test_agent(room, make_user):
    db = room["db"]
    day, _ = _test_day(db)
    a = _agent(room, make_user, "+2348031250003", day)
    assert test_elections.is_test_agent(db, a) is True
    # Also on a real day's list now: a real agent.
    coalition.assign(db, a, coalition.find_area(db, CHEDI, "ward"), room["day2"], actor_id=room["admin"].id)
    db.commit()
    assert test_elections.is_test_agent(db, a) is False
