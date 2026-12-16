"""National areas import: model links, held rows, re-runs, Plateau matching,
the FCT, constituencies that cross boundaries, and moving wards into a new
state constituency (needs a test database)."""

import json
from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.models.agents import AuditLog
from app.models.geography import (
    LGA,
    FederalConstituency,
    GeopoliticalZone,
    PollingUnit,
    SenatorialDistrict,
    State,
    StateConstituency,
    Ward,
)
from app.models.results import Result
from app.services import national_import as ni
from app.services.agents import active_assignment_for_pu, assign
from app.services.elections import load_election

SAMPLE = json.loads((Path(__file__).parent / "sample-data" / "test-election.json").read_text(encoding="utf-8"))
HEADER = ["STATE", "SENATORIAL DISTRICT", "FEDERAL CONSTITUENCY", "STATE CONSTITUENCY", "LGA", "Ward", "PU",
          "Delim", "ZONE", "CHECK"]
SHARED = "Code shared with another polling unit: confirm the correct code with INEC before import."
LETTERED = "Lettered code: not in INEC's 2021 list of 176,846; confirm it is a newer polling unit."
ABAKALIKI = ("Ward is in Ebonyi LGA but its state constituency says Abakaliki North (an Abakaliki LGA "
             "constituency). Probably Ebonyi North East or North West: confirm.")


def row(state, district, federal, assembly, lga, ward, pu, code, zone, check=None):
    r = [state, district, federal, assembly, lga, ward, pu, code, zone]
    return r + [check] if check else r  # like the real sheet: CHECK is often missing


ROWS = [
    # Plateau: the codes the test fixture (geo) already holds, with an agent and a result.
    row("PLATEAU", "PLATEAU SOUTH", "MIKANG/QUA’AN PAN/SHENDAM", "MIKANG", "MIKANG", "GARKAWA CENTRAL",
        "GARKAWA CENTRAL PRIMARY SCHOOL", "31-12-02-006", "NORTH CENTRAL"),
    row("PLATEAU", "PLATEAU SOUTH", "MIKANG/QUA’AN PAN/SHENDAM", "MIKANG", "MIKANG", "GARKAWA CENTRAL",
        "Garkawa Central Market", "31-12-02-007", "NORTH CENTRAL"),
    row("PLATEAU", "PLATEAU SOUTH", "MIKANG/QUA'AN PAN/SHENDAM", "MIKANG", "MIKANG", "GARKAWA NORTH",
        "Garkawa North Pri. Sch.", "31-12-01-001", "NORTH CENTRAL"),
    row("PLATEAU", "PLATEAU NORTH", "BARKIN LADI/RIYOM", "BARKIN LADI", "BARIKIN LADI", "BARAKIN LADI",
        "KATAKO", "31-01-01-001", "NORTH CENTRAL"),
    # Kwara: one federal constituency across two senatorial districts.
    row("KWARA", "KWARA CENTRAL", "IFELODUN/OFFA/OYUN", "IFELODUN I", "IFELODUN", "IDOFIAN I",
        "IDOFIAN MARKET", "24-08-01-001", "NORTH CENTRAL"),
    row("KWARA", "KWARA SOUTH", "IFELODUN/OFFA/OYUN", "OFFA", "OFFA", "BALOGUN I",
        "OFFA TOWN HALL", "24-12-01-001", "NORTH CENTRAL"),
    # Osun: one state constituency across two LGAs.
    row("OSUN", "OSUN CENTRAL", "BORIPE/BOLUWADURO/IFEDAYO", "BORIPE/BOLUWADURO", "BORIPE", "IREE I",
        "IREE TOWN HALL", "30-07-01-001", "SOUTH WEST"),
    row("OSUN", "OSUN CENTRAL", "BORIPE/BOLUWADURO/IFEDAYO", "BORIPE/BOLUWADURO", "BOLUWADURO", "OTAN AYEGBAJU I",
        "OTAN MARKET", "30-05-01-001", "SOUTH WEST"),
    # FCT: no state constituency.
    row("FCT", "FCT", "ABAJI/GWAGWALADA/KWALI/KUJE", None, "ABAJI", "ABAJI CENTRAL",
        "ABAJI TOWN HALL", "37-01-01-001", "NORTH CENTRAL"),
    row("FCT", "FCT", "ABAJI/GWAGWALADA/KWALI/KUJE", None, "ABAJI", "ABAJI CENTRAL",
        "NEW ESTATE", "37-01-01-001A", "NORTH CENTRAL", LETTERED),
    # Adamawa: two polling units that share a code: the first is imported (to confirm), the second held.
    row("ADAMAWA", "ADAMAWA NORTH", "HONG/GOMBI", "HONG", "HONG", "BANGSHIKA",
        "DUMDE III", "02-07-01-015", "NORTH EAST", SHARED),
    row("ADAMAWA", "ADAMAWA NORTH", "HONG/GOMBI", "HONG", "HONG", "BANGSHIKA",
        "NEGADANYA", "02-07-01-015", "NORTH EAST", SHARED),
    # Ebonyi: imported, but listed for confirmation.
    row("EBONYI", "EBONYI NORTH", "ABAKALIKI/IZZI", "ABAKALIKI NORTH", "EBONYI", "AGALEGU",
        "AGALEGU SCHOOL", "11-05-01-001", "SOUTH EAST", ABAKALIKI),
]


