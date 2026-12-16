"""The public live results site (spec 8.20): publishing (super admins only,
audited, never a TEST election, off at once), the snapshot (Checked results
only, INEC read in full only, five statuses that add up), the public
endpoints (no sign-in, no cookies, public cache, rate limit, nothing
personal). Needs a test database."""

import json
import time
import uuid
from pathlib import Path
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.agents import AuditLog
from app.models.election import (
    Election, ElectionConstituency, ElectionConstituencyType, ElectionDay, ElectionType,
)
from app.models.geography import State
from app.models.jobs import Job
from app.models.live import LivePage, LiveSnapshot
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import irev, live_site
from app.services import election_days as days
from app.services import elections as election_service
from app.services.storage import get_storage
from app.worker import Worker
from test_inec_api import IMAGE, SAMPLE, lagos_day, local_photo_storage, reading, room, send  # noqa: F401
from test_reviews_api import OTHER_LGA_PU, PU, SAME_WARD_PU, agent_for

def _head() -> str:
    """The newest migration (one head; it moves with every migration)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))).get_current_head()


HEAD = _head()
INEC_ONLY_PU = "31-12-01-001"
FLAGGED_PU = "31-12-01-002"  # an agent result nobody has checked, INEC read in part
QUIET_PU = "31-05-01-002"  # nothing from anyone
LINK = f"{SAMPLE['election_date']}/governorship"


def now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def fresh():
    live_site.clear_cache()
    live_site.rate_limit.reset()
    yield
    live_site.clear_cache()
    live_site.rate_limit.reset()


def on_irev(db, room, code, the_reading):
    """INEC's image and a reading of it, as the fetcher stores them (not test data)."""
    election = db.get(Election, uuid.UUID(room["election_id"]))
    document, _ = irev.add_document(db, get_storage(), election=election, pu=room["geo"][code], image=IMAGE,
                                    source_url=f"https://irev.example/{code}.jpg",
                                    inec_uploaded_at=now() - timedelta(minutes=5), is_test_data=False)
    clean = irev._clean_reading(election, the_reading, complete=False)
    irev._add_reading(db, document, source=irev.IrevReadingSource.OCR, clean=clean, model="test",
                      is_test_data=False)
    db.commit()


def mark(db, result_id, status, *, published=True):
    """Set the current version's status; an approved one is also published
    on the live site unless ``published=False`` (spec 8.21)."""
    result = db.get(Result, uuid.UUID(result_id))
    db.execute(update(ResultVersion).where(ResultVersion.id == result.current_version_id)
               .values(status=status, reviewed_at=now() if status == ResultStatus.CHECKED else None))
    on = status == ResultStatus.CHECKED and published
    db.execute(update(Result).where(Result.id == result.id).values(
        published_version_id=result.current_version_id if on else None, published_at=now() if on else None))
    db.commit()


@pytest.fixture
def live(db, room):
    """The sample governorship on a real election day, covering Plateau, and
    one unit in each status:
    PU match; SAME_WARD_PU differs (PDP +12 at INEC); OTHER_LGA_PU waiting
    for INEC; INEC_ONLY_PU INEC only; FLAGGED_PU not in yet (its agent result
    is flagged, INEC's image read only in part); the sixth unit nothing."""
    sent = {code: send(agent_for(room, db, code), code) for code in (PU, SAME_WARD_PU, OTHER_LGA_PU, FLAGGED_PU)}
    for code in (PU, SAME_WARD_PU, OTHER_LGA_PU):
        mark(db, sent[code]["result_id"], ResultStatus.CHECKED)
    mark(db, sent[FLAGGED_PU]["result_id"], ResultStatus.FLAGGED)
    on_irev(db, room, PU, reading(fields={"spoiled": 4}))
    on_irev(db, room, SAME_WARD_PU, reading(parties={"PDP": 202}, fields={"valid": 407}, table_total=407))
    on_irev(db, room, INEC_ONLY_PU, reading())
    on_irev(db, room, FLAGGED_PU, reading(unsure=("party:PDP",)))
    election = db.get(Election, uuid.UUID(room["election_id"]))
    day = days.create_day(db, name="Governorship & State House of Assembly",
                          day_date=election.election_date, actor_id=None)
    election.election_day_id = day.id
    plateau = db.scalar(select(State).where(State.code == "31"))
    db.add(ElectionConstituency(election_id=election.id, code="31", name="PLATEAU", state_id=plateau.id,
                                constituency_type=ElectionConstituencyType.GOVERNORSHIP))
    db.commit()
    return {**room, "sent": sent, "election": election}


