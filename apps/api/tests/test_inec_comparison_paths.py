"""The INEC comparison drills through each election's own path, exactly as the
result pages do (Senate by senatorial district, House of Reps by federal
constituency, State Assembly by state constituency), with the same grouping
and the same rule for which polling units vote. Each unit is in exactly one
status and counted once at every level. Needs a test database, except the
link-code check against the national sheet."""

import csv
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.models.election import ElectionConstituency, ElectionDay, ElectionType
from app.models.geography import FederalConstituency, PollingUnit, SenatorialDistrict, State, StateConstituency
from app.models.inec import ComparisonStatus, InecComparison
from app.models.results import ResultStatus, ResultVersion
from app.services import election_days as days
from app.services import inec_comparison as C
from app.services import national_import as ni
from test_inec_api import local_photo_storage  # noqa: F401
from test_results_national import NC, PARTIES, ROWS, VOTES, add_result

# One more Bassa ward: Bassa is split between two federal constituencies
# (Buji and Rukuba in Jos North/Bassa, Kwall in Jos South/Jos East), and the
# state constituency Jos North North spans two LGAs (Jos North and Bassa).
EXTRA = [["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "JOS NORTH NORTH", "BASSA", "RUKUBA", "PU B3",
          "31-02-03-001", NC]]

MATCH_PU, DIFFERS_PU, WAITING_PU, INEC_ONLY_PU = "31-05-01-001", "31-02-02-001", "31-06-01-001", "31-02-03-001"

PATHS = {
    ElectionType.PRESIDENTIAL: ["nigeria", "zone", "state", "lga", "ward", "polling_unit"],
    ElectionType.GUBERNATORIAL: ["nigeria", "state", "lga", "ward", "polling_unit"],
    ElectionType.SENATORIAL: ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"],
    ElectionType.HOUSE_OF_REPRESENTATIVES: ["nigeria", "zone", "state", "federal_constituency", "lga", "ward",
                                            "polling_unit"],
    ElectionType.STATE_ASSEMBLY: ["nigeria", "state", "state_constituency", "ward", "polling_unit"],
}
# Polling units that vote: the FCT has no governorship or State Assembly
# election and Kogi's governorship is off-cycle.
UNITS = {ElectionType.PRESIDENTIAL: 10, ElectionType.SENATORIAL: 10, ElectionType.HOUSE_OF_REPRESENTATIVES: 10,
         ElectionType.GUBERNATORIAL: 8, ElectionType.STATE_ASSEMBLY: 9}


@pytest.fixture(autouse=True)
def fresh_cache():
    C.clear_cache()
    yield
    C.clear_cache()


@pytest.fixture
def land(db, tmp_path, make_user, client_as):
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(["STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "STATE CONSTITUENCY", "LGA", "Ward", "PU",
               "Delim", "ZONE", "CHECK"])
    for r in [*ROWS, *EXTRA]:
        ws.append(r)
    wb.save(tmp_path / "geo.xlsx")
    rows, _ = ni.read_workbook(tmp_path / "geo.xlsx")
    ni.import_national(db, ni.plan_rows(rows), dry_run=False, progress=lambda m: None)
    days.seed_2027(db, PARTIES, dry_run=False)
    pus = {pu.full_code: pu for pu in db.scalars(select(PollingUnit))}
    elections = {}
    for d in db.scalars(select(ElectionDay)):
        for e in d.elections:
            elections[e.election_type] = e
    admin = make_user("admin", email="admin@example.com", full_name="Ada Admin")
    agent = make_user("agent", phone="+2348030009999", full_name="Agent Synthetic")
    db.commit()
    return {"pus": pus, "e": elections, "admin": admin, "admin_c": client_as(admin), "agent": agent}


def statuses(db, land, election):
    """One unit in each status; the rest have nothing from anyone."""
    now = datetime.now(timezone.utc)
    for code, figures in ((MATCH_PU, "match"), (DIFFERS_PU, "differs")):
        res = add_result(db, land, election, code, ResultStatus.AWAITING_CHECK, VOTES)
        db.add(InecComparison(election_id=election.id, polling_unit_id=land["pus"][code].id,
                              status=ComparisonStatus(figures), figures_status=figures,
                              figures_gap=5 if figures == "differs" else 0,
                              result_version_id=res.current_version_id, computed_at=now,
                              status_changed_at=now))
    add_result(db, land, election, WAITING_PU, ResultStatus.AWAITING_CHECK, VOTES)
    db.add(InecComparison(election_id=election.id, polling_unit_id=land["pus"][INEC_ONLY_PU].id,
                          status=ComparisonStatus.NO_AGENT_RESULT, figures_status="no_agent", computed_at=now,
                          status_changed_at=now))
    db.commit()