def workbook(tmp_path, rows=ROWS) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    path = tmp_path / "national.xlsx"
    wb.save(path)
    return path


def run(db, tmp_path, rows=ROWS, dry_run=False):
    read, _ = ni.read_workbook(workbook(tmp_path, rows))
    plan = ni.plan_rows(read)
    return ni.import_national(db, plan, dry_run=dry_run, batch_size=2, progress=lambda m: None, source="test")


def count(db, model) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def ward(db, state_code, lga_code, ward_code) -> Ward:
    db.expire_all()
    return db.scalar(select(Ward).join(LGA).join(State).where(
        State.code == state_code, LGA.code == lga_code, Ward.code == ward_code))


@pytest.fixture
def plateau(db, geo, make_user):
    """The test Plateau (geo) with an agent on 31-12-02-006 and a result there."""
    load_election(db, SAMPLE, actor_id=None)
    admin = make_user("admin", email="admin@example.com")
    agent = make_user("agent", phone="+2348030000041", full_name="Agent One")
    pu = geo["31-12-02-006"]
    assign(db, agent, pu, actor_id=admin.id)
    from app.services.elections import current_election
    result = Result(election_id=current_election(db).id, polling_unit_id=pu.id)
    db.add(result)
    db.commit()
    return {"pu": pu, "agent": agent, "result": result}


# --- The model links ------------------------------------------------------------------------


def test_zones_states_areas_and_ward_links(db, tmp_path):
    plan = run(db, tmp_path)
    assert plan.problems == []
    assert count(db, GeopoliticalZone) == 6
    kwara = db.scalar(select(State).where(State.code == "24"))
    assert (kwara.name, kwara.zone.code) == ("KWARA", "NC")
    w = ward(db, "24", "08", "01")
    assert w.lga.name == "IFELODUN" and w.lga.state_id == kwara.id
    assert w.federal_constituency.name == "IFELODUN/OFFA/OYUN" and w.federal_constituency.state_id == kwara.id
    assert w.state_constituency.name == "IFELODUN I" and w.state_constituency.state_id == kwara.id
    assert w.lga.senatorial_district.name == "KWARA CENTRAL"
    pu = db.scalar(select(PollingUnit).where(PollingUnit.full_code == "24-08-01-001"))
    assert (pu.code, pu.ward_id, pu.name) == ("001", w.id, "IDOFIAN MARKET")


def test_codes_stay_text_with_leading_zeros(db, tmp_path):
    run(db, tmp_path)
    codes = set(db.scalars(select(PollingUnit.full_code)))
    assert {"02-07-01-015", "11-05-01-001"} <= codes and "37-01-01-001A" not in codes
    assert all(isinstance(c, str) and len(c) == 12 for c in codes)
    assert db.scalar(select(LGA.code).where(LGA.name == "BOLUWADURO")) == "05"


