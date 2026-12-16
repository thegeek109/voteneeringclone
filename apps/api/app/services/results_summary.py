"""Read-only, SQL-aggregated result summaries for situation-room staff.

Every total counts each polling unit once, from its current version, and only
counted statuses (awaiting check, flagged, checked; never rejected):

- ``total_valid_votes``: the sum of the counted party figures (the headline).
- ``sheet_valid_votes``: the sum of each sheet's own "valid" figure (line 7).
- ``sheet_total_mismatches``: counted results whose line 7 differs from the
  sum of their party figures.
"""

from datetime import datetime, timezone

from sqlalchemy import Numeric, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election, ElectionParty, PoliticalParty
from app.models.geography import FederalConstituency, LGA, PollingUnit, SenatorialDistrict, State, Ward
from app.models.results import Result, ResultStatus, ResultVersion
from app.services.results_national import polling_units_in

# Only approved results count in the totals (spec 8.21).
COUNTED = (ResultStatus.CHECKED,)
WAITING = (ResultStatus.AWAITING_CHECK, ResultStatus.FLAGGED)
STATUS_KEYS = ("not_reported", "awaiting_check", "flagged", "checked", "rejected")
STATUS_LABELS = {
    "not_reported": "Not reported", "awaiting_check": "Awaiting check",
    "flagged": "Flagged", "checked": "Checked", "rejected": "Rejected",
}


class SummaryError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message


def _figure(element):
    # NUMERIC, not INTEGER: a value the API never accepts today (figures are
    # capped at 1,000,000) but that is stored all the same can never make a
    # total overflow and take a dashboard down.
    return func.coalesce(cast(element.as_string(), Numeric), 0)


def _party_value(code: str):
    return _figure(ResultVersion.figures["parties"][code])


def _aggregate_columns(codes):
    counted = ResultVersion.status.in_(COUNTED)
    present = ResultVersion.id.is_not(None)
    sheet_valid = _figure(ResultVersion.figures["fields"]["valid"])
    party_sum = sum((_party_value(code) for code in codes[1:]), _party_value(codes[0]))
    columns = [
        func.count(PollingUnit.id).label("polling_units"),
        func.sum(case((present, 1), else_=0)).label("reported"),
        func.sum(case((counted, 1), else_=0)).label("counted"),
        func.sum(case((~present, 1), else_=0)).label("status_not_reported"),
        *[
            func.sum(case((ResultVersion.status == status, 1), else_=0)).label(f"status_{status.value}")
            for status in ResultStatus
        ],
        func.sum(case((ResultVersion.status.in_(WAITING), 1), else_=0)).label("waiting"),
        func.sum(case((counted, sheet_valid), else_=0)).label("sheet_valid_votes"),
        func.sum(case((and_(counted, sheet_valid != party_sum), 1), else_=0)).label("sheet_total_mismatches"),
        *[
            func.sum(case((counted, _party_value(code)), else_=0)).label(f"party_{index}")
            for index, code in enumerate(codes)
        ],
    ]
    return columns


def _aggregate_rows(db, user, election, codes, *, group_by=(), lga_id=None,
                    ward_id=None, senatorial_district_id=None,
                    federal_constituency_id=None, state_id=None):
    """Run one grouped aggregate; values are calculated by PostgreSQL."""
    group_columns = [column.label(label) for label, column in group_by]
    # The polling units that vote in this election (the same coverage join as
    # the national Results screen: one join on the election's areas, never a
    # check per polling unit), in the reader's scope.
    statement = (
        polling_units_in(election, user, {})
        .with_only_columns(*group_columns, *_aggregate_columns(codes))
        .outerjoin(Result, and_(
            Result.polling_unit_id == PollingUnit.id,
            Result.election_id == election.id,
        ))
        .outerjoin(ResultVersion, ResultVersion.id == Result.current_version_id)
    )
    if state_id:
        statement = statement.where(LGA.state_id == state_id)
    if lga_id:
        statement = statement.where(LGA.id == lga_id)
    if ward_id:
        statement = statement.where(Ward.id == ward_id)
    if senatorial_district_id:
        statement = statement.where(LGA.senatorial_district_id == senatorial_district_id)
    if federal_constituency_id:
        # By ward: a federal constituency may take part of an LGA. A ward
        # without its own link (areas loaded by the older Plateau imports)
        # follows its LGA's whole-LGA link.
        statement = statement.where(or_(
            Ward.federal_constituency_id == federal_constituency_id,
            and_(Ward.federal_constituency_id.is_(None), LGA.federal_constituency_id == federal_constituency_id),
        ))
    if group_columns:
        # Rows come out in the order of the first group column (the code).
        statement = statement.group_by(*group_columns).order_by(*group_columns)
    return db.execute(statement).mappings().all()