def publish(client, election_id, on=True, *, build=True):
    """Publish (or switch off). Publishing only queues the build; by default
    the queued job is run here, as the worker would."""
    r = client.put(f"/api/v1/elections/{election_id}/live", json={"published": on})
    if on and build and r.status_code == 200:
        run_builds()
    return r


def run_builds() -> int:
    ran = Worker(session_factory=SessionLocal, handlers=live_site.HANDLERS, context=object(),
                 worker_id="t").drain()
    live_site.clear_cache()
    return ran


def page(client, rest=""):
    return client.get(f"/api/v1/live/pages/{LINK}" + (f"/{rest}" if rest else ""))


def five_add_up(doc):
    return sum(doc["counts"].values()) == doc["units"]


# --- Publishing -------------------------------------------------------------------------------


def test_only_super_admins_publish_and_it_is_audited(db, live):
    eid = live["election_id"]
    assert publish(live["as_admin"], eid).status_code == 403
    assert page(live["client_as"](live["admin"])).status_code == 404
    r = publish(live["as_super"], eid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["published"] and body["link"] == LINK and body["status"].startswith("Published on the live site")
    assert publish(live["as_super"], eid).json()["changed"] is False  # pressing twice changes nothing
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.action.like("live.%")))]
    assert actions == ["live.published"]
    # The room shows each election's live status in words.
    days_out = live["as_admin"].get("/api/v1/election-days").json()
    tab = next(e for d in days_out for e in d["elections"] if e["id"] == eid)
    assert tab["live_status"].startswith("Published on the live site since") and tab["live_link"] == LINK


def test_switching_off_hides_the_election_at_once(db, live):
    eid = live["election_id"]
    publish(live["as_super"], eid)
    anyone = live["client_as"](live["admin"])
    assert page(anyone).status_code == 200  # read, and now in this process's cache
    off = publish(live["as_super"], eid, on=False)
    assert off.status_code == 200 and off.json()["published"] is False
    r = page(anyone)
    assert r.status_code == 404 and r.json()["published"] is False
    assert page(anyone, f"pu/{PU}").status_code == 404
    assert db.scalar(select(LivePage.key).where(LivePage.election_id == uuid.UUID(eid))) is None
    assert db.get(LiveSnapshot, uuid.UUID(eid)) is None
    index = anyone.get("/api/v1/live/index").json()
    assert index["default"] is None
    assert [e["published"] for d in index["days"] for e in d["elections"]] == [False]
    assert [a.action for a in db.scalars(select(AuditLog).where(AuditLog.action.like("live.%"))
                                         .order_by(AuditLog.created_at))] == ["live.published", "live.unpublished"]


def test_publishing_queues_the_build_and_says_preparing_until_it_is_ready(db, live):
    # The build never runs inside the click: the flag is saved, a build is
    # queued, and visitors and the room see "preparing" until it has run.
    eid = live["election_id"]
    r = publish(live["as_super"], eid, build=False)
    assert r.status_code == 200 and r.json()["published"] is True
    assert "Preparing its pages" in r.json()["status"]
    assert db.scalar(select(func.count()).select_from(LivePage).where(LivePage.election_id == uuid.UUID(eid))) == 0
    assert db.scalar(select(func.count()).select_from(Job).where(Job.kind == live_site.BUILD)) == 1
    anyone = live["client_as"](live["admin"])
    waiting = page(anyone)
    assert waiting.status_code == 404 and waiting.json()["preparing"] is True
    tab = next(e for d in live["as_admin"].get("/api/v1/election-days").json() for e in d["elections"]
               if e["id"] == eid)
    assert "Preparing its pages" in tab["live_status"]
    run_builds()
    assert page(anyone).status_code == 200
    tab = next(e for d in live["as_admin"].get("/api/v1/election-days").json() for e in d["elections"]
               if e["id"] == eid)
    assert tab["live_status"].startswith("Published on the live site since") and "Preparing" not in tab["live_status"]