# --- Held rows and rows to confirm --------------------------------------------------------------


def test_a_shared_code_imports_its_first_row_and_holds_the_rest(db, tmp_path):
    plan = run(db, tmp_path)
    held = sorted((h.row.code, h.row.pu, h.reason) for h in plan.held)
    assert held == [("02-07-01-015", "NEGADANYA", ni.HELD_SHARED), ("37-01-01-001A", "NEW ESTATE", ni.HELD_LETTERED)]
    # The first row with the shared code is imported, and listed to confirm with INEC.
    pu = db.scalar(select(PollingUnit).where(PollingUnit.full_code == "02-07-01-015"))
    assert pu is not None and pu.name == "DUMDE III"
    assert [(c.row.code, c.row.pu, c.reason) for c in plan.confirm if c.row.code == "02-07-01-015"] == [
        ("02-07-01-015", "DUMDE III", "code shared: confirm with INEC")]
    assert db.scalar(select(func.count()).select_from(PollingUnit).where(PollingUnit.full_code == "37-01-01-001A")) == 0
    files = ni.write_reports(tmp_path / "report", plan, None, dry_run=False, seconds=1.0)
    held_csv = (tmp_path / "report" / "held-rows.csv").read_text(encoding="utf-8")
    assert held_csv.count("02-07-01-015") == 1 and "NEGADANYA" in held_csv and "37-01-01-001A" in held_csv
    confirm_csv = (tmp_path / "report" / "needs-confirmation.csv").read_text(encoding="utf-8")
    assert "DUMDE III" in confirm_csv and "code shared: confirm with INEC" in confirm_csv
    assert any(f.name == "report.md" for f in files)


def test_ebonyi_abakaliki_north_rows_are_imported_and_listed_for_confirmation(db, tmp_path):
    plan = run(db, tmp_path)
    assert [(c.row.code, c.reason) for c in plan.confirm if c.row.state == "EBONYI"] == [
        ("11-05-01-001", ni.CONFIRM_ABAKALIKI)]
    assert ward(db, "11", "05", "01").state_constituency.name == "ABAKALIKI NORTH"
    ni.write_reports(tmp_path / "report", plan, None, dry_run=False, seconds=1.0)
    assert "11-05-01-001" in (tmp_path / "report" / "needs-confirmation.csv").read_text(encoding="utf-8")


# --- Re-running -----------------------------------------------------------------------------------


def test_running_again_creates_nothing(db, tmp_path):
    run(db, tmp_path)
    before = {m.__name__: count(db, m) for m in (State, SenatorialDistrict, FederalConstituency, StateConstituency,
                                                  LGA, Ward, PollingUnit, GeopoliticalZone)}
    again = run(db, tmp_path)
    after = {m.__name__: count(db, m) for m in (State, SenatorialDistrict, FederalConstituency, StateConstituency,
                                                 LGA, Ward, PollingUnit, GeopoliticalZone)}
    assert after == before
    assert again.creates.get("polling_units") == 0 and sum(again.creates.values()) == 0
    assert again.changes == []
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "geography.national_import")) == 2


def test_a_dry_run_writes_nothing(db, tmp_path):
    plan = run(db, tmp_path, dry_run=True)
    assert plan.creates["polling_units"] == 11 and count(db, PollingUnit) == 0 and count(db, State) == 0


# --- Plateau: existing polling units keep everything ----------------------------------------------


