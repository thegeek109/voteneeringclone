"""The situation picture (Overview, State page, Wall screen): each polling
unit once, stages that add up, seats leading, "Needs attention" only from
real sources, scope, the cache and the clock (needs a test database)."""

import uuid
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.agents import AgentAssignment
from app.models.checkins import CheckIn, StatusKind, StatusUpdate
from app.models.election import ElectionType
from app.models.geography import LGA
from app.models.inec import Escalation, EscalationUrgency
from app.models.results import ResultStatus
from app.services import elections as election_service
from app.services import situation as S
from test_results_national import add_result, land  # noqa: F401

LAGOS = election_service.LAGOS
DAY1 = date(2027, 1, 16)


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), LAGOS).astimezone(timezone.utc)


MORNING = at(DAY1, 10, 0)  # after check-in is late (09:00), before voting closes (14:30)
EVENING = at(DAY1, 17, 0)  # 2 h 30 after voting closed


@pytest.fixture(autouse=True)
def fresh_cache():
    S.clear_cache()
    yield
    S.clear_cache()


def staffer(land):
    return land["admin"]


def put_agent(db, land, election, code, phone, make_user):
    agent = make_user("agent", phone=phone, full_name=f"Agent {code}")
    asg = AgentAssignment(agent_id=agent.id, polling_unit_id=land["pus"][code].id, election_id=election.id,
                          election_day_id=election.election_day_id, assigned_at=MORNING - timedelta(days=3))
    db.add(asg)
    db.flush()
    return agent, asg


def arrive(db, election, agent, asg, when, *taps):
    ci = CheckIn(election_id=election.id, election_date=election.election_date, agent_id=agent.id,
                 assignment_id=asg.id, polling_unit_id=asg.polling_unit_id, on_ended_assignment=False,
                 idempotency_key=uuid.uuid4(), request_sha256="0" * 64, client_at=when, received_at=when)
    db.add(ci)
    db.flush()
    for kind in taps:
        db.add(StatusUpdate(check_in_id=ci.id, agent_id=agent.id, kind=kind, on_ended_assignment=False,
                            idempotency_key=uuid.uuid4(), request_sha256="0" * 64, client_at=when, received_at=when))
    db.flush()
    return ci


VOTES = {"PDP": 10, "APC": 20, "ADC": 3, "LP": 2, "NDC": 1, "OTHERS": 4}


@pytest.fixture
def day(db, land, make_user):
    """Presidential: 9 PUs (Plateau 6, Kano 1, Kogi 1, FCT 1). Agents at 4;
    3 arrived (one voting, one accrediting, one waiting); results: one
    checked, one flagged, one rejected."""
    pres = land["e"][ElectionType.PRESIDENTIAL]
    a1, s1 = put_agent(db, land, pres, "31-05-01-001", "+2348030001001", make_user)
    a2, s2 = put_agent(db, land, pres, "31-05-01-002", "+2348030001002", make_user)
    a3, s3 = put_agent(db, land, pres, "31-02-01-001", "+2348030001003", make_user)
    put_agent(db, land, pres, "20-24-01-001", "+2348030001004", make_user)
    arrive(db, pres, a1, s1, at(DAY1, 7, 10), StatusKind.ACCREDITATION_STARTED, StatusKind.VOTING_STARTED)
    arrive(db, pres, a2, s2, at(DAY1, 7, 40), StatusKind.ACCREDITATION_STARTED)
    arrive(db, pres, a3, s3, at(DAY1, 8, 5))
    db.commit()
    add_result(db, land, pres, "31-05-01-001", ResultStatus.CHECKED, VOTES)
    add_result(db, land, pres, "31-02-01-001", ResultStatus.FLAGGED, {**VOTES, "PDP": 30})
    add_result(db, land, pres, "22-10-01-001", ResultStatus.REJECTED, {**VOTES, "APC": 500})
    return pres


def answer(db, land, election, *, now, state=None, user=None):
    sid = None
    if state:
        from app.models.geography import State

        sid = db.scalar(select(State.id).where(State.code == state))
    return S.build(db, user or staffer(land), election, state_id=sid, now=now)


def by_key(items):
    return {i["key"]: i["count"] for i in items}