def test_switching_off_never_waits_for_a_build(db, live, pg_engine):
    # A build holds the pages it is rewriting; switching off deletes what it
    # can at once and the next build's clean-up takes the rest. Visitors see
    # it switched off straight away either way.
    eid = live["election_id"]
    publish(live["as_super"], eid)
    with pg_engine.connect() as build:
        build.execute(text("SELECT key FROM live_pages WHERE key = :k FOR UPDATE"), {"k": f"e/{eid}/nigeria"})
        started = time.monotonic()
        off = publish(live["as_super"], eid, on=False)
        assert off.status_code == 200 and time.monotonic() - started < 10
        assert page(live["client_as"](live["admin"])).json()["published"] is False
        left = db.scalars(select(LivePage.key).where(LivePage.election_id == uuid.UUID(eid))).all()
        assert left == [f"e/{eid}/nigeria"]  # the one the build holds
        build.rollback()
    live_site.build_all(db)
    db.commit()
    assert db.scalar(select(LivePage.key).where(LivePage.election_id == uuid.UUID(eid))) is None


def test_pages_are_written_in_batches_and_come_out_the_same(db, live, monkeypatch):
    eid = live["election_id"]
    publish(live["as_super"], eid)
    def pages():  # the election's own pages (not the index, which carries the build time)
        return dict(db.execute(select(LivePage.key, LivePage.body).where(LivePage.election_id.is_not(None))).all())

    before = pages()
    assert len(before) > 5
    db.execute(text("DELETE FROM live_pages"))
    db.execute(text("DELETE FROM live_snapshots"))
    db.commit()
    monkeypatch.setattr(live_site, "WRITE_BATCH", 2)
    monkeypatch.setattr(live_site, "STREAM_ROWS", 1)
    live_site.build_all(db)
    db.commit()
    db.expire_all()
    assert pages() == before


def test_the_answer_cache_keeps_only_the_recently_asked_pages_within_its_size(db, live, monkeypatch):
    eid = live["election_id"]
    publish(live["as_super"], eid)
    anyone = live["client_as"](live["admin"])
    first = page(anyone).content
    one = len(first)
    monkeypatch.setattr(live_site, "CACHE_BYTES", 3 * (one + 200))
    live_site.clear_cache()
    rests = ["", f"pu/{PU}", f"pu/{SAME_WARD_PU}", f"pu/{OTHER_LGA_PU}", f"pu/{INEC_ONLY_PU}"]
    answers = {rest: page(anyone, rest).content for rest in rests}
    assert live_site._answer_bytes <= live_site.CACHE_BYTES
    assert len(live_site._answers) < len(rests)  # the oldest went
    # A page that went is read from live_pages again, the same.
    assert page(anyone).content == answers[""] == first
    assert live_site._answer_bytes <= live_site.CACHE_BYTES


def test_switched_off_on_another_api_process_is_hidden_within_a_second(db, live):
    """Another API process (if there is one) still holds the answers in
    memory: it reads which elections are published every STATE_SECONDS, so
    the election is gone from it within that."""
    eid = live["election_id"]
    publish(live["as_super"], eid)
    anyone = live["client_as"](live["admin"])
    assert page(anyone).status_code == 200 and page(anyone, f"pu/{PU}").status_code == 200  # cached here
    election = db.get(Election, uuid.UUID(eid))
    live_site._take_down(db, election, actor_id=live["admin"].id, ip=None, because="test")
    live_site.write_index(db)
    db.commit()  # no clear_cache(): as if it happened on another process
    time.sleep(live_site.STATE_SECONDS + 0.2)
    for rest in ("nigeria", f"pu/{PU}", "state/31"):
        r = page(anyone, rest)
        assert r.status_code == 404 and r.json()["published"] is False, rest
    assert anyone.get("/api/v1/live/index").json()["default"] is None


def test_archiving_takes_an_election_off_the_live_site(db, live):
    eid = live["election_id"]
    publish(live["as_super"], eid)
    election = db.get(Election, uuid.UUID(eid))
    db.execute(update(Election).where(Election.id == election.id).values(is_current=False))
    db.commit()
    db.refresh(election)
    assert election_service.archive_election(db, election, actor_id=live["admin"].id)
    db.commit()
    assert page(live["as_admin"]).status_code == 404
    assert "Archived" in live_site.live_status(db.get(Election, uuid.UUID(eid)))
    again = publish(live["as_super"], eid)
    assert again.status_code == 409 and "archived" in again.json()["detail"]


# --- What the pages show ----------------------------------------------------------------------