def _metrics(row, codes) -> dict:
    totals = {code: int(row[f"party_{index}"] or 0) for index, code in enumerate(codes)}
    statuses = {"not_reported": int(row["status_not_reported"] or 0)}
    statuses.update({status.value: int(row[f"status_{status.value}"] or 0)
                     for status in ResultStatus})
    coverage = {
        "polling_units": int(row["polling_units"] or 0),
        "reported": int(row["reported"] or 0),
        "counted": int(row["counted"] or 0),
        "waiting": int(row["waiting"] or 0),
    }
    return {
        "coverage": coverage,
        "statuses": statuses,
        "totals": totals,
        "total_valid_votes": sum(totals.values()),
        "sheet_valid_votes": int(row["sheet_valid_votes"] or 0),
        "sheet_total_mismatches": int(row["sheet_total_mismatches"] or 0),
    }


def _figures(m: dict) -> dict:
    """The figures every row carries (not coverage or statuses)."""
    return {key: m[key] for key in ("totals", "total_valid_votes", "sheet_valid_votes", "sheet_total_mismatches")}


def _scope_check_lga(db, user, lga):
    if user.is_admin:
        return
    if user.scope_lga_id is not None and user.scope_lga_id != lga.id:
        raise SummaryError(404, "Area not found")
    if user.scope_ward_id is not None:
        ward_lga_id = db.scalar(select(Ward.lga_id).where(Ward.id == user.scope_ward_id))
        if ward_lga_id != lga.id:
            raise SummaryError(404, "Area not found")


def _scope_check_ward(user, ward, lga):
    if user.is_admin:
        return
    if user.scope_ward_id is not None and user.scope_ward_id != ward.id:
        raise SummaryError(404, "Area not found")
    if user.scope_lga_id is not None and user.scope_lga_id != lga.id:
        raise SummaryError(404, "Area not found")


