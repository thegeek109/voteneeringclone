"""Server-side LGA/ward scope. Every staff query goes through these.

Admins, super admins and the legal team see the whole state (the legal
team only reaches the screens that allow it). Coordinators see only their
LGA or ward. Agents never use these; they only reach their own assignment.
"""

import uuid

from sqlalchemy import ColumnElement, false, true
from sqlalchemy.orm import Session

from app.models.auth import User, UserRole
from app.models.geography import LGA, PollingUnit, Ward


def _coordinator_lga_id(db: Session, user: User) -> uuid.UUID | None:
    if user.scope_lga_id is not None:
        return user.scope_lga_id
    if user.scope_ward_id is not None:
        ward = db.get(Ward, user.scope_ward_id)
        return ward.lga_id if ward else None
    return None


def lga_clause(db: Session, user: User) -> ColumnElement[bool]:
    """Filter on LGA.id."""
    if user.sees_whole_state:
        return true()
    if user.role == UserRole.COORDINATOR:
        lga_id = _coordinator_lga_id(db, user)
        return LGA.id == lga_id if lga_id else false()
    return false()


def ward_clause(user: User) -> ColumnElement[bool]:
    """Filter on Ward.id / Ward.lga_id (query must include Ward)."""
    if user.sees_whole_state:
        return true()
    if user.role == UserRole.COORDINATOR:
        if user.scope_ward_id is not None:
            return Ward.id == user.scope_ward_id
        if user.scope_lga_id is not None:
            return Ward.lga_id == user.scope_lga_id
    return false()


def polling_unit_clause(user: User) -> ColumnElement[bool]:
    """Filter on PollingUnit (query must join Ward)."""
    if user.sees_whole_state:
        return true()
    if user.role == UserRole.COORDINATOR:
        if user.scope_ward_id is not None:
            return PollingUnit.ward_id == user.scope_ward_id
        if user.scope_lga_id is not None:
            return Ward.lga_id == user.scope_lga_id
    return false()


def can_see_polling_unit(user: User, pu: PollingUnit) -> bool:
    if user.sees_whole_state:
        return True
    if user.role == UserRole.COORDINATOR:
        if user.scope_ward_id is not None:
            return pu.ward_id == user.scope_ward_id
        if user.scope_lga_id is not None:
            return pu.ward.lga_id == user.scope_lga_id
    return False