def test_five_statuses_that_add_up_at_every_level(db, live):
    publish(live["as_super"], live["election_id"])
    visitor = live["client_as"](live["admin"])
    top = page(visitor)
    assert top.status_code == 200, top.text
    doc = top.json()
    assert doc["election"]["link"] == LINK and doc["election"]["label"] == "Governorship"
    assert doc["built_at"] is not None
    nigeria = doc["page"]
    assert nigeria["units"] == 6 and five_add_up(nigeria)
    assert nigeria["counts"] == {"match": 1, "differs": 1, "waiting": 1, "inec_only": 1, "not_in": 2}
    assert (nigeria["inec_in"], nigeria["agents_in"]) == (3, 3)
    # Governorship: Nigeria > state > LGA > ward > polling unit.
    # One state only: the site opens on it, and breadcrumbs start there.
    assert [c["rest"] for c in nigeria["children"]] == ["state/31"] and nigeria["skip_to"] == "state/31"
    state = page(visitor, "state/31").json()["page"]
    assert five_add_up(state) and {c["name"]: c["units"] for c in state["children"]} == {"Jos North": 2, "Mikang": 4}
    assert all(sum(c["counts"].values()) == c["units"] for c in state["children"])
    assert [c["name"] for c in state["crumbs"]] == ["Plateau"]
    ward = page(visitor, "ward/31-12-02").json()["page"]
    assert ward["kind"] == "ward" and five_add_up(ward)
    units = {u["code"]: u for u in ward["polling_units"]}
    assert units[PU]["status"] == "match" and units[SAME_WARD_PU]["status"] == "differs"
    assert (units[SAME_WARD_PU]["agent_valid"], units[SAME_WARD_PU]["inec_valid"]) == (395, 407)
    other = {u["code"]: u for u in page(visitor, "ward/31-12-01").json()["page"]["polling_units"]}
    assert other[INEC_ONLY_PU]["status"] == "inec_only" and other[INEC_ONLY_PU]["agent_valid"] is None
    # A flagged result is not shown, and a partly read INEC image is not in yet.
    assert other[FLAGGED_PU] == {"code": FLAGGED_PU, "name": other[FLAGGED_PU]["name"], "status": "not_in",
                                 "inec_valid": None, "agent_valid": None}
    jos = page(visitor, "ward/31-05-01").json()["page"]["polling_units"]
    assert next(u for u in jos if u["code"] == OTHER_LGA_PU)["status"] == "waiting"


def test_inec_beside_party_agents_counts_only_units_both_have(db, live):
    publish(live["as_super"], live["election_id"])
    versus = page(live["as_admin"], "state/31").json()["page"]["versus"]
    assert versus["units"] == 2
    pdp = next(p for p in versus["parties"] if p["code"] == "PDP")
    assert (pdp["agent"], pdp["inec"], pdp["difference"]) == (380, 392, -12)
    assert versus["parties"][-1]["label"] == "All others"
    assert versus["total"] == {"inec": 802, "agent": 790, "difference": -12}


def test_the_unit_page_lines_and_differences(db, live):
    publish(live["as_super"], live["election_id"])
    doc = page(live["as_admin"], f"pu/{SAME_WARD_PU}").json()["page"]
    assert doc["status"] == "differs" and doc["differs_on"] == ["PDP", "Total valid votes"]
    pdp = next(ln for ln in doc["lines"] if ln["key"] == "PDP")
    assert (pdp["inec"], pdp["agent"], pdp["difference"], pdp["differs"]) == (202, 190, -12, True)
    assert doc["lines"][0]["label"] == "Voters on the register" and doc["lines"][-1]["kind"] == "total"
    assert doc["irev_url"] == f"https://irev.example/{SAME_WARD_PU}.jpg"
    assert doc["agent_checked_at"] and doc["inec_read_at"]
    assert [c["rest"] for c in doc["crumbs"]] == ["state/31", "lga/31-12", "ward/31-12-02"]
    # INEC's image read only in part: not in yet, with no INEC figure, but the link to IReV.
    partly = page(live["as_admin"], f"pu/{FLAGGED_PU}").json()["page"]
    assert partly["status"] == "not_in" and all(ln["inec"] is None and ln["agent"] is None for ln in partly["lines"])
    assert partly["irev_url"] == f"https://irev.example/{FLAGGED_PU}.jpg"
    # A unit with nothing in yet shows every line empty.
    quiet = page(live["as_admin"], f"pu/{QUIET_PU}").json()["page"]
    assert quiet["status"] == "not_in" and quiet["crumbs"][-1]["rest"] == "ward/31-05-01"
    assert all(ln["inec"] is None and ln["agent"] is None for ln in quiet["lines"]) and not quiet["differs_on"]
    assert page(live["as_admin"], "pu/31-99-99-999").status_code == 404
    assert page(live["as_admin"], "state/../../etc").status_code == 404