def cmp(client, election, level="nigeria", code=None, within=None, status=200):
    params = {"election": str(election.id), "level": level}
    if code:
        params["id"] = code
    if within:
        params["within"] = within
    r = client.get("/api/v1/inec-comparison", params=params)
    assert r.status_code == status, r.text
    return r.json()


def results(client, election, within):
    r = client.get(f"/api/v1/elections/{election.id}/results", params={"within": within})
    assert r.status_code == 200, r.text
    return r.json()


def adds_up(c):
    return c["match"] + c["differs"] + c["waiting"] + c["no_agent"] == c["units"] and c["units"] >= 0


def walk(client, election, path, *, level="nigeria", code=None, within=None, res_within=(), seen=None):
    """Every area of the election, from Nigeria down: the comparison against
    the result pages for the same area. Returns the polling units reached."""
    seen = [] if seen is None else seen
    a = cmp(client, election, level, code, within)
    r = results(client, election, list(res_within))
    here = a["area"]["level"]
    # Following a link lands on that area.
    assert (here, a["area"]["code"], a["area"]["within"]) == (level, code, within)
    assert a["path"] == path and [c["level"] for c in a["crumbs"]] == path[:path.index(here) + 1]
    assert a["child_level"] == path[path.index(here) + 1] == r["child_level"]
    # The four statuses add up; the comparison counts the units the result pages count.
    assert adds_up(a["counts"]) and a["counts"]["units"] == r["area"]["polling_units"]
    if a["child_level"] == "polling_unit":
        assert sorted(c["code"] for c in a["children"]) == sorted(c["code"] for c in r["children"])
        assert all(c["level"] == "polling_unit" for c in a["children"])
        seen.extend(c["code"] for c in a["children"])
        return seen
    assert sum(ch["counts"]["units"] for ch in a["children"]) == a["counts"]["units"]
    by_name = {c["name"].lower(): c for c in r["children"]}
    assert sorted(by_name) == sorted(ch["name"].lower() for ch in a["children"])
    for ch in a["children"]:
        assert ch["level"] == a["child_level"] and adds_up(ch["counts"])
        twin = by_name[ch["name"].lower()]
        assert ch["counts"]["units"] == twin["figures"]["polling_units"]
        walk(client, election, path, level=ch["level"], code=ch["code"], within=ch["within"],
             res_within=(*res_within, f"{twin['level']}:{twin['id']}"), seen=seen)
    return seen


@pytest.mark.parametrize("kind", list(PATHS), ids=lambda k: k.value.lower())
def test_each_election_drills_its_own_path_and_every_unit_counts_once(db, land, kind):
    election = land["e"][kind]
    statuses(db, land, election)
    top = cmp(land["admin_c"], election)
    c = top["counts"]
    assert c["units"] == UNITS[kind]
    assert (c["match"], c["differs"], c["waiting"]) == (1, 1, 1) and adds_up(c)
    seen = walk(land["admin_c"], election, PATHS[kind])
    # Each unit is reached once, down exactly one line of areas.
    assert len(seen) == len(set(seen)) == UNITS[kind]
    assert "official" in top["notice"] and "agent-reported" in top["notice"]


def test_governorship_has_no_zone_level(db, land):
    gov = land["e"][ElectionType.GUBERNATORIAL]
    top = cmp(land["admin_c"], gov)
    assert top["child_level"] == "state" and top["child_title"] == "States"
    assert [ch["name"] for ch in top["children"]] == ["Kano", "Plateau"]
    assert cmp(land["admin_c"], gov, "zone", "NC", status=422)["detail"].startswith("Geopolitical zone is not a level")
    # The states without this election are listed, not counted.
    assert {m["name"]: m["reason"][:9] for m in top["not_contested"]} == {"FCT": "The FCT h", "Kogi": "Off-cycle"}