def test_existing_plateau_polling_units_keep_their_agent_and_results(db, tmp_path, plateau):
    pu_id, agent = plateau["pu"].id, plateau["agent"]
    plan = run(db, tmp_path)
    db.expire_all()
    pu = db.scalar(select(PollingUnit).where(PollingUnit.full_code == "31-12-02-006"))
    assert pu.id == pu_id  # matched by code, not created again
    assert pu.name == "GARKAWA CENTRAL PRIMARY SCHOOL"
    held_by = active_assignment_for_pu(db, pu.id, None)
    assert held_by is not None and held_by.agent_id == agent.id
    assert db.scalar(select(func.count()).select_from(Result).where(Result.polling_unit_id == pu.id)) == 1
    # Each change to an existing record is listed; case-only differences are left alone.
    assert [(c.kind, c.key, c.field) for c in plan.changes if c.kind == "polling_unit"] == [
        ("polling_unit", "31-12-02-006", "name")]
    assert plan.case_only["lga"] == 1  # "Mikang" in the database, "MIKANG" in the sheet
    assert db.scalar(select(State).where(State.code == "31")).zone.code == "NC"
    # Plateau's wards now have their constituencies; the curly quote is the same name.
    w = ward(db, "31", "12", "01")
    assert w.federal_constituency.name == "MIKANG/QUA'AN PAN/SHENDAM" and w.state_constituency.name == "MIKANG"
    assert db.scalar(select(func.count()).select_from(FederalConstituency).where(
        FederalConstituency.name.like("MIKANG%"))) == 1


def test_barikin_ladi_is_imported_with_inecs_spelling(db, tmp_path, geo):
    plateau = db.scalar(select(State).where(State.code == "31"))
    db.add(LGA(state_id=plateau.id, code="01", name="BARIKIN LADI"))
    db.commit()
    plan = run(db, tmp_path)
    assert db.scalar(select(LGA.name).where(LGA.state_id == plateau.id, LGA.code == "01")) == "BARKIN LADI"
    assert [(c.was, c.now) for c in plan.spelling] == [("BARIKIN LADI", "BARKIN LADI")]
    assert ("lga", "name", "BARIKIN LADI", "BARKIN LADI", "INEC's spelling") in [
        (c.kind, c.field, c.was, c.now, c.why) for c in plan.changes]


# --- The FCT and constituencies that cross boundaries ----------------------------------------------


def test_the_fct_has_no_state_constituency(db, tmp_path):
    run(db, tmp_path)
    w = ward(db, "37", "01", "01")
    assert w.state_constituency_id is None and w.federal_constituency.name == "ABAJI/GWAGWALADA/KWALI/KUJE"
    fct = db.scalar(select(State).where(State.name == "FCT"))
    assert db.scalar(select(func.count()).select_from(StateConstituency).where(StateConstituency.state_id == fct.id)) == 0


def test_a_missing_state_constituency_outside_the_fct_stops_the_import(db, tmp_path):
    bad = [row("KWARA", "KWARA SOUTH", "IFELODUN/OFFA/OYUN", None, "OFFA", "BALOGUN I", "X", "24-12-01-002",
               "NORTH CENTRAL")]
    read, _ = ni.read_workbook(workbook(tmp_path, bad))
    plan = ni.plan_rows(read)
    assert [why for _, why in plan.problems] == ["State constituency missing"]
    with pytest.raises(ValueError, match="hierarchy"):
        ni.import_national(db, plan, dry_run=False, progress=lambda m: None)
    assert count(db, PollingUnit) == 0


def test_a_ward_in_two_federal_constituencies_is_a_problem(db, tmp_path):
    rows = [*ROWS[4:6], row("KWARA", "KWARA CENTRAL", "ILORIN EAST/SOUTH", "IFELODUN I", "IFELODUN", "IDOFIAN I",
                            "SECOND", "24-08-01-002", "NORTH CENTRAL")]
    read, _ = ni.read_workbook(workbook(tmp_path, rows))
    plan = ni.plan_rows(read)
    assert any("more than one federal constituency" in why for _, why in plan.problems)