@pytest.mark.parametrize("status", [ResultStatus.FLAGGED, ResultStatus.REJECTED, ResultStatus.AWAITING_CHECK])
def test_only_checked_results_appear(db, live, status):
    mark(db, live["sent"][PU]["result_id"], status)
    publish(live["as_super"], live["election_id"])
    units = {u["code"]: u for u in page(live["as_admin"], "ward/31-12-02").json()["page"]["polling_units"]}
    assert units[PU]["status"] == "inec_only" and units[PU]["agent_valid"] is None
    unit = page(live["as_admin"], f"pu/{PU}").json()["page"]
    assert all(ln["agent"] is None for ln in unit["lines"]) and unit["agent_checked_at"] is None


def test_an_approved_result_the_room_has_not_published_never_reaches_the_live_pages(db, live):
    # Spec 8.21: only approved AND published results appear; approved but
    # unpublished shows as "Not in yet" for party agents (here INEC has it: INEC only).
    mark(db, live["sent"][PU]["result_id"], ResultStatus.CHECKED, published=False)
    publish(live["as_super"], live["election_id"])
    units = {u["code"]: u for u in page(live["as_admin"], "ward/31-12-02").json()["page"]["polling_units"]}
    assert units[PU]["status"] == "inec_only" and units[PU]["agent_valid"] is None
    # Nor is it in the stored pages: the ward's units page holds no agent figures for it.
    stored = db.scalar(select(LivePage.body).where(LivePage.key == f"u/{live['election_id']}/ward/31-12-02"))
    held = json.loads(stored)["units"].get(PU)  # [agent figures, INEC figures, agent time, INEC time, url]
    assert held is not None and held[0] is None and held[2] is None
    unit = page(live["as_admin"], f"pu/{PU}").json()["page"]
    assert all(ln["agent"] is None for ln in unit["lines"])
    # Published by the room: on the site after the next build.
    mark(db, live["sent"][PU]["result_id"], ResultStatus.CHECKED, published=True)
    run_builds_now(db)
    unit = page(live["as_admin"], f"pu/{PU}").json()["page"]
    assert any(ln["agent"] is not None for ln in unit["lines"])


def run_builds_now(db):
    live_site.build_all(db)
    db.commit()
    live_site.clear_cache()


def test_the_minute_build_picks_up_changes_and_writes_only_what_changed(db, live):
    publish(live["as_super"], live["election_id"])
    mark(db, live["sent"][FLAGGED_PU]["result_id"], ResultStatus.CHECKED)
    live_site.schedule_build(db)
    db.commit()
    assert db.scalar(select(Job.kind).where(Job.kind == live_site.BUILD)) == live_site.BUILD
    reports = live_site.build_all(db)
    db.commit()
    live_site.clear_cache()
    assert reports[0]["written"] < reports[0]["pages"]  # unchanged pages are left alone
    units = {u["code"]: u for u in page(live["as_admin"], "ward/31-12-01").json()["page"]["polling_units"]}
    assert units[FLAGGED_PU]["status"] == "waiting"  # its INEC image is only read in part



def test_other_days_are_rebuilt_every_ten_minutes_the_day_in_progress_every_minute(db, live, monkeypatch):
    assert publish(live["as_super"], live["election_id"]).status_code == 200  # built at once
    election = db.get(Election, uuid.UUID(live["election_id"]))
    db.refresh(election)
    day = election.election_day
    # Three days after the day: no longer in progress.
    later = day.ends_at + timedelta(days=3)
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: day.day_date + timedelta(days=3))
    assert not live_site.day_in_progress(day, later)
    db.execute(update(LiveSnapshot).values(built_at=later))  # as if last built then
    db.commit()
    mark(db, live["sent"][FLAGGED_PU]["result_id"], ResultStatus.CHECKED)

    def flagged_unit_status():
        live_site.clear_cache()
        units = {u["code"]: u for u in page(live["as_admin"], "ward/31-12-01").json()["page"]["polling_units"]}
        return units[FLAGGED_PU]["status"]

    assert live_site.build_all(db, now=later + timedelta(minutes=1)) == []  # not due yet
    db.commit()
    assert flagged_unit_status() == "not_in"
    assert len(live_site.build_all(db, now=later + timedelta(minutes=11))) == 1  # ten minutes on
    db.commit()
    assert flagged_unit_status() == "waiting"
    # The current day is rebuilt on every run (each minute), however recently.
    day.is_current = True
    db.commit()
    assert live_site.day_in_progress(day, later)
    assert len(live_site.build_all(db, now=later + timedelta(minutes=12))) == 1
    db.commit()