def test_senate_districts_are_grouped_under_their_state(db, land):
    senate = land["e"][ElectionType.SENATORIAL]
    nc = cmp(land["admin_c"], senate, "zone", "NC")
    assert nc["child_level"] == "senatorial_district" and nc["child_title"] == "Senatorial districts"
    assert {ch["name"]: (ch["code"], ch["state_name"], ch["sub"]) for ch in nc["children"]} == {
        "Plateau North": ("31-plateau-north", "Plateau", "3 local governments"),
        "Kogi East": ("22-kogi-east", "Kogi", "1 local government"),
        "FCT": ("37-fct", "FCT", "1 local government"),
    }
    district = cmp(land["admin_c"], senate, "senatorial_district", "31-plateau-north")
    assert [c["level"] for c in district["crumbs"]] == ["nigeria", "zone", "senatorial_district"]
    assert district["area"]["state"] == "Plateau" and district["area"]["zone"] == "North Central"
    # A district page checks INEC for its state: no scope of its own.
    assert district["check"]["scope"] == "state" and district["check"]["code"] == "31"


def test_a_reps_constituency_crossing_lgas_and_an_lga_split_between_two(db, land):
    reps = land["e"][ElectionType.HOUSE_OF_REPRESENTATIVES]
    statuses(db, land, reps)
    admin = land["admin_c"]
    plateau = cmp(admin, reps, "state", "31")
    assert plateau["child_title"] == "Federal constituencies (House of Reps)"
    assert {ch["code"]: ch["counts"]["units"] for ch in plateau["children"]} == {
        "31-jos-north-bassa": 4, "31-jos-south-jos-east": 3}
    # Jos South/Jos East crosses two LGAs and holds only Kwall of Bassa: "part of LGA".
    jse = cmp(admin, reps, "federal_constituency", "31-jos-south-jos-east")
    lgas = {ch["name"]: ch for ch in jse["children"]}
    assert {n: (ch["partial"], ch["counts"]["units"], ch["within"]) for n, ch in lgas.items()} == {
        "Bassa": (True, 1, "31-jos-south-jos-east"), "Jos South": (False, 2, "31-jos-south-jos-east")}
    assert lgas["Bassa"]["counts"]["differs"] == 1
    # The same LGA opened from each constituency shows only that constituency's wards.
    bassa_jse = cmp(admin, reps, "lga", "31-02", within="31-jos-south-jos-east")
    assert [w["code"] for w in bassa_jse["children"]] == ["31-02-02"]
    assert bassa_jse["crumbs"][-1] == {"level": "lga", "code": "31-02", "name": "Bassa",
                                       "within": "31-jos-south-jos-east"}
    bassa_jnb = cmp(admin, reps, "lga", "31-02", within="31-jos-north-bassa")
    assert sorted(w["code"] for w in bassa_jnb["children"]) == ["31-02-01", "31-02-03"]
    assert bassa_jnb["counts"]["units"] + bassa_jse["counts"]["units"] == 3
    # A split LGA must be opened from a constituency; one that is not split needs none.
    assert "split between federal constituencies" in cmp(admin, reps, "lga", "31-02", status=422)["detail"]
    js = cmp(admin, reps, "lga", "31-06")
    assert js["area"]["within"] == "31-jos-south-jos-east" and js["counts"]["units"] == 2
    assert cmp(admin, reps, "lga", "31-02", within="20-kano-municipal", status=404)["detail"] == (
        "This local government is not in that federal constituency.")


def test_a_state_assembly_constituency_spanning_two_lgas_and_the_fct(db, land):
    sha = land["e"][ElectionType.STATE_ASSEMBLY]
    statuses(db, land, sha)
    admin = land["admin_c"]
    top = cmp(admin, sha)
    assert "FCT" not in [ch["name"] for ch in top["children"]]  # no State Assembly in the FCT
    plateau = cmp(admin, sha, "state", "31")
    assert plateau["child_level"] == "state_constituency"
    jnn = cmp(admin, sha, "state_constituency", "31-jos-north-north")
    # Wards from both LGAs, straight under the constituency (no LGA level).
    assert [c["level"] for c in jnn["crumbs"]] == ["nigeria", "state", "state_constituency"]
    assert sorted(w["code"] for w in jnn["children"]) == ["31-02-03", "31-05-01"]
    assert jnn["counts"]["units"] == 3 and jnn["counts"]["match"] == 1 and jnn["counts"]["no_agent"] == 2
    # An FCT unit is never counted, and has no page in this election.
    assert cmp(admin, sha, "state", "37", status=404)
    r = admin.get("/api/v1/inec-comparison/units/37-01-01-001", params={"election": str(sha.id)})
    assert r.status_code == 404
    assert cmp(admin, sha, "lga", "31-02", status=422)["detail"].startswith("Local government is not a level")