def test_each_polling_unit_counts_once_and_the_stages_add_up(db, land, day):
    a = answer(db, land, day, now=MORNING)
    t = a["totals"]
    assert (t["polling_units"], t["with_agent"], t["no_agent"], t["arrived"]) == (9, 4, 5, 3)
    assert (t["accreditation"], t["voting"]) == (2, 1)
    # Rejected: sent, but not reported and not in the votes.
    assert (t["reported"], t["checked"], t["flagged"], t["rejected"]) == (2, 1, 1, 1)
    # Votes from the approved result only; the flagged one waits for approval (spec 8.21).
    assert t["votes"] == VOTES
    assert (t["approved"], t["waiting"]) == (1, 1)
    assert t["arrived_pct"] == 33.3 and t["reported_pct"] == 22.2
    morning = by_key(a["stages"]["morning"])
    assert morning == {"voting": 1, "accreditation": 1, "arrived": 1, "none": 6}
    evening = by_key(a["stages"]["evening"])
    assert evening == {"checked": 1, "waiting": 1, "arrived": 1, "none": 6}
    assert sum(morning.values()) == sum(evening.values()) == 9
    assert [s["label"] for s in a["stages"]["evening"]] == [
        "Result approved", "Result in, waiting for approval", "Arrived, no result yet", "No agent checked in, no result"]
    # Every state (here the 4 loaded), in code order, each with its own counts.
    assert [c["code"] for c in a["children"]] == ["20", "22", "31", "37"] and a["child_level"] == "state"
    plateau = next(c for c in a["children"] if c["code"] == "31")
    assert plateau["name"] == "Plateau" and plateau["counts"]["polling_units"] == 6
    assert plateau["zone"] == "North Central"
    assert plateau["href"] == f"/room/states/31?election={day.id}"
    assert [p["code"] for p in a["parties"]][-1] == "OTHERS"
    assert "None is an official INEC result" in a["notice"]
    assert a["seats"] is None  # presidential: the share of valid votes instead


def test_the_phase_follows_the_clock_and_the_voting_close_setting(db, land, day):
    assert answer(db, land, day, now=at(DAY1, 5, 0))["phase"]["key"] == "before"
    m = answer(db, land, day, now=MORNING)["phase"]
    assert (m["key"], m["label"], m["evening"]) == ("voting", "Accreditation & voting", False)
    # The times come from the election (defaults 09:00 late, 14:30 close, Nigeria time), not the clock.
    assert (m["late_at"], m["closes_at"]) == (at(DAY1, 9, 0), at(DAY1, 14, 30))
    later = answer(db, land, day, now=at(DAY1, 13, 0))
    assert later["phase"]["closes_at"] == at(DAY1, 14, 30)
    late = next(i for i in later["attention"] if i["kind"] == "not_arrived")
    assert late["where"] == "Check-in was due by 09:00"
    assert answer(db, land, day, now=EVENING)["phase"]["key"] == "results"
    assert answer(db, land, day, now=at(DAY1 + timedelta(days=2), 9))["phase"]["key"] == "closed"
    day.settings = {**(day.settings or {}), "voting_closes_at": at(DAY1, 9, 30).isoformat()}
    db.commit()
    assert answer(db, land, day, now=MORNING)["phase"]["key"] == "results"


def test_needs_attention_comes_only_from_real_sources(db, land, day):
    db.add(Escalation(election_id=day.id, polling_unit_id=land["pus"]["31-06-01-001"].id,
                      urgency=EscalationUrgency.ACT_NOW, reason="Result sheet taken from the unit",
                      created_by_id=land["admin"].id))
    db.add(Escalation(election_id=day.id, polling_unit_id=land["pus"]["31-06-02-001"].id,
                      urgency=EscalationUrgency.FOR_RECORD, reason="for the record", created_by_id=land["admin"].id))
    db.commit()
    items = answer(db, land, day, now=MORNING)["attention"]
    kinds = [i["kind"] for i in items]
    assert kinds[0] == "act_now" and items[0]["title"] == "Result sheet taken from the unit"
    assert items[0]["case"].startswith("ESC-") and items[0]["pu_code"] == "31-06-01-001"
    assert kinds.count("act_now") == 1  # the "for the record" case is not here
    flagged = next(i for i in items if i["kind"] == "flagged")
    assert flagged["title"] == "1 result waiting for a check" and flagged["pu_code"] == "31-02-01-001"
    # Behind the national rate (33% arrived): Kano, Kogi and FCT at 0%.
    behind = [i for i in items if i["kind"] == "behind"]
    assert {i["title"].split(":")[0] for i in behind} == {"Kano", "Kogi", "FCT"}
    assert all("Nigeria is at 33%" == i["where"] for i in behind)
    late = next(i for i in items if i["kind"] == "late_start")
    assert late["title"] == "Voting not started at 2 polling units"
    missing = next(i for i in items if i["kind"] == "not_arrived")
    assert missing["title"] == "1 agent has not checked in"
    assert "silent" not in kinds
    # Ranked: act now, flagged, behind, late start, not checked in.
    order = ["act_now", "flagged", "behind", "late_start", "not_arrived"]
    assert [k for k in order if k in kinds] == sorted(set(kinds), key=order.index)
    assert kinds == sorted(kinds, key=order.index)
    # Evening: silent agents (arrived, nothing sent) once an hour has passed.
    evening = answer(db, land, day, now=EVENING)["attention"]
    silent = next(i for i in evening if i["kind"] == "silent")
    assert silent["title"] == "1 agent silent since voting closed"
    assert not [i for i in evening if i["kind"] in ("late_start", "not_arrived")]
    assert not [i for i in answer(db, land, day, now=at(DAY1, 15, 0))["attention"] if i["kind"] == "silent"]