def snapshot_time(db, election_id):
    db.expire_all()
    return db.scalar(select(LiveSnapshot.built_at).where(LiveSnapshot.election_id == uuid.UUID(str(election_id))))


def test_one_build_at_a_time(db, live):
    """A run with every election due takes over a minute: the next minute's
    job must not start a second build alongside it."""
    assert publish(live["as_super"], live["election_id"]).status_code == 200
    first = snapshot_time(db, live["election_id"])
    with db.get_bind().connect() as other_worker:
        assert other_worker.execute(select(func.pg_try_advisory_lock(live_site.BUILD_LOCK))).scalar()
        live_site.build_job(db, {}, None)
        db.commit()
        assert snapshot_time(db, live["election_id"]) == first  # skipped: another build is running
        other_worker.execute(select(func.pg_advisory_unlock(live_site.BUILD_LOCK)))
    live_site.build_job(db, {}, None)
    db.commit()
    assert snapshot_time(db, live["election_id"]) > first
    with db.get_bind().connect() as conn:  # and the lock was let go
        assert conn.execute(select(func.pg_try_advisory_lock(live_site.BUILD_LOCK))).scalar()
        conn.execute(select(func.pg_advisory_unlock(live_site.BUILD_LOCK)))


def test_an_election_switched_off_during_a_build_is_not_built_again(db, live, monkeypatch):
    """The job commits each election as it goes, so a switch-off waits for
    one election at most, and an election switched off meanwhile is skipped."""
    assert publish(live["as_super"], live["election_id"]).status_code == 200
    election = db.get(Election, uuid.UUID(live["election_id"]))
    other = days.create_day(db, name="Presidential & National Assembly",
                            day_date=election.election_date - timedelta(days=21), actor_id=None)
    days.set_day_parties(db, other, [(p["code"], p["name"]) for p in SAMPLE["parties"]], actor_id=None)
    presidential = days.add_election(db, other, ElectionType.PRESIDENTIAL, actor_id=None)
    db.commit()
    assert publish(live["as_super"], str(presidential.id)).status_code == 200
    monkeypatch.setattr(live_site, "day_in_progress", lambda day, now: True)  # both due
    real_build = live_site.build_election
    built = []

    def build_then_switch_off_the_rest(session, e, now=None):
        report = real_build(session, e, now=now)
        built.append(e.name)
        if len(built) == 1:  # the room switches the other one off meanwhile
            assert publish(live["as_super"], str(presidential.id) if e.id != presidential.id
                           else live["election_id"], on=False).status_code == 200
        return report

    monkeypatch.setattr(live_site, "build_election", build_then_switch_off_the_rest)
    reports = live_site.build_all(db, commit_each=True)
    db.commit()
    assert len(reports) == 1 and len(built) == 1
    off = presidential.id if built[0] != presidential.name else election.id
    assert db.scalar(select(func.count()).select_from(LivePage).where(LivePage.election_id == off)) == 0

def test_the_build_query_never_runs_in_parallel(db, live):
    """Parallel hash joins ran out of memory on the national State House of
    Assembly build (bench, 176,844 units): the builder's query runs serially."""
    from sqlalchemy import event

    seen = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        if "max_parallel_workers_per_gather" in statement:
            seen.append(statement)
        elif "FROM polling_units" in statement and "irev_readings" in statement:
            seen.append(("unit query", conn.exec_driver_sql("SHOW max_parallel_workers_per_gather").scalar()))

    engine = db.get_bind()
    election = db.get(Election, uuid.UUID(live["election_id"]))
    before = db.execute(text("SHOW max_parallel_workers_per_gather")).scalar()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        live_site.build_election(db, election)
        after = db.execute(text("SHOW max_parallel_workers_per_gather")).scalar()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
        db.rollback()
    assert ("unit query", "0") in seen  # serial while the units are read
    assert after == before  # and only for that query


