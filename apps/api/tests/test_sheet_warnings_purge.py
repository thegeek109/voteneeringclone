"""Deleting a TEST election day takes its wrong-sheet warnings with it
(spec 8.23); the guard on sheet_warnings stays on outside the purge."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, text

from app.models.evidence import EvidencePhoto
from app.models.sheet_warnings import SheetWarning
from test_agent_lists import room  # noqa: F401
from test_coalition_agents import store_dir  # noqa: F401
from test_election_management import boss, populated_test_day  # noqa: F401


def test_deleting_a_test_day_takes_its_sheet_warnings(room, make_user, client_as, boss, store_dir):
    db = room["db"]
    t = populated_test_day(room, make_user, client_as, boss)
    photo_id = db.scalar(select(EvidencePhoto.id).where(EvidencePhoto.uploaded_by_id == t["pu"].id))
    r = t["pc"].post("/api/v1/me/sheet-warnings", json={
        "id": str(uuid.uuid4()), "photo_id": str(photo_id), "election_id": str(t["gov"].id),
        "shown_at": datetime.now(timezone.utc).isoformat(), "message": "This looks like a SENATE result sheet.",
        "outcome": "sent_anyway", "outcome_at": datetime.now(timezone.utc).isoformat(),
    })
    assert r.status_code == 201, r.text
    db.expire_all()
    out = db.execute(text("SELECT purge_election_day(:d, :a, 'clearing the rehearsal', :n, NULL)"),
                     {"d": t["day"].id, "a": boss["user"].id, "n": t["day"].name}).scalar()
    db.commit()
    assert out["counts"]["sheet_warnings"] == 1
    assert db.scalar(select(func.count()).select_from(SheetWarning)) == 0
    # The guard is back on after the purge.
    on = db.scalar(text("SELECT tgenabled FROM pg_trigger WHERE tgname = 'sheet_warnings_guard'"))
    assert on == "O"


def test_the_sheet_warnings_migration_goes_down_and_up(room):
    from alembic import command

    from app.db.session import SessionLocal
    from test_coalition_agents import _alembic

    room["db"].close()
    cfg = _alembic()
    command.downgrade(cfg, "a8c0e2f4b6d8")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('sheet_warnings')")) is None
        guards = s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_guards'"))
        assert "sheet_warnings" not in guards and "incidents_fixed" in guards and "agent_calls_guard" in guards
        rows = s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_election_rows'"))
        assert "sheet_warnings" not in rows and "DELETE FROM evidence_photos" in rows
        assert "sheet_warnings" not in s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = 'election_purge_counts'"))
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.scalar(text("SELECT to_regclass('sheet_warnings')")) is not None
        guards = s.scalar(text("SELECT prosrc FROM pg_proc WHERE proname = '_purge_guards'"))
        assert "sheet_warnings_guard" in guards and "incidents_fixed" in guards
        assert s.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'sheet_warnings_guard'")) == 1
        assert s.scalar(text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'purge_election%' AND prosecdef")) == 2
