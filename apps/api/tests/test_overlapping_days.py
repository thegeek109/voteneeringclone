"""Election days past midnight, and two days open at once (a rehearsal and its
replacement): each agent, polling-unit or ward/LGA, gets the open day they
are listed on (non-archived elections), newest-starting first; check-in,
status taps, /me/election-day, /me/coalition, photos, results and sheets all
follow that day. The room's default day stays the current day. Test days may
no longer be created or moved so their windows overlap (needs a test
database).

The service checks run at exact clock times (00:30 and 03:00 Lagos the
morning after). The API reads the real clock, so the API checks place the
day's window as it is at 00:30 or 03:00: the day's date is yesterday and the
window opened 17 h + hh:mm ago (07:00) and closes 29 h after it opened (12:00
the next day)."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.agents import AgentAssignment
from app.models.checkins import CheckIn
from app.models.election import ElectionDay, ElectionType
from app.services import coalition
from app.services import election_days as days
from app.services.agents import agent_day, assign, room_day
from app.services.elections import agent_elections_now, archive_election, todays_election
from test_agent_lists import K1, K2, K3, room  # noqa: F401
from test_coalition_agents import CHEDI, MUNICIPAL, allow_no_photo, sheet, stored_sheet, store_dir  # noqa: F401
from test_election_days import PARTIES

LAGOS = timezone(timedelta(hours=1))
TIMES = [(0, 30), (3, 0)]
REHEARSAL = date(2027, 1, 9)  # clear of the real 16 Jan and 6 Feb days


def at(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=LAGOS)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def opened_at(hh: int, mm: int) -> datetime:
    """When a 07:00 window opened, if it is hh:mm past midnight now."""
    return now_utc() - timedelta(hours=17 + hh, minutes=mm)


def place_past_midnight(db, day, hh: int, mm: int) -> date:
    starts = opened_at(hh, mm)
    day_date = now_utc().astimezone(LAGOS).date() - timedelta(days=1)
    days.update_day(db, day, day_date=day_date, starts_at=starts, late_at=starts + timedelta(hours=2),
                    ends_at=starts + timedelta(hours=29), actor_id=None)
    db.commit()
    assert now_utc().astimezone(LAGOS).date() == day_date + timedelta(days=1)  # the calendar has moved on
    return day_date


def make_test_day(db, name, starts: datetime, *, offset=timedelta(0)):
    """A test day (07:00 to 12:00 the next day) with a test presidential
    election. ``offset`` opens it that much later, overlapping an earlier
    one: written straight to the table, as for a day made before overlapping
    test days were refused (the service refuses it now)."""
    d = days.create_day(db, name=name, day_date=starts.astimezone(LAGOS).date(),
                        starts_at=starts + timedelta(days=30), late_at=starts + timedelta(days=30, hours=2),
                        ends_at=starts + timedelta(days=30, hours=29), is_test=True, actor_id=None)
    db.flush()
    db.execute(update(ElectionDay).where(ElectionDay.id == d.id).values(
        starts_at=starts + offset, late_at=starts + offset + timedelta(hours=2),
        ends_at=starts + timedelta(hours=29)))
    db.refresh(d)
    days.set_day_parties(db, d, PARTIES, actor_id=None)
    pres = days.add_election(db, d, ElectionType.PRESIDENTIAL, actor_id=None)
    db.commit()
    return d, pres


def pu_result(client, election, code):
    fields = {"registered": 900, "accredited": 100, "issued": 900, "unused": 800, "spoiled": 0,
              "rejected": 0, "valid": 100, "used": 100}
    return client.post("/api/v1/me/results", json={
        "election_id": str(election.id), "idempotency_key": str(uuid.uuid4()), "pu_code": code, "fields": fields,
        "parties": {"PDP": 60, "APC": 30, "ADC": 5, "LP": 3, "NDC": 1, "OTHERS": 1}, "photo_id": None,
        "submitted_at": now_utc().isoformat()})


def photo(client, election, code):
    return client.post("/api/v1/me/photos", json={
        "election_id": str(election.id), "client_id": str(uuid.uuid4()), "pu_code": code, "sha256": "a" * 64,
        "size": 1000, "content_type": "image/jpeg", "captured_at": now_utc().isoformat()})


def tap(client, code, kind):
    return client.post("/api/v1/me/status-updates", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": code, "kind": kind, "pressed_at": now_utc().isoformat()})


def arrive(client, code):
    return client.post("/api/v1/me/check-in", json={
        "idempotency_key": str(uuid.uuid4()), "pu_code": code, "pressed_at": now_utc().isoformat()})


def forms(client) -> list[str]:
    return [e["label"] for e in client.get("/api/v1/me/election-day").json()["elections"]]


def pu_agent(room, make_user, phone, code, *elections):
    a = make_user("agent", phone=phone, full_name=f"Agent {phone[-4:]}")
    for e in elections:
        assign(room["db"], a, room["pus"][code], elections=[e], actor_id=room["admin"].id)
    room["db"].commit()
    return a


def ward_agent(room, make_user, phone, day, kind="ward", code=CHEDI):
    a = make_user("agent", phone=phone, full_name=f"Ward {phone[-4:]}", agent_type=kind)
    coalition.assign(room["db"], a, coalition.find_area(room["db"], code, kind), day, actor_id=room["admin"].id)
    room["db"].commit()
    return a


# --- One day, past midnight (unchanged) -----------------------------------------------------------


@pytest.mark.parametrize("hh,mm", TIMES)
def test_one_day_at_exact_times_past_midnight(room, make_user, hh, mm):
    db = room["db"]
    a = pu_agent(room, make_user, f"+2348031{hh:02d}00001", K1, room["pres"], room["senate"], room["reps"])
    w = ward_agent(room, make_user, f"+2348031{hh:02d}00002", room["day1"])
    t = at(date(2027, 1, 17), hh, mm)  # the day is Sat 16 Jan; its window closes Sun 17 Jan 12:00
    assert [e.election_type for e in agent_elections_now(db, room["pus"][K1].id, t, agent_id=a.id)] == [
        ElectionType.PRESIDENTIAL, ElectionType.SENATORIAL, ElectionType.HOUSE_OF_REPRESENTATIVES]
    assert todays_election(db, t, agent_id=a.id).id == room["pres"].id
    mine = agent_day(db, a.id, t)
    assert mine.in_progress and mine.day.id == room["day1"].id and len(mine.assignments) == 3
    c = coalition.coalition_day(db, w.id, t)
    assert c.in_progress and c.day.id == room["day1"].id and c.assignment is not None
    # At 12:00 the window has closed.
    assert not agent_day(db, a.id, at(date(2027, 1, 17), 12)).in_progress


@pytest.mark.parametrize("hh,mm", TIMES)
def test_one_day_through_the_api_past_midnight(room, make_user, client_as, hh, mm):
    db = room["db"]
    allow_no_photo(db, room["pres"], room["senate"], room["reps"])
    a = pu_agent(room, make_user, f"+2348032{hh:02d}00001", K1, room["pres"], room["senate"], room["reps"])
    w = ward_agent(room, make_user, f"+2348032{hh:02d}00002", room["day1"])
    lga = ward_agent(room, make_user, f"+2348032{hh:02d}00003", room["day1"], "lga", MUNICIPAL)
    day_date = place_past_midnight(db, room["day1"], hh, mm)

    c = client_as(a)
    day = c.get("/api/v1/me/election-day").json()
    assert day["date"] == day_date.isoformat() and day["in_progress"]
    assert [e["type"] for e in day["elections"]] == ["presidential", "senate", "house_of_reps"]
    assert arrive(c, K1).status_code == 201
    assert db.scalar(select(CheckIn.election_date).where(CheckIn.agent_id == a.id)) == day_date
    assert tap(c, K1, "accreditation_started").status_code == 201
    assert tap(c, K1, "voting_started").status_code == 201
    assert c.get("/api/v1/me/check-in").json()["state"] == "voting_started"
    assert photo(c, room["pres"], K1).status_code == 201
    res = pu_result(c, room["pres"], K1)
    assert res.status_code == 201, res.text
    assert "sent_after_deadline" not in [f["code"] for f in res.json()["version"]["findings"]]

    for who, code in ((w, CHEDI), (lga, MUNICIPAL)):
        cc = client_as(who)
        home = cc.get("/api/v1/me/coalition").json()
        assert home["in_progress"] and home["area"] and home["sheets"]
        d = cc.get("/api/v1/me/election-day").json()
        assert d["date"] == day_date.isoformat() and d["elections"]
        r, _ = sheet(cc, room["pres"], code, stored_sheet(cc, room["pres"], code)["id"])
        assert r.status_code == 201, r.text


# --- A rehearsal and its replacement, both open ----------------------------------------------------


@pytest.mark.parametrize("hh,mm", TIMES)
def test_rehearsal_and_replacement_at_exact_times(room, make_user, hh, mm):
    db = room["db"]
    old, old_pres = make_test_day(db, "Rehearsal", at(REHEARSAL, 7))
    new, new_pres = make_test_day(db, "Rehearsal replacement", at(REHEARSAL, 7), offset=timedelta(minutes=5))
    both = pu_agent(room, make_user, f"+2348033{hh:02d}00001", K1, old_pres, new_pres)
    only_new = pu_agent(room, make_user, f"+2348033{hh:02d}00002", K2, new_pres)
    only_old = pu_agent(room, make_user, f"+2348033{hh:02d}00003", K3, old_pres)
    nobody = make_user("agent", phone=f"+2348033{hh:02d}00004", full_name="Not listed")
    w = ward_agent(room, make_user, f"+2348033{hh:02d}00005", new)
    t = at(REHEARSAL + timedelta(days=1), hh, mm)

    def day_of(agent):
        return agent_day(db, agent.id, t)

    assert days.active_day(db, t).id == old.id  # the shared default is unchanged
    for a, day, pu, election in ((both, new, K1, new_pres), (only_new, new, K2, new_pres),
                                 (only_old, old, K3, old_pres)):
        mine = day_of(a)
        assert mine.in_progress and mine.day.id == day.id and mine.election_ids == {election.id}
        assert [e.id for e in agent_elections_now(db, room["pus"][pu].id, t, agent_id=a.id)] == [election.id]
        assert todays_election(db, t, agent_id=a.id).id == election.id
    # On no list: the earliest open day, to say "not on the list".
    assert day_of(nobody).day.id == old.id and day_of(nobody).message
    c = coalition.coalition_day(db, w.id, t)
    assert c.in_progress and c.day.id == new.id and c.assignment is not None

    # The old rehearsal's election archived: everyone on the new list still gets it.
    archive_election(db, old_pres, actor_id=room["admin"].id)
    db.commit()
    assert day_of(both).day.id == new.id and day_of(only_new).day.id == new.id
    assert coalition.coalition_day(db, w.id, t).day.id == new.id
    assert agent_elections_now(db, room["pus"][K3].id, t, agent_id=only_old.id) == []


@pytest.mark.parametrize("old_archived", [False, True], ids=["old live", "old archived"])
@pytest.mark.parametrize("hh,mm", TIMES)
def test_rehearsal_and_replacement_through_the_api(room, make_user, client_as, hh, mm, old_archived):
    db = room["db"]
    starts = opened_at(hh, mm)
    old, old_pres = make_test_day(db, "Rehearsal", starts)
    new, new_pres = make_test_day(db, "Rehearsal replacement", starts, offset=timedelta(minutes=5))
    allow_no_photo(db, old_pres, new_pres)
    n = f"{hh:02d}{int(old_archived)}"
    both = pu_agent(room, make_user, f"+234803400{n}1", K1, old_pres, new_pres)
    only_new = pu_agent(room, make_user, f"+234803400{n}2", K2, new_pres)
    only_old = pu_agent(room, make_user, f"+234803400{n}3", K3, old_pres)
    w = ward_agent(room, make_user, f"+234803400{n}4", new)
    if old_archived:
        archive_election(db, old_pres, actor_id=room["admin"].id)
        db.commit()
    day_date = starts.astimezone(LAGOS).date()

    for a, code in ((both, K1), (only_new, K2)):
        c = client_as(a)
        day = c.get("/api/v1/me/election-day").json()
        assert [e["label"] for e in day["elections"]] == [new_pres.name], day
        assert day["listed"] and day["in_progress"] and day["date"] == day_date.isoformat()
        assert new.name in day["election_day_label"]
        mine = c.get("/api/v1/me/assignment").json()
        assert mine["election_day_id"] == str(new.id) and mine["polling_unit"]["code"] == code
        assert c.get("/api/v1/me/check-in").json()["state"] == "not_arrived"
        assert arrive(c, code).status_code == 201
        assigned = db.scalar(select(AgentAssignment.election_id).join(
            CheckIn, CheckIn.assignment_id == AgentAssignment.id).where(CheckIn.agent_id == a.id))
        assert assigned == new_pres.id
        assert tap(c, code, "accreditation_started").status_code == 201
        assert tap(c, code, "voting_started").status_code == 201
        assert photo(c, new_pres, code).status_code == 201
        res = pu_result(c, new_pres, code)
        assert res.status_code == 201, res.text
        assert "sent_after_deadline" not in [f["code"] for f in res.json()["version"]["findings"]]

    c = client_as(only_old)
    if old_archived:
        # On no list with an election in use: told so, no forms.
        assert forms(c) == []
        r = arrive(c, K3)
        assert r.status_code == 403 and "not on the agent list" in r.json()["detail"]
    else:
        assert forms(c) == [old_pres.name]
        assert arrive(c, K3).status_code == 201

    cw = client_as(w)
    home = cw.get("/api/v1/me/coalition").json()
    assert home["in_progress"] and home["election_day_id"] == str(new.id) and home["area"]["code"] == CHEDI
    assert [s["id"] for s in home["sheets"]] == [str(new_pres.id)]
    assert forms(cw) == [new_pres.name]
    r, _ = sheet(cw, new_pres, CHEDI, stored_sheet(cw, new_pres, CHEDI)["id"])
    assert r.status_code == 201, r.text


def test_two_real_days_open_the_agent_gets_theirs_and_the_room_keeps_the_current(room, make_user):
    """Two real days whose windows overlap: the agent's own day; the room
    still defaults to the current day."""
    db = room["db"]
    d1, d2 = room["day1"], room["day2"]
    days.update_day(db, d2, day_date=d1.day_date, starts_at=d1.starts_at + timedelta(hours=1),
                    late_at=d1.late_at + timedelta(hours=1), ends_at=d1.ends_at, actor_id=None)
    days.make_current(db, d1, actor_id=None)
    db.commit()
    gov = pu_agent(room, make_user, "+2348035000001", K1, room["gov"])
    t = at(date(2027, 1, 17), 0, 30)
    mine = agent_day(db, gov.id, t)
    assert mine.day.id == d2.id and mine.election_ids == {room["gov"].id}
    assert room["gov"].id in {e.id for e in agent_elections_now(db, room["pus"][K1].id, t, agent_id=gov.id)}
    assert room_day(db, t).id == d1.id
    assert days.active_day(db, t).id == d1.id


# --- Test days may not overlap --------------------------------------------------------------------


def test_a_test_day_cannot_be_created_or_moved_to_overlap_another_test_day(room):
    db = room["db"]
    first = days.create_day(db, name="Rehearsal", day_date=REHEARSAL, is_test=True, actor_id=None)
    db.commit()
    # Same hours on the same date.
    with pytest.raises(days.ElectionDayError) as same:
        days.create_day(db, name="Rehearsal replacement", day_date=REHEARSAL, is_test=True, actor_id=None)
    assert same.value.status_code == 409
    assert same.value.message == (
        "This test day's hours would overlap another test day (TEST Rehearsal · Sat 9 Jan 2027, "
        "06:00 Sat 9 Jan to 12:00 Sun 10 Jan). Agents would not know which one to use. Change the hours, "
        "or archive the other test day's elections and move it first.")
    db.rollback()
    # The next morning, before the first one's results close (12:00).
    with pytest.raises(days.ElectionDayError):
        days.create_day(db, name="Next", day_date=REHEARSAL + timedelta(days=1),
                        starts_at=at(REHEARSAL + timedelta(days=1), 7), is_test=True, actor_id=None)
    db.rollback()
    # Same date, after the first one closes: fine.
    later = days.create_day(db, name="Afternoon", day_date=REHEARSAL + timedelta(days=1),
                            starts_at=at(REHEARSAL + timedelta(days=1), 13),
                            late_at=at(REHEARSAL + timedelta(days=1), 14),
                            ends_at=at(REHEARSAL + timedelta(days=1), 20), is_test=True, actor_id=None)
    db.commit()
    # Moving it back over the first one is refused, by date or by hours.
    with pytest.raises(days.ElectionDayError) as moved:
        days.update_day(db, later, starts_at=at(REHEARSAL + timedelta(days=1), 11), actor_id=None)
    assert "overlap another test day" in moved.value.message
    db.rollback()
    with pytest.raises(days.ElectionDayError):
        days.update_day(db, later, day_date=REHEARSAL, actor_id=None)
    db.rollback()
    # A test day's own changes are fine (it is not compared with itself).
    days.update_day(db, first, ends_at=at(REHEARSAL + timedelta(days=1), 12, 30), actor_id=None)
    db.commit()


def test_through_the_api_overlap_is_refused_in_words(room):
    c = room["c"]
    body = {"name": "Rehearsal", "date": REHEARSAL.isoformat(), "is_test": True}
    first = c.post("/api/v1/election-days", json=body)
    assert first.status_code == 201, first.text
    again = c.post("/api/v1/election-days", json={**body, "name": "Replacement"})
    assert again.status_code == 409
    assert "would overlap another test day" in again.json()["detail"]