def test_a_day_is_in_progress_inside_its_own_window_even_if_not_current(monkeypatch):
    """Election day updates every minute even if nobody made the day current:
    inside its window (check-in opens to results close, the next day), it is in progress."""
    when = date(2027, 2, 6)
    starts_at, late_at, ends_at = days.default_window(when)
    day = ElectionDay(name="Governorship & State House of Assembly", day_date=when, starts_at=starts_at,
                      late_at=late_at, ends_at=ends_at, is_current=False, is_test=False)
    monkeypatch.setattr(election_service, "lagos_today", lambda now=None: date(2027, 3, 1))  # not that date
    assert live_site.day_in_progress(day, starts_at)
    assert live_site.day_in_progress(day, starts_at + timedelta(hours=10))
    assert live_site.day_in_progress(day, ends_at)  # the next day, until results close
    assert not live_site.day_in_progress(day, starts_at - timedelta(minutes=1))
    assert not live_site.day_in_progress(day, ends_at + timedelta(minutes=1))
    assert not live_site.day_in_progress(None, starts_at)

def test_the_band_links_to_the_other_days_published_elections(db, live):
    assert publish(live["as_super"], live["election_id"]).status_code == 200
    assert page(live["as_admin"]).json()["election"]["also"] == []
    election = db.get(Election, uuid.UUID(live["election_id"]))
    other = days.create_day(db, name="Presidential & National Assembly",
                            day_date=election.election_date - timedelta(days=21), actor_id=None)
    days.set_day_parties(db, other, [(p["code"], p["name"]) for p in SAMPLE["parties"]], actor_id=None)
    presidential = days.add_election(db, other, ElectionType.PRESIDENTIAL, actor_id=None)
    db.commit()
    live_site.clear_cache()
    assert page(live["as_admin"]).json()["election"]["also"] == []  # nothing published on that day

    assert publish(live["as_super"], str(presidential.id)).status_code == 200
    when = other.day_date.isoformat()
    also = page(live["as_admin"]).json()["election"]["also"]
    assert also == [{"name": "Presidential & National Assembly", "date": when, "link": f"{when}/presidential"}]
    back = live["as_admin"].get(f"/api/v1/live/pages/{also[0]['link']}").json()["election"]["also"]
    assert back == [{"name": "Governorship & State House of Assembly", "date": SAMPLE["election_date"],
                     "link": LINK}]

    assert publish(live["as_super"], str(presidential.id), on=False).status_code == 200
    assert page(live["as_admin"]).json()["election"]["also"] == []


# --- The public endpoints ---------------------------------------------------------------------


def test_public_endpoints_need_no_sign_in_set_no_cookie_and_cache_publicly(db, live, client):
    publish(live["as_super"], live["election_id"])
    for path in ("/api/v1/live/index", f"/api/v1/live/pages/{LINK}", f"/api/v1/live/pages/{LINK}/pu/{PU}"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)
        assert "set-cookie" not in r.headers
        # Public, but checked every time, so switching off is seen on the next load.
        assert r.headers["cache-control"] == "public, no-cache" and r.headers["etag"]
        same = client.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert same.status_code == 304 and same.content == b""


def test_visitors_are_answered_from_memory_not_the_rooms_database(db, live, client, monkeypatch):
    """A crowd must never take the room's threads or connections: the
    endpoints are async, and a repeated answer reads nothing from the database."""
    import inspect

    from app.api.v1 import live as live_routes

    assert all(inspect.iscoroutinefunction(f) for f in (live_routes.live_index, live_routes.live_election,
                                                         live_routes.live_area))
    publish(live["as_super"], live["election_id"])
    paths = ("/api/v1/live/index", f"/api/v1/live/pages/{LINK}", f"/api/v1/live/pages/{LINK}/pu/{PU}")
    for path in paths:
        assert client.get(path).status_code == 200
    reads = []
    real_read, real_answer = live_site._read_state, live_site._answer
    monkeypatch.setattr(live_site, "_read_state", lambda *a: reads.append("state") or real_read(*a))
    monkeypatch.setattr(live_site, "_answer", lambda *a: reads.append("page") or real_answer(*a))
    monkeypatch.setattr(live_site, "STATE_SECONDS", 60.0)
    for _ in range(20):
        for path in paths:
            assert client.get(path).status_code == 200
    assert reads == []


