"""Loose matching for voice and typed calling (spec 8.22): pure functions,
no database. The browser mishears Nigerian names; a sound-alike key and
spelling similarity still find them."""

import uuid

import pytest

from app.services import voice_match as vm

NAMES = ["Gyang Dung", "Dauda Musa", "Pwajok Dakwak", "Ngozi Okafor", "Nanle Bitrus", "Mary Johnson",
         "Peter Davou", "Garba Danjuma", "Michael Brown", "Grace Pam", "Daniel Gwom", "Danladi Yakubu"]


def cands():
    return [vm.Candidate(uuid.uuid4(), n, "polling_unit", uuid.uuid4(), f"31-12-02-{i:03d}", f"UNIT {i} PRI. SCH.",
                         uuid.uuid4(), None, uuid.uuid4()) for i, n in enumerate(NAMES, 1)]


def best(said, cs=None, near=None):
    q = vm.parse(said)
    got = vm.rank(cs or cands(), [q] if q else [], near)
    return got


@pytest.mark.parametrize(("said", "name"), [
    ("call gang", "Gyang Dung"), ("doda", "Dauda Musa"), ("call pwa jock", "Pwajok Dakwak"),
    ("ngozie", "Ngozi Okafor"), ("call nanlay", "Nanle Bitrus"),
    ("marie jonson", "Mary Johnson"), ("micheal", "Michael Brown"), ("gras pam", "Grace Pam"),
    ("Call Peter.", "Peter Davou"), ("dau", "Dauda Musa"),
])
def test_misheard_names_still_find_the_agent_first(said, name):
    got = best(said)
    assert got and got[0].candidate.name == name, [(m.candidate.name, m.score) for m in got]
    assert got[0].score >= 80


def test_sound_pairs_are_one_sound():
    assert vm.sound_key("Gyang") == vm.sound_key("gang")
    assert vm.sound_key("Dauda") == vm.sound_key("doda")
    assert vm.sound_key("Dhalatu") == vm.sound_key("dalatu")
    assert vm.sound_key("Philip") == vm.sound_key("filip")
    assert vm.sound_key("Kwande") == vm.sound_key("quande")
    assert vm.sound_key("Chinedu") == vm.sound_key("cinedu")
    assert vm.sound_key("Bello") == vm.sound_key("belo")


def test_nothing_close_is_offered():
    assert best("xyzzy") == []
    assert vm.parse("call") is None
    assert vm.parse("call polling unit") is None


def test_codes_spoken_as_digits_or_words():
    cs = cands()
    for said in ("call polling unit 31 12 02 003", "31-12-02-003", "031-12-02-003",
                 "polling unit three one one two zero two zero zero three"):
        got = best(said, cs)
        assert got[0].candidate.pu_code == "31-12-02-003" and got[0].score == 100, said
        assert got[0].matched == "pu_code"
    q = vm.parse("call zero zero six")
    assert q is not None and q.digits == "006"
    got = vm.rank(cs, [q])
    assert [m.candidate.pu_code for m in got] == ["31-12-02-006"]


def test_near_ranks_the_area_on_screen_first():
    cs = cands()
    twin = vm.Candidate(uuid.uuid4(), "Gyang Dung", "polling_unit", uuid.uuid4(), "31-15-01-006", "X",
                        uuid.uuid4(), None, uuid.uuid4())
    cs.append(twin)
    got = best("gyang", cs, vm.Near("ward", str(twin.ward_id)))
    assert got[0].candidate is twin and got[0].in_area
    # "call 006" on a ward screen: the 006 in that ward, well above the other.
    got = best("call 006", cs, vm.Near("ward", str(twin.ward_id)))
    assert got[0].candidate is twin and got[0].score == 100 and got[1].score == 70


def test_alternatives_count_and_the_best_one_wins():
    cs = cands()
    alts = [vm.parse(s) for s in ("call gang dung", "call gun", "call young")]
    got = vm.rank(cs, alts)
    assert got[0].candidate.name == "Gyang Dung" and got[0].score == 100


def test_other_names_are_searched():
    cs = cands()
    cs[3].aliases.append("Mama Ngozi")
    got = best("call mama", cs)
    assert got[0].candidate.name == "Ngozi Okafor" and got[0].matched == "alias" and got[0].alias == "Mama Ngozi"


def test_at_most_three():
    assert len(best("da")) <= 3