def test_nothing_is_invented_when_nothing_has_happened(db, land):
    pres = land["e"][ElectionType.PRESIDENTIAL]
    a = answer(db, land, pres, now=MORNING)
    assert a["attention"] == []
    assert a["totals"]["arrived"] == a["totals"]["reported"] == 0
    assert all(b["count"] == 0 for b in a["timeline"]["buckets"]) and a["timeline"]["peak_at"] is None


def test_states_behind_are_marked_for_the_map(db, land, day):
    a = answer(db, land, day, now=MORNING)
    marked = {c["name"] for c in a["children"] if c["behind"]}
    assert marked == {"Kano", "Kogi", "FCT"}
    # Before check-in is due nothing is "behind".
    early = answer(db, land, day, now=at(DAY1, 8, 30))
    assert not any(c["behind"] for c in early["children"])
    assert not [i for i in early["attention"] if i["kind"] == "behind"]


def test_seats_lead_only_when_half_their_units_have_a_result(db, land):
    senate = land["e"][ElectionType.SENATORIAL]
    # Plateau North has 6 polling units. 2 results (33%): leading on partial results only.
    add_result(db, land, senate, "31-05-01-001", ResultStatus.CHECKED, VOTES)
    add_result(db, land, senate, "31-06-01-001", ResultStatus.CHECKED, {**VOTES, "PDP": 50})
    # Waiting for approval: never counts towards leading (spec 8.21).
    add_result(db, land, senate, "31-06-02-001", ResultStatus.AWAITING_CHECK, {**VOTES, "APC": 900})
    # Kano Central (1 unit, 1 result: 100%): a tie leads for nobody.
    add_result(db, land, senate, "20-24-01-001", ResultStatus.CHECKED, {**VOTES, "PDP": 20})
    # Kogi East: a rejected result is not a result.
    add_result(db, land, senate, "22-10-01-001", ResultStatus.REJECTED, VOTES)
    s = answer(db, land, senate, now=EVENING)["seats"]
    assert (s["level"], s["unit"], s["units"]) == ("senatorial_district", "senatorial district", "senatorial districts")
    assert s["leading_share"] == 0.5
    # Only the half-in districts count as having a result.
    assert (s["total"], s["with_result"], s["tied"]) == (4, 1, 1)
    assert (s["on_partial"], s["partial_tied"]) == (1, 0)
    by = {p["code"]: p for p in s["parties"]}
    assert by["PDP"]["leading"] == 0 and by["PDP"]["partial"] == 1
    assert sum(p["leading"] for p in s["parties"]) == 0
    assert "OTHERS" not in by  # "All other parties" never leads
    # A third result: 3 of 6 is half, so Plateau North now leads (PDP 70 against APC 60).
    add_result(db, land, senate, "31-02-01-001", ResultStatus.CHECKED, VOTES)
    s = answer(db, land, senate, now=EVENING)["seats"]
    assert (s["with_result"], s["tied"], s["on_partial"]) == (2, 1, 0)
    by = {p["code"]: p for p in s["parties"]}
    assert (by["PDP"]["leading"], by["PDP"]["partial"]) == (1, 0)
    gov = land["e"][ElectionType.GUBERNATORIAL]
    g = answer(db, land, gov, now=at(date(2027, 2, 6), 17))["seats"]
    # Kogi is off-cycle and the FCT has no governor: Plateau and Kano.
    assert (g["total"], g["with_result"], g["on_partial"], g["units"]) == (2, 0, 0, "states")