def test_a_federal_constituency_may_cross_senatorial_districts(db, tmp_path):
    plan = run(db, tmp_path)
    assert plan.problems == []
    ifelodun, offa = ward(db, "24", "08", "01"), ward(db, "24", "12", "01")
    assert ifelodun.federal_constituency_id == offa.federal_constituency_id
    assert ifelodun.lga.senatorial_district_id != offa.lga.senatorial_district_id
    valid = ni.validation(db, [])
    crossing = valid["crossing"]["federal constituencies in more than one senatorial district"]
    assert ("IFELODUN/OFFA/OYUN", "KWARA", 2) in crossing
    assert ("BORIPE/BOLUWADURO", "OSUN", 2) in valid["crossing"]["state constituencies in more than one LGA"]
    assert all(n == 0 for n in valid["checks"].values()), valid["checks"]
    # The LGA keeps the whole-LGA link only when it is all in one constituency.
    assert ifelodun.lga.federal_constituency_id == ifelodun.federal_constituency_id


# --- Assembly seats: a new state constituency --------------------------------------------------------


def test_moving_wards_into_a_new_state_constituency(db, tmp_path):
    run(db, tmp_path)
    osun = db.scalar(select(State).where(State.name == "OSUN"))
    dry = ni.move_wards_to_new_constituency(db, state_code="30", name="Boluwaduro  II",
                                            ward_codes=["30-05-01"], dry_run=True)
    assert dry.created and [w.code for w, _ in dry.moves] == ["01"]
    assert ward(db, "30", "05", "01").state_constituency.name == "BORIPE/BOLUWADURO"  # nothing written
    done = ni.move_wards_to_new_constituency(db, state_code="30", name="Boluwaduro  II",
                                             ward_codes=["30-05-01"], dry_run=False)
    assert done.created and done.name == "BOLUWADURO II"
    moved = ward(db, "30", "05", "01")
    assert moved.state_constituency.name == "BOLUWADURO II" and moved.state_constituency.state_id == osun.id
    assert ward(db, "30", "07", "01").state_constituency.name == "BORIPE/BOLUWADURO"  # the other ward stays
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.action.like("geography.%")))]
    assert "geography.state_constituency_created" in actions and "geography.wards_moved" in actions
    moved_audit = db.scalar(select(AuditLog).where(AuditLog.action == "geography.wards_moved"))
    assert moved_audit.details["wards"] == [{"code": "30-05-01", "name": "OTAN AYEGBAJU I", "from": "BORIPE/BOLUWADURO"}]
    # Again with the same name: uses the seat that now exists.
    again = ni.move_wards_to_new_constituency(db, state_code="30", name="BOLUWADURO II",
                                              ward_codes=["30-05-01"], dry_run=False)
    assert again.created is False
    assert db.scalar(select(func.count()).select_from(StateConstituency).where(
        StateConstituency.name == "BOLUWADURO II")) == 1


@pytest.mark.parametrize(("state", "wards", "message"), [
    ("37", ["37-01-01"], "FCT"),
    ("30", ["30-99-01"], "No ward"),
    ("30", ["24-08-01"], "not 30-LL-WW"),
    ("99", ["99-01-01"], "No state"),
])
def test_moving_wards_refuses_what_does_not_fit(db, tmp_path, state, wards, message):
    run(db, tmp_path)
    with pytest.raises(ValueError, match=message):
        ni.move_wards_to_new_constituency(db, state_code=state, name="NEW SEAT", ward_codes=wards, dry_run=False)


# --- Names: INEC's wins, keyed by state ---------------------------------------------------------------

MUNICIPAL_ROWS = [
    row("FCT", "FCT", "MUNICIPAL/BWARI", None, "MUNICIPAL", "CITY CENTRE", "AREA 10 MARKET", "37-06-01-001", "NORTH CENTRAL"),
    row("KANO", "KANO CENTRAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "KANO MUNICIPAL", "CHEDI", "CHEDI PRY SCH",
        "20-24-01-001", "NORTH WEST"),
    row("IMO", "IMO EAST", "OWERRI MUNICIPAL/OWERRI NORTH/OWERRI WEST", "OWERRI MUNICIPAL", "OWERRI MUNICIPAL",
        "AWAKA", "AWAKA HALL", "17-25-01-001", "SOUTH EAST"),
    row("CROSS RIVER", "CROSS RIVER SOUTH", "CALABAR MUNICIPAL/ODUKPANI", "CALABAR MUNICIPAL I", "CALABAR MUNICIPALITY",
        "WARD 01", "BIG QUA TOWN", "09-08-01-001", "SOUTH SOUTH"),
]