def test_left_out_and_not_contested_areas_are_shown_and_not_counted(db, land):
    senate, gov = land["e"][ElectionType.SENATORIAL], land["e"][ElectionType.GUBERNATORIAL]
    statuses(db, land, senate)
    kano_district = db.scalar(select(ElectionConstituency).where(
        ElectionConstituency.election_id == senate.id,
        ElectionConstituency.senatorial_district_id == land["pus"]["20-24-01-001"].ward.lga.senatorial_district_id))
    days.leave_out(db, senate, kano_district.id, "INEC postponed the election here", actor_id=land["admin"].id)
    db.commit()
    top = cmp(land["admin_c"], senate)
    assert [ch["name"] for ch in top["children"]] == ["North Central"] and top["counts"]["units"] == 9
    nw = cmp(land["admin_c"], senate, "zone", "NW")
    assert nw["children"] == [] and nw["counts"]["units"] == 0
    assert nw["left_out"] == [{"level": "senatorial_district", "name": "Kano Central",
                               "reason": "INEC postponed the election here", "state_name": "Kano"}]
    kano = db.scalar(select(ElectionConstituency).where(
        ElectionConstituency.election_id == gov.id,
        ElectionConstituency.state_id == land["pus"]["20-24-01-001"].ward.lga.state_id))
    days.leave_out(db, gov, kano.id, "Court order", actor_id=land["admin"].id)
    db.commit()
    g = cmp(land["admin_c"], gov)
    assert [ch["name"] for ch in g["children"]] == ["Plateau"] and g["counts"]["units"] == 7
    assert [(m["name"], m["reason"]) for m in g["left_out"]] == [("Kano", "Court order")]
    assert sorted(m["name"] for m in g["not_contested"]) == ["FCT", "Kogi"]


def test_constituency_codes_round_trip_and_unknown_ones_are_not_found(db, land):
    for table, level in ((SenatorialDistrict, "senatorial_district"), (FederalConstituency, "federal_constituency"),
                         (StateConstituency, "state_constituency")):
        for area in db.scalars(select(table)):
            state = db.get(State, area.state_id)
            code = C.constituency_code(state.code, area.name)
            assert C.find_constituency(db, level, code).id == area.id
            assert C.find_constituency(db, level, code.upper()).id == area.id
    reps, pres = land["e"][ElectionType.HOUSE_OF_REPRESENTATIVES], land["e"][ElectionType.PRESIDENTIAL]
    assert cmp(land["admin_c"], reps, "federal_constituency", "31-nowhere", status=404)["detail"] == (
        "Federal constituency not found.")
    assert cmp(land["admin_c"], reps, "federal_constituency", "99-jos-north-bassa", status=404)
    detail = cmp(land["admin_c"], pres, "senatorial_district", "31-plateau-north", status=422)["detail"]
    assert detail.startswith("Senatorial district is not a level of this election (Nigeria > Geopolitical zone")


def test_an_lga_coordinator_in_a_split_lga_never_sees_another_lgas_units(db, land, make_user, client_as):
    reps = land["e"][ElectionType.HOUSE_OF_REPRESENTATIVES]
    statuses(db, land, reps)
    bassa = land["pus"]["31-02-01-001"].ward.lga_id
    coord = client_as(make_user("coordinator", email="bassa@example.com", scope_lga_id=bassa))
    top = cmp(coord, reps)
    # Bassa is in two constituencies, so they start at Plateau (as the result pages).
    assert top["moved_home"] is True and top["area"]["level"] == "state" and top["area"]["code"] == "31"
    assert top["counts"]["units"] == 3 and top["left_out"] == []
    assert {ch["code"]: ch["counts"]["units"] for ch in top["children"]} == {
        "31-jos-north-bassa": 2, "31-jos-south-jos-east": 1}
    jnb = cmp(coord, reps, "federal_constituency", "31-jos-north-bassa")
    assert [ch["name"] for ch in jnb["children"]] == ["Bassa"]  # never Jos North
    assert jnb["counts"]["units"] == 2 and jnb["counts"]["match"] == 0  # the Jos North match is not theirs
    # Jos North's ward is inside their starting area but holds none of their units: not found.
    assert "outside your area" in cmp(coord, reps, "ward", "31-05-01", status=404)["detail"]
    assert "outside your area" in cmp(coord, reps, "lga", "31-05", within="31-jos-north-bassa", status=404)["detail"]
    # Somewhere above or beside their area (Kano) lands on their own area again.
    other = cmp(coord, reps, "state", "20")
    assert other["moved_home"] is True and other["area"]["code"] == "31" and other["counts"]["units"] == 3


