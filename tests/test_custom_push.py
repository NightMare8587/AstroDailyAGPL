import pytest
from sqlalchemy.orm import Session

from astrodaily.config import get_settings
from astrodaily.models import DeviceToken, User
from astrodaily.notify.custom import CustomPushError, send_custom

from tests.test_notifications import TOKEN_A, TOKEN_B, FakeSender, login


@pytest.fixture
def db(engine):
    with Session(engine) as s:
        yield s


def account(db, sub="u1", tokens=(TOKEN_A,)):
    u = User(google_sub=sub, email=f"{sub}@example.com")
    db.add(u)
    db.flush()
    for t in tokens:
        db.add(DeviceToken(user_id=u.id, token=t, platform="android"))
    db.commit()
    return u


def test_sends_to_every_active_phone_of_an_account_with_the_tap_action(db):
    account(db, tokens=(TOKEN_A, TOKEN_B))
    s = FakeSender()
    res = send_custom(db, s, title=" Hello ", body="Test", click_action="sounds", email="U1@example.com")
    assert (res.devices, res.sent, res.dead, res.failed) == (2, 2, 0, 0)
    assert {t for t, _ in s.calls} == {TOKEN_A, TOKEN_B}
    push = s.calls[0][1]
    assert (push.title, push.body) == ("Hello", "Test")
    assert push.data == {"type": "custom", "click_action": "sounds"}


def test_no_click_action_sends_only_the_type(db):
    account(db)
    s = FakeSender()
    send_custom(db, s, title="T", body="B", email="u1@example.com")
    assert s.calls[0][1].data == {"type": "custom"}


def test_a_disabled_phone_is_skipped_and_a_dead_token_is_switched_off(db):
    u = account(db, tokens=(TOKEN_A, TOKEN_B))
    u.devices[1].disabled_at = u.devices[0].created_at
    db.commit()
    s = FakeSender("dead_token")
    res = send_custom(db, s, title="T", body="B", email="u1@example.com")
    assert (res.devices, res.dead) == (1, 1)
    db.refresh(u.devices[0])
    assert u.devices[0].disabled_at is not None


def test_a_token_can_be_targeted_directly_even_if_unknown(db):
    s = FakeSender()
    res = send_custom(db, s, title="T", body="B", token="some-unknown-token")
    assert (res.devices, res.sent) == (1, 1)


def test_everyone_reaches_every_active_phone(db):
    account(db, "u1", (TOKEN_A,))
    account(db, "u2", (TOKEN_B,))
    s = FakeSender()
    assert send_custom(db, s, title="T", body="B", everyone=True).sent == 2


def test_dry_run_counts_and_sends_nothing(db):
    account(db)
    s = FakeSender()
    res = send_custom(db, s, title="T", body="B", email="u1@example.com", dry_run=True)
    assert (res.devices, res.sent, res.dry_run) == (1, 0, True)
    assert s.calls == []


@pytest.mark.parametrize("kw", [
    dict(title="", body="B", token="x"),
    dict(title="T", body="  ", token="x"),
    dict(title="T" * 101, body="B", token="x"),
    dict(title="T", body="B" * 501, token="x"),
    dict(title="T", body="B", token="x", click_action="https://evil.example"),
    dict(title="T", body="B"),  # no target
    dict(title="T", body="B", token="x", email="a@b.c"),  # two targets
    dict(title="T", body="B", email="nobody@example.com"),  # unknown account
])
def test_bad_requests_are_refused_and_send_nothing(db, kw):
    s = FakeSender()
    with pytest.raises(CustomPushError):
        send_custom(db, s, **kw)
    assert s.calls == []


# ---------------------------------------------------------------- the HTTP way

def test_endpoint_does_not_exist_without_a_key(client):
    r = client.post("/v1/admin/push", headers={"X-Admin-Key": "x"}, json={"title": "T", "body": "B", "token": "t"})
    assert r.status_code == 404


def test_endpoint_checks_the_key_and_sends(client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "s3cret")
    get_settings.cache_clear()
    sent = FakeSender()
    monkeypatch.setattr("astrodaily.api.admin_routes.make_sender", lambda _json: sent)
    body = {"title": "T", "body": "B", "click_action": "me", "token": "tok"}
    assert client.post("/v1/admin/push", json=body).status_code == 401
    assert client.post("/v1/admin/push", headers={"X-Admin-Key": "wrong"}, json=body).status_code == 401
    r = client.post("/v1/admin/push", headers={"X-Admin-Key": "s3cret"}, json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {"sender": "fake", "devices": 1, "sent": 1, "dead": 0, "failed": 0, "dry_run": False}
    assert sent.calls[0][1].data == {"type": "custom", "click_action": "me"}


def test_endpoint_refuses_everyone_without_confirmation_and_bad_fields(client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "s3cret")
    get_settings.cache_clear()
    sent = FakeSender()
    monkeypatch.setattr("astrodaily.api.admin_routes.make_sender", lambda _json: sent)
    h = {"X-Admin-Key": "s3cret"}
    assert client.post("/v1/admin/push", headers=h, json={"title": "T", "body": "B", "everyone": True}).status_code == 422
    assert client.post("/v1/admin/push", headers=h, json={"title": "T", "body": "B", "token": "t", "click_action": "nope"}).status_code == 422
    assert sent.calls == []
    r = client.post("/v1/admin/push", headers=h, json={"title": "T", "body": "B", "everyone": True, "dry_run": True})
    assert r.status_code == 200 and r.json()["dry_run"] is True


def test_the_endpoint_is_not_in_the_api_docs(client):
    assert "/v1/admin" not in client.get("/openapi.json").text
