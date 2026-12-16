"""The situation room's number (SITUATION_ROOM_PHONE): shown to signed-in
agents only, as +234...; unset means no number at all, never a placeholder."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings


@pytest.mark.parametrize("raw", ["0803 123 4567", "+234 803-123-4567", "2348031234567", "8031234567"])
def test_the_setting_is_stored_as_plus_234(raw):
    assert Settings(situation_room_phone=raw).situation_room_phone == "+2348031234567"


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_an_empty_setting_means_no_number(raw):
    assert Settings(situation_room_phone=raw).situation_room_phone is None


@pytest.mark.parametrize("raw", ["[SITUATION ROOM NUMBER]", "0803123", "01 234 5678"])
def test_anything_else_stops_the_api(raw):
    with pytest.raises(ValidationError, match="SITUATION_ROOM_PHONE must be a Nigerian mobile number"):
        Settings(situation_room_phone=raw)


def test_a_signed_in_agent_gets_the_number_or_none(db, make_user, client_as, monkeypatch):
    agent = client_as(make_user("agent", phone="+2348031230001", full_name="Amina Bello"))
    monkeypatch.setattr(settings, "situation_room_phone", None)
    assert agent.get("/api/v1/me/contact").json() == {"situation_room_phone": None}
    monkeypatch.setattr(settings, "situation_room_phone", "+2348031234567")
    assert agent.get("/api/v1/me/contact").json() == {"situation_room_phone": "+2348031234567"}


def test_only_signed_in_agents_get_it(db, make_user, client_as, client):
    staff = client_as(make_user("admin", email="admin@example.com", full_name="Ada Admin"))
    assert staff.get("/api/v1/me/contact").status_code == 403
    assert client.get("/api/v1/me/contact").status_code == 401
