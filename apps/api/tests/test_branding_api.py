"""Voteneering branding on the API: the client name is a setting, given only
to signed-in users; the sign-in page's coverage counts are public and carry
nothing else (needs TEST_DATABASE_URL)."""

import pytest

from app.core.config import Settings, settings
from app.models.geography import SenatorialDistrict, State
from app.services.pins import pin_message

CLIENT = "PDP Plateau"


@pytest.fixture
def client_name(monkeypatch):
    monkeypatch.setattr(settings, "client_name", CLIENT)
    monkeypatch.setattr(settings, "client_party", "PDP")


def test_coverage_is_public_and_counts_only(client, db, geo):
    state = db.query(State).one()
    db.add(SenatorialDistrict(state_id=state.id, code="1", name="Plateau North"))
    db.commit()

    r = client.get("/api/v1/coverage")  # nobody signed in
    assert r.status_code == 200, r.text
    assert r.json() == {"senatorial_districts": 1, "lgas": 2, "wards": 3, "polling_units": 6}
    assert r.headers["cache-control"] == "public, max-age=300"


def test_coverage_leaves_out_inactive_polling_units(client, db, geo):
    pu = next(iter(geo.values()))
    pu.is_active = False
    db.commit()
    assert client.get("/api/v1/coverage").json()["polling_units"] == 5


def test_signed_in_users_get_the_client_name(client, client_as, make_user, client_name):
    agent = make_user("agent", phone="+2348030000001", pin="258046")
    r = client.post("/api/v1/auth/agent/login", json={"phone": "08030000001", "pin": "258046"})
    assert r.status_code == 200, r.text
    assert r.json()["client_name"] == CLIENT
    assert client.get("/api/v1/auth/me").json()["client_name"] == CLIENT

    admin = make_user("admin", email="admin@example.com")
    assert client_as(admin).get("/api/v1/auth/me").json()["client_name"] == CLIENT
    assert agent.id


def test_nothing_before_sign_in_names_the_client(client, geo, make_user, client_name):
    make_user("admin", email="admin@example.com")
    responses = [
        client.get("/api/v1/health"),
        client.get("/api/v1/coverage"),
        # Password step done, code not yet: still not signed in.
        client.post("/api/v1/auth/staff/login",
                    json={"email": "admin@example.com", "password": "correct-horse-battery"}),
        client.get("/api/v1/auth/me"),
    ]
    assert [r.status_code for r in responses] == [200, 200, 200, 401]
    for r in responses:
        assert CLIENT not in r.text and "PDP" not in r.text


def test_no_client_name_when_unset(client_as, make_user, monkeypatch):
    monkeypatch.setattr(settings, "client_name", None)
    admin = make_user("admin", email="admin@example.com")
    assert client_as(admin).get("/api/v1/auth/me").json()["client_name"] is None


def test_an_empty_client_name_means_unset():
    s = Settings(database_url="postgresql://unused@127.0.0.1:1/unused", client_name="  ")
    assert s.client_name is None


def test_brand_texts_do_not_name_the_client():
    assert "PDP" not in settings.app_name
    assert "PDP" not in pin_message("258046")


def test_signed_in_users_get_the_client_party(client, client_as, make_user, client_name):
    make_user("agent", phone="+2348030000001", pin="258046")
    r = client.post("/api/v1/auth/agent/login", json={"phone": "08030000001", "pin": "258046"})
    assert r.json()["client_party"] == "PDP"
    admin = make_user("admin", email="admin@example.com")
    assert client_as(admin).get("/api/v1/auth/me").json()["client_party"] == "PDP"


def test_no_client_party_when_unset(client_as, make_user, monkeypatch):
    monkeypatch.setattr(settings, "client_party", None)
    admin = make_user("admin", email="admin@example.com")
    assert client_as(admin).get("/api/v1/auth/me").json()["client_party"] is None


def test_client_party_is_a_party_code_and_empty_means_unset():
    base = {"database_url": "postgresql://unused@127.0.0.1:1/unused"}
    assert Settings(**base, client_party=" pdp ").client_party == "PDP"
    assert Settings(**base, client_party="  ").client_party is None