def test_public_endpoints_never_return_anything_personal(db, live, client):
    publish(live["as_super"], live["election_id"])
    agents = list(db.scalars(select(text("full_name")).select_from(text("users"))))
    phones = [p for p in db.scalars(select(text("phone")).select_from(text("users"))) if p]
    user_ids = [str(u) for u in db.scalars(select(text("id")).select_from(text("users")))]
    photo_ids = [str(p) for p in db.scalars(select(text("id")).select_from(text("evidence_photos")))]
    paths = ["/api/v1/live/index", f"/api/v1/live/pages/{LINK}", f"/api/v1/live/pages/{LINK}/state/31",
             f"/api/v1/live/pages/{LINK}/lga/31-12", f"/api/v1/live/pages/{LINK}/ward/31-12-02",
             *[f"/api/v1/live/pages/{LINK}/pu/{code}" for code in (PU, SAME_WARD_PU, OTHER_LGA_PU, FLAGGED_PU)]]
    for path in paths:
        body = client.get(path).text
        for secret in [*agents, *phones, *[p[-10:] for p in phones], *user_ids, *photo_ids,
                       live["election_id"]]:
            assert secret not in body, (path, secret)
        lowered = body.lower()
        for word in ("photo", "phone", "pin", "storage", "dev-storage", "agent_name", "reviewed_by"):
            assert f'"{word}' not in lowered, (path, word)
        assert "official" not in lowered


def test_public_endpoints_are_rate_limited(db, live, client):
    publish(live["as_super"], live["election_id"])
    live_site.rate_limit.limit = 3
    try:
        codes = [client.get("/api/v1/live/index").status_code for _ in range(5)]
    finally:
        live_site.rate_limit.limit = 600
    assert codes == [200, 200, 200, 429, 429]


def test_a_rate_limit_window_starts_again():
    limit = live_site.RateLimit(limit=2, window=60)
    assert [limit.allow("a", now=0), limit.allow("a", now=1), limit.allow("a", now=2), limit.allow("b", now=2)] \
        == [True, True, False, True]
    assert limit.allow("a", now=61)


# --- TEST elections ----------------------------------------------------------------------------


from test_test_elections import PARTIES as TEST_PARTIES, make_test_presidential, nation, real_presidential  # noqa: E402,F401


def test_a_test_election_can_never_be_published(db, nation, make_user, client_as):
    sup = client_as(make_user("super_admin", email="live-super@example.com"))
    test_election = make_test_presidential(db, nation)
    r = publish(sup, test_election.id)
    assert r.status_code == 409 and "TEST election can never be published" in r.json()["detail"]
    db.expire_all()
    assert db.get(Election, test_election.id).live_published_at is None
    assert "never shown on the live site" in live_site.live_status(db.get(Election, test_election.id))
    # The database refuses it too.
    with pytest.raises(DBAPIError) as caught:
        db.execute(update(Election).where(Election.id == test_election.id).values(live_published_at=now()))
        db.flush()
    db.rollback()
    assert "ck_elections_live_not_test" in str(caught.value.orig)
    # A real election of the same kind can be.
    real = real_presidential(nation)
    ok = publish(sup, real.id)
    assert ok.status_code == 200 and ok.json()["link"] == "2027-01-16/presidential"
    top = sup.get("/api/v1/live/pages/2027-01-16/presidential").json()["page"]
    # Presidential: Nigeria > zone > state > LGA > ward.
    assert top["child_level"] == "zone" and top["units"] == sum(c["units"] for c in top["children"])
    assert top["counts"]["not_in"] == top["units"]


# --- The migration ------------------------------------------------------------------------------


def test_the_live_site_migration_goes_down_and_up(db, live):
    from alembic import command
    from sqlalchemy import text

    from app.db.session import SessionLocal
    from test_coalition_agents import _alembic

    publish(live["as_super"], live["election_id"])
    db.close()
    cfg = _alembic()
    command.downgrade(cfg, "745107aeec38")
    with SessionLocal() as s:
        for table in ("live_pages", "live_snapshots"):
            assert s.scalar(text(f"SELECT to_regclass('{table}')")) is None
        cols = set(s.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'elections'")))
        assert not {"live_published_at", "live_published_by_id"} & cols
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        assert s.scalar(text("SELECT count(*) FROM live_pages")) == 0
        assert s.scalar(text("SELECT count(*) FROM elections WHERE live_published_at IS NOT NULL")) == 0
        checks = set(s.scalars(text("SELECT conname FROM pg_constraint WHERE conrelid = 'elections'::regclass")))
        assert "ck_elections_live_not_test" in checks
