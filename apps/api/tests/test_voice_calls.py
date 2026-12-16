"""Voice and typed calling (spec 8.22): GET /agents/voice-find ranks agents on
the day's lists in the caller's scope by a loose match on names, other names
and places (up to 5 alternatives), with the area on screen first; other names
(agent_aliases) are added once, in scope and audited; no answer ever carries
a full phone number; a call is logged like any call (needs a test database)."""

import re

from sqlalchemy import func, select

from app.models.agents import AuditLog
from app.models.aliases import AgentAlias
from test_agent_lists import K1, K2, KN, room  # noqa: F401  (fixture)
from test_coalition_agents import CHEDI, coalition_agent, pu_agent, store_dir  # noqa: F401  (fixture)

API = "/api/v1/agents"
PHONES = {"Gyang Dung": "+2348031250101", "Dauda Musa": "+2348031250102",
          "Ngozi Okafor": "+2348031250104", "Nanle Bitrus": "+2348031250105"}
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def no_full_numbers(text: str) -> None:
    """Never a full number: no +234 and no run of 7 or more digits (ids aside)."""
    rest = UUID.sub("", text)
    assert "+234" not in rest and not re.search(r"\d{7,}", rest), text
    for phone in PHONES.values():
        assert phone[-10:] not in rest


def find(client, room, *said, near=None, status=200, **extra):
    params = [("q", s) for s in said] + [("day", str(room["day2"].id))]
    if near:
        params.append(("near", near))
    params += list(extra.items())
    r = client.get(f"{API}/voice-find", params=params)
    assert r.status_code == status, r.text
    if status == 200:
        no_full_numbers(r.text)
    return r.json()


def names(got):
    return [m["full_name"] for m in got]


def agents(room, make_user):
    pu_agent(room, make_user, "Gyang Dung", PHONES["Gyang Dung"], K1, [room["gov"]])
    pu_agent(room, make_user, "Dauda Musa", PHONES["Dauda Musa"], K2, [room["gov"]])
    pu_agent(room, make_user, "Nanle Bitrus", PHONES["Nanle Bitrus"], KN, [room["gov"]])
    return coalition_agent(room, make_user, "Ngozi Okafor", PHONES["Ngozi Okafor"], "ward", CHEDI, room["day2"])


def test_misheard_names_find_the_agent_with_last_four_only(room, make_user, client_as):
    agents(room, make_user)
    c, pu = room["c"], room["pus"][K1]
    got = find(c, room, "call gang")
    assert names(got)[0] == "Gyang Dung"
    m = got[0]
    assert m["where"] == f"{pu.full_code} · {pu.name}"
    assert m["phone_last4"] == "0101" and "phone" not in m and m["score"] == 100 and m["matched"] == "name"
    assert names(find(c, room, "doda"))[0] == "Dauda Musa"
    got = find(c, room, "call ngozie")
    assert names(got)[0] == "Ngozi Okafor" and got[0]["where"].startswith("Ward agent · CHEDI · ")
    assert names(find(c, room, "nanlay"))[0] == "Nanle Bitrus"
    # Up to 5 alternatives, the best wins; a sixth is refused.
    assert names(find(c, room, "call young", "call gun", "call gang"))[0] == "Gyang Dung"
    find(c, room, *["a b"] * 6, status=422)
    # Nothing close: nothing offered.
    assert find(c, room, "xyzzy qwv") == []
    # The older form (kind=) still works.
    assert names(find(c, room, "chedi", kind="ward")) == ["Ngozi Okafor"]
    # Named by election (the Agents screen's): that election's day.
    r = c.get(f"{API}/voice-find", params={"q": "gyang", "election": str(room["gov"].id)})
    assert names(r.json())[0] == "Gyang Dung"
    no_full_numbers(r.text)


def test_codes_as_digits_or_words_and_the_area_on_screen_first(room, make_user, client_as):
    agents(room, make_user)
    c, pu = room["c"], room["pus"][K1]
    for said in (f"call polling unit {' '.join(pu.full_code.split('-'))}", "0" + pu.full_code,
                 "polling unit two zero two four zero one zero zero one"):
        got = find(c, room, said)
        assert names(got) == ["Gyang Dung"] and got[0]["score"] == 100, said
    # "call 001": 001 in Chedi (Gyang) and in Badume (Nanle), equal...
    got = find(c, room, "call zero zero one")
    assert sorted(names(got)) == ["Gyang Dung", "Nanle Bitrus"] and got[0]["score"] == got[1]["score"]
    # ...but on Badume ward's screen, Badume's comes first and stands out.
    badume = room["pus"][KN].ward
    got = find(c, room, "call 001", near=f"ward:{badume.id}")
    assert names(got) == ["Nanle Bitrus", "Gyang Dung"] and got[0]["in_area"]
    assert got[0]["score"] - got[1]["score"] >= 15
    got = find(c, room, "call 001", near=f"polling_unit:{pu.full_code}")
    assert names(got)[0] == "Gyang Dung"
    find(c, room, "call 001", near="planet:x", status=422)