def test_the_fct_council_gets_inecs_name_and_other_municipal_councils_stay(db, tmp_path):
    plan = run(db, tmp_path, MUNICIPAL_ROWS)
    db.expire_all()
    names = {s: n for s, n in db.execute(select(State.name, LGA.name).join(LGA, LGA.state_id == State.id))}
    assert names == {"FCT": "ABUJA MUNICIPAL AREA COUNCIL", "KANO": "KANO MUNICIPAL",
                     "IMO": "OWERRI MUNICIPAL", "CROSS RIVER": "CALABAR MUNICIPALITY"}
    assert [(c.key, c.was, c.now) for c in plan.spelling] == [
        ("FCT / 37-06", "MUNICIPAL", "ABUJA MUNICIPAL AREA COUNCIL")]
    # The federal constituency keeps the sheet's name; only the council is renamed.
    assert db.scalar(select(FederalConstituency.name).join(State).where(State.name == "FCT")) == "MUNICIPAL/BWARI"
    report = (ni.write_reports(tmp_path / "out", plan, None, dry_run=True, seconds=1.0)[-1]).read_text(encoding="utf-8")
    assert ("- FCT / 37-06: the sheet says 'MUNICIPAL'; imported as 'ABUJA MUNICIPAL AREA COUNCIL' (INEC's name)"
            in report)


def test_an_fct_council_already_stored_as_municipal_is_renamed(db, tmp_path):
    fct = State(code="37", name="FCT")
    db.add(fct)
    db.flush()
    db.add(LGA(state_id=fct.id, code="06", name="MUNICIPAL"))
    db.commit()
    plan = run(db, tmp_path, MUNICIPAL_ROWS[:1], dry_run=True)
    assert [(c.kind, c.key, c.field, c.was, c.now, c.why) for c in plan.changes] == [
        ("lga", "FCT / 37-06", "name", "MUNICIPAL", "ABUJA MUNICIPAL AREA COUNCIL", "INEC's name")]


# --- The CSV export: read exactly as the workbook ------------------------------------------------------


def test_the_csv_export_reads_exactly_like_the_workbook(tmp_path):
    import csv

    path = tmp_path / "polling-units.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for r in ROWS:
            w.writerow([("" if v is None else v) for v in r] + [""] * (len(HEADER) - len(r)))
    from_csv, csv_totals = ni.read_source(path)
    from_xlsx, _ = ni.read_source(workbook(tmp_path))
    assert from_csv == from_xlsx and csv_totals == []
    assert [r.code for r in from_csv][:2] == ["31-12-02-006", "31-12-02-007"]  # text, leading zeros kept
    bad = tmp_path / "bad.csv"
    bad.write_text("STATE,LGA\nPLATEAU,JOS SOUTH\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing column"):
        ni.read_source(bad)


def test_the_cli_reads_the_csv_and_prints_the_report(db, tmp_path, capsys):
    import csv

    from app.cli import main as cli_main

    path = tmp_path / "polling-units.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for r in ROWS:
            w.writerow([("" if v is None else v) for v in r] + [""] * (len(HEADER) - len(r)))
    assert cli_main(["import-national", "--file", str(path), "--report-dir", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "Source: polling-units.csv (SHA-256 " in out and "# National areas import (imported)" in out
    assert "| Polling units | 11 | 176,846 |" in out
    assert "Per state against INEC: not checked" in out
    assert (tmp_path / "out" / "validation-by-state.csv").exists()


def test_links_filled_in_where_empty_are_counted_not_listed_as_changes(db, tmp_path, plateau):
    plan = run(db, tmp_path)
    assert plan.filled["state: zone"] == 1
    assert plan.filled["ward: state constituency"] >= 1
    assert all(c.field not in ("zone", "state constituency") for c in plan.changes)