def summary(db: Session, user: User, election: Election, *, lga_id=None, ward_id=None,
            senatorial_district_id=None, federal_constituency_id=None, state_id=None):
    selected_filters = [x for x in (lga_id, ward_id, senatorial_district_id, federal_constituency_id, state_id) if x]
    if len(selected_filters) > 1:
        raise SummaryError(422, "Choose one area filter")

    rollup = None
    lga = ward = None
    if state_id:
        rollup = db.get(State, state_id)
        if rollup is None:
            raise SummaryError(404, "State not found")
        area_level, area_id, area_code, area_name = "state", str(rollup.id), rollup.code, rollup.name
    elif senatorial_district_id:
        rollup = db.get(SenatorialDistrict, senatorial_district_id)
        if rollup is None:
            raise SummaryError(404, "Senatorial district not found")
        area_level, area_id, area_code, area_name = "senatorial_district", str(rollup.id), rollup.code, rollup.name
    elif federal_constituency_id:
        rollup = db.get(FederalConstituency, federal_constituency_id)
        if rollup is None:
            raise SummaryError(404, "Federal constituency not found")
        area_level, area_id, area_code, area_name = "federal_constituency", str(rollup.id), rollup.code, rollup.name
    elif ward_id:
        location = db.execute(select(Ward, LGA).join(LGA, LGA.id == Ward.lga_id)
                              .where(Ward.id == ward_id)).first()
        if location is None:
            raise SummaryError(404, "Ward not found")
        ward, lga = location
        _scope_check_ward(user, ward, lga)
        area_level, area_id, area_code, area_name = "ward", str(ward.id), ward.code, ward.name
    elif lga_id:
        lga = db.get(LGA, lga_id)
        if lga is None:
            raise SummaryError(404, "LGA not found")
        _scope_check_lga(db, user, lga)
        area_level, area_id, area_code, area_name = "lga", str(lga.id), lga.code, lga.name
    else:
        state = db.scalar(select(State).join(LGA, LGA.state_id == State.id)
                           .order_by(LGA.code).limit(1))
        area_level, area_id, area_code, area_name = "state", None, state.code, state.name

    parties = db.execute(
        select(PoliticalParty.party_code, PoliticalParty.party_name)
        .join(ElectionParty, ElectionParty.party_id == PoliticalParty.id)
        .where(ElectionParty.election_id == election.id, ElectionParty.is_tracked.is_(True))
        .order_by(ElectionParty.ballot_order)
    ).all()
    codes = [row.party_code for row in parties] + ["OTHERS"]
    party_out = [{"code": row.party_code, "name": row.party_name} for row in parties]
    party_out.append({"code": "OTHERS", "name": "All other parties"})

    filters = dict(lga_id=lga_id, ward_id=ward_id,
                   senatorial_district_id=senatorial_district_id,
                   federal_constituency_id=federal_constituency_id, state_id=state_id)
    overall_rows = _aggregate_rows(db, user, election, codes, **filters)
    overall = overall_rows[0]
    overall_metrics = _metrics(overall, codes)

    if area_level in ("state", "senatorial_district", "federal_constituency"):
        child_groups = (("code", LGA.code), ("id", LGA.id), ("name", LGA.name))
        children_rows = _aggregate_rows(db, user, election, codes, group_by=child_groups, **filters)
        children = []
        for row in children_rows:
            children.append({"level": "lga", "id": str(row["id"]), "code": row["code"],
                             "name": row["name"], **_metrics(row, codes)})
    elif area_level == "lga":
        child_groups = (("code", Ward.code), ("id", Ward.id), ("name", Ward.name))
        children_rows = _aggregate_rows(db, user, election, codes, group_by=child_groups, **filters)
        children = []
        for row in children_rows:
            children.append({"level": "ward", "id": str(row["id"]), "code": row["code"],
                             "name": row["name"], **_metrics(row, codes)})
    else:
        child_groups = (
            ("code", PollingUnit.full_code), ("id", PollingUnit.id),
            ("name", PollingUnit.name), ("result_id", Result.id),
            ("version_number", ResultVersion.version_number),
            ("status", ResultVersion.status),
        )
        children_rows = _aggregate_rows(db, user, election, codes, group_by=child_groups, **filters)
        children = []
        for row in children_rows:
            figures = _figures(_metrics(row, codes))
            status_key = row["status"].value if row["status"] else "not_reported"
            if status_key not in STATUS_LABELS:
                status_key = "not_reported"
            children.append({"level": "pu", "code": row["code"], "name": row["name"],
                             "status": status_key, "status_label": STATUS_LABELS[status_key],
                             "result_id": str(row["result_id"]) if row["result_id"] else None,
                             "version_number": row["version_number"], **figures})

    area = {"level": area_level, "id": area_id, "code": area_code, "name": area_name}
    if area_level == "ward":
        area["parent"] = {"id": str(lga.id), "name": lga.name}
    return {"as_of": datetime.now(timezone.utc), "election": {"id": str(election.id), "name": election.name},
            "area": area, "parties": party_out, **overall_metrics, "children": children}