def test_coordinators_find_and_call_only_inside_their_area(room, make_user, client_as):
    ward_agent = agents(room, make_user)
    pu = room["pus"][K1]
    mine = client_as(make_user("coordinator", email="mine@example.com", scope_lga_id=pu.ward.lga_id))
    other = client_as(make_user("coordinator", email="other@example.com", scope_lga_id=room["pus"][KN].ward.lga_id))
    assert "Ngozi Okafor" in names(find(mine, room, "ngozi"))
    assert "Nanle Bitrus" not in names(find(mine, room, "nanle bitrus"))
    assert names(find(other, room, "nanle bitrus")) == ["Nanle Bitrus"]
    assert find(other, room, "ngozi okafor") == [] and find(other, room, "gyang dung") == []
    # The legal team: refused.
    legal = client_as(make_user("legal", email="legal@example.com"))
    find(legal, room, "gyang", status=403)
    # "Call started" goes to the call log like any call; the number comes back only to dial.
    r = mine.post(f"{API}/{ward_agent.id}/calls", params={"dial": "true"})
    assert r.status_code == 201, r.text
    assert r.json()["dial"] == PHONES["Ngozi Okafor"]
    assert mine.post(f"{API}/{ward_agent.id}/calls").json()["dial"] is None
    assert other.post(f"{API}/{ward_agent.id}/calls").status_code == 404
    db = room["db"]
    started = db.scalars(select(AuditLog).where(AuditLog.action == "call.started")).all()
    assert len(started) == 2
    assert all("8031250104" not in str(s.details) for s in started)


def test_other_names_found_added_once_in_scope_and_audited(room, make_user, client_as):
    agents(room, make_user)
    db, c = room["db"], room["c"]
    aid = find(c, room, "gyang dung")[0]["agent_id"]
    r = c.post(f"{API}/{aid}/aliases", json={"alias": "  Baba   Gyang "})
    assert r.status_code == 201, r.text
    assert r.json()["alias"] == "Baba Gyang"
    no_full_numbers(r.text)
    again = c.post(f"{API}/{aid}/aliases", json={"alias": "baba gyang"})
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]
    assert db.scalar(select(func.count()).select_from(AgentAlias)) == 1
    added = db.scalars(select(AuditLog).where(AuditLog.action == "agent.alias_added")).all()
    assert len(added) == 1 and added[0].details["alias"] == "Baba Gyang"
    assert c.post(f"{API}/{aid}/aliases", json={"alias": "x" * 81}).status_code == 422
    assert c.post(f"{API}/{aid}/aliases", json={"alias": "   "}).status_code == 422
    # Voice and typed search use it.
    got = find(c, room, "call baba")
    assert names(got)[0] == "Gyang Dung" and got[0]["matched"] == "alias" and got[0]["alias"] == "Baba Gyang"
    # On the Agents list (staff), with the agent.
    listed = c.get(API, params={"election": str(room["gov"].id), "q": "Gyang"}).json()["items"]
    assert [a["alias"] for a in listed[0]["aliases"]] == ["Baba Gyang"]
    # Coordinators: only in their area. Legal: refused.
    pu = room["pus"][K1]
    mine = client_as(make_user("coordinator", email="mine@example.com", scope_lga_id=pu.ward.lga_id))
    other = client_as(make_user("coordinator", email="other@example.com", scope_lga_id=room["pus"][KN].ward.lga_id))
    assert mine.post(f"{API}/{aid}/aliases", json={"alias": "Mallam Gyang"}).status_code == 201
    assert other.post(f"{API}/{aid}/aliases", json={"alias": "Oga"}).status_code == 404
    assert other.get(f"{API}/{aid}/aliases").status_code == 404
    legal = client_as(make_user("legal", email="legal@example.com"))
    assert legal.post(f"{API}/{aid}/aliases", json={"alias": "Oga"}).status_code == 403
    assert [a["alias"] for a in mine.get(f"{API}/{aid}/aliases").json()] == ["Baba Gyang", "Mallam Gyang"]
    # Removing: in scope, audited.
    alias_id = r.json()["id"]
    assert other.delete(f"{API}/{aid}/aliases/{alias_id}").status_code == 404
    assert mine.delete(f"{API}/{aid}/aliases/{alias_id}").status_code == 204
    assert mine.delete(f"{API}/{aid}/aliases/{alias_id}").status_code == 404
    removed = db.scalars(select(AuditLog).where(AuditLog.action == "agent.alias_removed")).all()
    assert len(removed) == 1 and removed[0].details["alias"] == "Baba Gyang"
    assert [a["alias"] for a in c.get(f"{API}/{aid}/aliases").json()] == ["Mallam Gyang"]


def test_executives_never_reach_voice_find_or_other_names(room, make_user, client_as):
    from test_executive import executive

    agents(room, make_user)
    aid = find(room["c"], room, "gyang dung")[0]["agent_id"]
    assert room["c"].post(f"{API}/{aid}/aliases", json={"alias": "Baba Gyang"}).status_code == 201
    _, ex = executive(room, make_user, client_as)
    find(ex, room, "gyang", status=403)
    assert ex.get(f"{API}/{aid}/aliases").status_code == 403
    assert ex.post(f"{API}/{aid}/aliases", json={"alias": "x"}).status_code == 403


def test_the_aliases_migration_goes_down_and_up(room, make_user):
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from app.db.session import SessionLocal
    from test_coalition_agents import _alembic

    room["db"].close()
    cfg = _alembic()
    command.downgrade(cfg, "e6a8c0e2f4b7")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('agent_aliases')")) is None
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('agent_aliases')")) is not None
        admin = s.scalar(text("SELECT id FROM users WHERE email = 'admin@example.com'"))
        add = text("INSERT INTO agent_aliases (id, agent_id, alias, created_by_id) "
                   "VALUES (gen_random_uuid(), :a, :alias, :a)")
        s.execute(add, {"a": admin, "alias": "Mama Ngozi"})
        s.commit()
        # Never the same name twice for an agent, whatever the letter case; never untrimmed or empty.
        for bad in ("MAMA NGOZI", " Mama", ""):
            try:
                s.execute(add, {"a": admin, "alias": bad})
                s.commit()
                raise AssertionError(f"{bad!r} was stored")
            except IntegrityError:
                s.rollback()