@pytest.mark.parametrize("kind,levels", [
    (ElectionType.PRESIDENTIAL, ["nigeria", "zone", "state", "lga", "ward", "polling_unit"]),
    (ElectionType.GUBERNATORIAL, ["nigeria", "state", "lga", "ward", "polling_unit"]),
    (ElectionType.SENATORIAL, ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"]),
    (ElectionType.HOUSE_OF_REPRESENTATIVES,
     ["nigeria", "zone", "state", "federal_constituency", "lga", "ward", "polling_unit"]),
    (ElectionType.STATE_ASSEMBLY, ["nigeria", "state", "state_constituency", "ward", "polling_unit"]),
], ids=lambda v: v.value.lower() if isinstance(v, ElectionType) else "")
def test_a_units_breadcrumb_follows_the_elections_path(db, land, local_photo_storage, kind, levels):
    election = land["e"][kind]
    statuses(db, land, election)
    r = land["admin_c"].get(f"/api/v1/inec-comparison/units/{DIFFERS_PU}", params={"election": str(election.id)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["level"] for c in body["crumbs"]] == levels
    by_level = {c["level"]: c for c in body["crumbs"]}
    if "federal_constituency" in by_level:
        assert by_level["federal_constituency"]["code"] == "31-jos-south-jos-east"
        assert by_level["lga"]["within"] == "31-jos-south-jos-east"
    if "state_constituency" in by_level:
        assert by_level["state_constituency"]["name"] == "Bassa"
    # Named directly, whatever the path.
    pu = body["polling_unit"]
    assert (pu["ward"], pu["ward_code"], pu["lga"], pu["state"], pu["zone"]) == (
        "Kwall", "31-02-02", "Bassa", "Plateau", "North Central")
    assert body["status"] == "differs"


def test_constituency_codes_are_unique_within_each_state_across_the_national_sheet():
    """A boundary change that makes two codes the same in one state fails here,
    not as a broken link."""
    sheet = Path(__file__).parents[1] / "seed" / "national" / "polling-units.csv"
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    with sheet.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            state = row["Delim"].strip().split("-")[0]
            for col, level in (("SENATORIAL DISTRICT", "sd"), ("FEDERAL CONSTITUENCY", "fc"),
                               ("STATE CONSTITUENCY", "sc")):
                if row[col].strip():
                    names[(state, level)].add(row[col].strip().upper())
    clashes, total = [], 0
    for (state, level), found in names.items():
        codes: dict[str, str] = {}
        for name in found:
            total += 1
            code = C.constituency_code(state, name)
            assert C.name_slug(name), name
            if code in codes:
                clashes.append((state, level, codes[code], name))
            codes[code] = name
    assert not clashes, clashes
    assert total > 1400  # 109 districts, 360 federal and ~1,000 state constituencies


def test_comparison_never_changes_a_figure_on_any_path(db, land):
    reps = land["e"][ElectionType.HOUSE_OF_REPRESENTATIVES]
    statuses(db, land, reps)
    before = [(v.id, v.figures, v.status) for v in db.scalars(
        select(ResultVersion).where(ResultVersion.election_id == reps.id).order_by(ResultVersion.id))]
    walk(land["admin_c"], reps, PATHS[ElectionType.HOUSE_OF_REPRESENTATIVES])
    db.expire_all()
    after = [(v.id, v.figures, v.status) for v in db.scalars(
        select(ResultVersion).where(ResultVersion.election_id == reps.id).order_by(ResultVersion.id))]
    assert before == after and len(after) == 3