def test_place_names_are_written_as_people_write_them():
    assert S.place_name("QUA'AN PAN") == "Qua'an Pan"
    assert S.place_name("OBIO/AKPOR") == "Obio/Akpor"
    assert S.place_name("GANYE II") == "Ganye II"
    assert S.place_name("AJEROMI-IFELODUN") == "Ajeromi-Ifelodun"
    assert S._state_name("AKWA IBOM") == "Akwa Ibom" and S._state_name("FCT") == "FCT"


def test_state_page_lists_its_lgas_furthest_behind_first(db, land, day):
    a = answer(db, land, day, now=MORNING, state="31")
    assert a["area"] == {"level": "state", "id": a["area"]["id"], "code": "31", "name": "Plateau", "zone": "North Central"}
    assert a["child_level"] == "lga" and a["totals"]["polling_units"] == 6
    names = [c["name"] for c in a["children"]]
    # Arrived: Jos North 2 of 2, Bassa 1 of 2, Jos South 0 of 2.
    assert names == ["Jos South", "Bassa", "Jos North"]
    assert a["national"]["polling_units"] == 9
    assert a["children"][0]["results_within"][0].startswith("lga:")
    behind = [i for i in a["attention"] if i["kind"] == "behind"]
    assert [i["title"] for i in behind] == ["Jos South: 0% of agents arrived"]
    assert behind[0]["where"] == "Nigeria is at 33%"


def test_the_endpoint_is_scoped_cached_and_staff_only(db, land, day, client_as, make_user):
    r = land["admin_c"].get("/api/v1/situation", params={"election": str(day.id)})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["totals"]["polling_units"] == 9
    again = land["admin_c"].get("/api/v1/situation", params={"election": str(day.id)}).json()
    assert again["generated_at"] == first["generated_at"]  # from the cache
    plateau = land["admin_c"].get("/api/v1/situation", params={"election": str(day.id), "state": "31"})
    assert plateau.status_code == 200 and plateau.json()["area"]["name"] == "Plateau"
    assert land["admin_c"].get("/api/v1/situation", params={"election": str(day.id), "state": "99"}).status_code == 404
    lagos = land["admin_c"].get("/api/v1/situation", params={"election": str(day.id), "state": "24"})
    assert lagos.status_code == 404
    # A coordinator sees only their LGA, everywhere.
    jos_north = db.scalar(select(LGA.id).where(LGA.name == "JOS NORTH"))
    coord = make_user("coordinator", email="josnorth@example.com", scope_lga_id=jos_north)
    mine = client_as(coord).get("/api/v1/situation", params={"election": str(day.id)}).json()
    assert mine["totals"]["polling_units"] == 2 and mine["totals"]["arrived"] == 2
    assert sum(c["counts"]["polling_units"] for c in mine["children"]) == 2
    assert not [i for i in mine["attention"] if i["kind"] == "flagged"]  # the flagged result is in Bassa
    # Agents and the legal team: not allowed.
    legal = make_user("legal", email="counsel@example.com")
    assert client_as(legal).get("/api/v1/situation").status_code == 403
    assert client_as(land["agent"]).get("/api/v1/situation").status_code == 403


def test_arrivals_and_first_results_per_fifteen_minutes(db, land, day):
    m = answer(db, land, day, now=at(DAY1, 8, 20))["timeline"]
    assert m["title"] == "Agents checking in, per 15 minutes"
    counts = {b["at"].astimezone(LAGOS).strftime("%H:%M"): b["count"] for b in m["buckets"]}
    assert counts["07:00"] == 1 and counts["07:30"] == 1 and counts["08:00"] == 1
    # From check-in opening (06:00, the day's default) to now, the last bucket still filling.
    assert len(m["buckets"]) == 10 and m["buckets"][-1]["filling"] is True
    assert len(answer(db, land, day, now=MORNING)["timeline"]["buckets"]) == 12  # never more than 12
    e = answer(db, land, day, now=EVENING)["timeline"]
    assert e["title"] == "Results arriving, per 15 minutes"
    assert e["buckets"][0]["at"] >= at(DAY1, 14, 30) - timedelta(minutes=15)


def test_while_one_rebuild_runs_others_get_the_last_answer(db, land, day):
    first = S.situation(db, staffer(land), day)
    key = (day.id, None, "all")
    made, answer = S._cache[key]
    S._cache[key] = (made - S.CACHE_SECONDS - 1, answer)  # out of date
    lock = S._locks[key]
    assert lock.acquire(blocking=False)  # someone else is rebuilding
    try:
        assert S.situation(db, staffer(land), day) is first  # no wait: the last answer
    finally:
        lock.release()
    fresh = S.situation(db, staffer(land), day)
    assert fresh is not first and fresh["generated_at"] >= first["generated_at"]
