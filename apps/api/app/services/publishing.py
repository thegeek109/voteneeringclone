"""Publishing approved results on the public live site, one by one or by area
(spec 8.21).

A result is on the live site only when its election is published (8.20) and
the result itself is published: ``results.published_version_id`` names its
current version and that version is Checked. Approving never publishes;
editing (a room correction), an agent's correction, reopening and rejecting
unpublish it (audited), so it must be approved and published again. Every
publish and unpublish is audited; a bulk action writes one audit row with
the count and the area.

Who: admins and super admins (``may_publish``), for results they can see.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, select, update
from sqlalchemy.orm import Session

from app.models.auth import User
from app.models.election import Election
from app.models.geography import LGA, PollingUnit, Ward
from app.models.results import Result, ResultStatus, ResultVersion
from app.services import audit
from app.services.scope import can_see_polling_unit, polling_unit_clause


class PublishError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def may_publish(user: User) -> bool:
    return user.is_admin


def allowed(user: User, result: Result, version: ResultVersion) -> dict[str, bool]:
    """The edit and publish buttons for this reader on this result now."""
    from app.services import results as result_service
    from app.services import reviews as review_service

    on = is_published(result, version)
    return {
        "edit": review_service.may_edit(user) and version.status in result_service.EDITABLE,
        "publish": may_publish(user) and version.status == ResultStatus.CHECKED and not on,
        "unpublish": may_publish(user) and result.published_version_id is not None,
    }


def is_published(result: Result, version: ResultVersion | None) -> bool:
    return (version is not None and result.published_version_id is not None
            and result.published_version_id == result.current_version_id == version.id
            and version.status == ResultStatus.CHECKED)


# SQL form of is_published, for queries joined on the current version.
def published_clause():
    return and_(Result.published_version_id == Result.current_version_id,
                ResultVersion.status == ResultStatus.CHECKED)


def _details(result: Result, version: ResultVersion | None, **extra) -> dict:
    return {"pu_code": result.polling_unit.full_code, "election_id": str(result.election_id),
            "version_id": str(version.id) if version is not None else None,
            "version": version.version_number if version is not None else None, **extra}


def unpublish_on_change(db: Session, result: Result, *, actor_id: uuid.UUID | None, because: str,
                        ip: str | None = None) -> bool:
    """A new version, reopen or reject: take the result off the live site (if
    it was on), audited. The caller commits. Returns True if it was published."""
    if result.published_version_id is None:
        return False
    was = db.get(ResultVersion, result.published_version_id)
    result.published_version_id = None
    audit.record(db, "result.unpublished", actor_id=actor_id, entity_type="result", entity_id=result.id,
                 ip=ip, details=_details(result, was, because=because, automatic=True))
    return True


def _locked(db: Session, user: User, result_id: uuid.UUID) -> tuple[Result, ResultVersion]:
    if not may_publish(user):
        raise PublishError("Only an admin can publish results on the live site.", 403)
    result = db.scalar(select(Result).where(Result.id == result_id).with_for_update())
    if result is None or not can_see_polling_unit(user, result.polling_unit):
        raise PublishError("Result not found.", 404)
    version = db.get(ResultVersion, result.current_version_id)
    return result, version


@dataclass
class Published:
    result: Result
    published: bool
    changed: bool


def publish(db: Session, user: User, result_id: uuid.UUID, *, version_id: uuid.UUID | None,
            ip: str | None) -> Published:
    """Publish the result's current (approved) version. Commits."""
    result, version = _locked(db, user, result_id)
    if version_id is not None and version_id != version.id:
        raise PublishError("This result has a newer version. Reload the page; it must be approved first.", 409)
    if version.status != ResultStatus.CHECKED:
        raise PublishError("Only an approved result can be published. Approve it first.", 409)
    if is_published(result, version):
        db.rollback()
        return Published(result, True, False)
    result.published_version_id = version.id
    result.published_at = _now()
    result.published_by_id = user.id
    audit.record(db, "result.published", actor_id=user.id, entity_type="result", entity_id=result.id,
                 ip=ip, details=_details(result, version))
    db.commit()
    return Published(result, True, True)


def unpublish(db: Session, user: User, result_id: uuid.UUID, *, ip: str | None) -> Published:
    """Take the result off the live site. Commits."""
    result, version = _locked(db, user, result_id)
    if result.published_version_id is None:
        db.rollback()
        return Published(result, False, False)
    result.published_version_id = None
    audit.record(db, "result.unpublished", actor_id=user.id, entity_type="result", entity_id=result.id,
                 ip=ip, details=_details(result, version, because="unpublished by hand", automatic=False))
    db.commit()
    return Published(result, False, True)


@dataclass
class AreaPublish:
    area_level: str
    area_id: uuid.UUID
    area_name: str
    approved: int  # approved results in the area (in the reader's scope)
    unpublished: int  # of those, not published yet: what "Publish all approved here" publishes
    published_now: int = 0


def _area(db: Session, level: str, area_id: uuid.UUID) -> tuple[str, object]:
    if level == "ward":
        ward = db.get(Ward, area_id)
        if ward is None:
            raise PublishError("Ward not found.", 404)
        return f"{ward.name} ward", PollingUnit.ward_id == area_id
    if level == "lga":
        lga = db.get(LGA, area_id)
        if lga is None:
            raise PublishError("Local government not found.", 404)
        return f"{lga.name} local government", Ward.lga_id == area_id
    raise PublishError("Publish all approved works for a ward or a local government.", 422)


def _approved_in(election: Election, user: User, area_clause):
    return (
        select(Result.id, Result.current_version_id, Result.published_version_id)
        .join(ResultVersion, ResultVersion.id == Result.current_version_id)
        .join(PollingUnit, PollingUnit.id == Result.polling_unit_id)
        .join(Ward, Ward.id == PollingUnit.ward_id)
        .where(Result.election_id == election.id, ResultVersion.status == ResultStatus.CHECKED,
               polling_unit_clause(user), area_clause)
    )


def area_preview(db: Session, user: User, election: Election, level: str, area_id: uuid.UUID) -> AreaPublish:
    """What "Publish all approved here" would publish (for its confirm)."""
    if not may_publish(user):
        raise PublishError("Only an admin can publish results on the live site.", 403)
    name, clause = _area(db, level, area_id)
    rows = db.execute(_approved_in(election, user, clause)).all()
    return AreaPublish(level, area_id, name, approved=len(rows),
                       unpublished=sum(1 for r in rows if r.published_version_id != r.current_version_id))


def publish_area(db: Session, user: User, election: Election, level: str, area_id: uuid.UUID, *,
                 ip: str | None) -> AreaPublish:
    """Publish every approved, unpublished result in the ward or LGA (in the
    reader's scope), with one audit row. Commits."""
    preview = area_preview(db, user, election, level, area_id)
    _, clause = _area(db, level, area_id)
    ids = [r.id for r in db.execute(_approved_in(election, user, clause).with_for_update(of=Result)).all()
           if r.published_version_id != r.current_version_id]
    now = _now()
    if ids:
        db.execute(update(Result).where(Result.id.in_(ids))
                   .values(published_version_id=Result.current_version_id, published_at=now,
                           published_by_id=user.id)
                   .execution_options(synchronize_session=False))
    audit.record(db, "result.published_area", actor_id=user.id, entity_type="election", entity_id=election.id,
                 ip=ip, details={"area_level": level, "area_id": str(area_id), "area": preview.area_name,
                                 "count": len(ids), "approved": preview.approved})
    db.commit()
    preview.published_now = len(ids)
    preview.unpublished = 0
    return preview
