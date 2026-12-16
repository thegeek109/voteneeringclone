"""Election tabs keep the area (spec 8.22): the same polling unit, ward or
LGA in another election of the day, or the nearest level above it that the
other election has (needs a test database)."""

from sqlalchemy import select

from app.models.election import ElectionType
from app.models.geography import LGA, Ward
from test_results_national import land, view  # noqa: F401  (fixture)

PRES, SEN, REPS = ElectionType.PRESIDENTIAL, ElectionType.SENATORIAL, ElectionType.HOUSE_OF_REPRESENTATIVES
GOV, SHA = ElectionType.GUBERNATORIAL, ElectionType.STATE_ASSEMBLY


def locate(land, etype, level, area):
    e = land["e"][etype]
    r = land["admin_c"].get(f"/api/v1/elections/{e.id}/locate", params={"level": level, "area": str(area)})
    assert r.status_code == 200, r.text
    return r.json()


def levels(within):
    return [w.split(":")[0] for w in within]


def test_a_polling_unit_opens_the_same_unit_in_each_election_that_has_it(db, land):
    for etype in (PRES, SEN, REPS, GOV, SHA):
        got = locate(land, etype, "polling_unit", "31-06-01-001")
        assert got["same"] and got["level"] == "polling_unit" and got["pu_code"] == "31-06-01-001", etype
        # The within chain opens its ward on Results, along the election's own path.
        body = view(land["admin_c"], land["e"][etype], *got["within"])
        assert body["level"] == "ward" and any(c["code"] == "31-06-01-001" for c in body["children"]), etype
    assert levels(locate(land, SEN, "polling_unit", "31-06-01-001")["within"]) == [
        "zone", "senatorial_district", "lga", "ward"]
    assert levels(locate(land, REPS, "polling_unit", "31-06-01-001")["within"]) == [
        "zone", "state", "federal_constituency", "lga", "ward"]
    assert levels(locate(land, SHA, "polling_unit", "31-06-01-001")["within"]) == ["state", "state_constituency", "ward"]
    # The older code form finds the same unit.
    assert locate(land, SEN, "polling_unit", "031-06-01-001")["pu_code"] == "31-06-01-001"


def test_wards_and_lgas_keep_their_place_or_go_to_the_nearest_level_the_election_has(db, land):
    bassa = db.scalar(select(LGA).where(LGA.name == "BASSA"))
    kwall = db.scalar(select(Ward).where(Ward.name == "KWALL"))
    got = locate(land, SEN, "lga", bassa.id)
    assert got["same"] and got["level"] == "lga" and got["name"] == "BASSA"
    view(land["admin_c"], land["e"][SEN], *got["within"])
    got = locate(land, REPS, "ward", kwall.id)
    assert got["same"] and got["level"] == "ward"
    # KWALL is in JOS SOUTH/JOS EAST: the chain names that constituency.
    assert levels(got["within"]) == ["zone", "state", "federal_constituency", "lga", "ward"]
    view(land["admin_c"], land["e"][REPS], *got["within"])
    # The State House of Assembly has no LGA level: the LGA's constituency.
    got = locate(land, SHA, "lga", bassa.id)
    assert not got["same"] and got["level"] == "state_constituency" and got["name"] == "BASSA"
    view(land["admin_c"], land["e"][SHA], *got["within"])


def test_an_area_with_no_election_goes_to_the_whole_election_and_the_pu_tab_says_so(db, land):
    # Kogi has no governorship election in 2027.
    got = locate(land, GOV, "polling_unit", "22-10-01-001")
    assert not got["same"] and got["level"] == "nigeria" and got["within"] == [] and got["pu_code"] is None
    r = land["admin_c"].get("/api/v1/polling-units/22-10-01-001", params={"election": str(land["e"][PRES].id)})
    assert r.status_code == 200, r.text
    assert all(e["in_election"] for e in r.json()["elections"])  # the 16 Jan elections all cover Kogi
    r = land["admin_c"].get("/api/v1/polling-units/22-10-01-001", params={"election": str(land["e"][GOV].id)})
    tabs = {e["election_type"]: e["in_election"] for e in r.json()["elections"]}
    assert tabs["governorship"] is False


def test_unknown_areas_and_levels(db, land):
    e = land["e"][PRES]
    c = land["admin_c"]
    assert c.get(f"/api/v1/elections/{e.id}/locate", params={"level": "polling_unit", "area": "99-99-99-999"}).status_code == 404
    assert c.get(f"/api/v1/elections/{e.id}/locate", params={"level": "planet", "area": str(e.id)}).status_code == 422
    assert c.get(f"/api/v1/elections/{e.id}/locate", params={"level": "lga", "area": "x"}).status_code == 422
