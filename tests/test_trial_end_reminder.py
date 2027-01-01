"""Live Play renewal state and a durable one-per-purchase reminder claim."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from astrodaily.billing.service import aware
from astrodaily.config import get_settings
from astrodaily.models import DeviceToken, InboxMessage, Subscription, User
from astrodaily.notify import trial_end
from test_billing import api  # noqa: F401
from test_daily_text import login, profile
from test_notifications import FakeSender, db, mk  # noqa: F401

NOW = datetime(2027, 1, 1, 8, tzinfo=timezone.utc)  # 13:30 in India
DUE = NOW + timedelta(hours=27)


def play_data(*, end=DUE, renews=True, trial=True, price=True, plan="monthly"):
    renewing = {"autoRenewEnabled": renews}
    if price:
        renewing["recurringPrice"] = {"currencyCode": "USD", "units": "4", "nanos": 990_000_000}
    return {"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE" if renews else "SUBSCRIPTION_STATE_CANCELED",
            "lineItems": [{"autoRenewingPlan": renewing, "expiryTime": end.isoformat(),
                           "offerDetails": {"basePlanId": plan}, "offerPhase": {"freeTrial" if trial else "basePrice": {}}}]}


def subscription(db, user, **changes):
    fields = dict(user_id=user.id, source="google", product_id="monthly", purchase_token="test-purchase-token",
                  trial=True, auto_renewing=True, expires_at=DUE)
    row = Subscription(**(fields | changes))
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("OPEN_START_FROM", NOW.isoformat())
    get_settings.cache_clear()


def test_off_does_not_even_look_up_the_store(db, monkeypatch):
    user = mk(db)
    row = subscription(db, user)

    def unexpected(*args):
        pytest.fail("checked Google with open start off")

    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", unexpected)
    sender = FakeSender()
    assert trial_end.run_trial_end_once(db, sender, NOW).considered == 0
    assert row.trial_end_reminder_claimed_at is None and sender.calls == []


def test_claim_is_durable_before_the_first_send(db, enabled, monkeypatch):
    user = mk(db)
    user.notification_prefs.offers_enabled = False
    row = subscription(db, user, renewal_price={"amount_micros": 4_990_000, "currency": "USD"})
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: play_data())
    duplicate_sender = FakeSender()

    def while_sending(_):
        with Session(db.bind) as other:
            assert other.get(Subscription, row.id).trial_end_reminder_claimed_at is not None
            assert trial_end.run_trial_end_once(other, duplicate_sender, NOW).sent == 0
        return "ok"

    sender = FakeSender(while_sending)
    assert trial_end.run_trial_end_once(db, sender, NOW).sent == 1
    assert trial_end.run_trial_end_once(db, sender, NOW + timedelta(hours=1)).sent == 0
    assert duplicate_sender.calls == []
    (_, push), = sender.calls
    assert push.title == "Your Premium continues tomorrow"
    assert push.body == "$4.99 a month. Your best time today is ready."
    assert push.data["click_action"] == "today"
    assert db.scalar(select(InboxMessage)).body == push.body


def test_overlapping_workers_only_send_once(db, enabled, monkeypatch):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("requires independent PostgreSQL connections")
    user = mk(db)
    subscription(db, user)
    overlap = Barrier(2, timeout=5)
    sender = FakeSender()

    def fetch(*args):
        overlap.wait()
        return play_data()

    def run():
        with Session(db.bind) as other:
            return trial_end.run_trial_end_once(other, sender, NOW)

    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", fetch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert not any(result.errors for result in results)
    assert sorted(result.sent for result in results) == [0, 1]
    assert len(sender.calls) == 1


@pytest.mark.parametrize("stored,google,when", [
    ({"auto_renewing": False}, {}, NOW),
    ({}, {"renews": False}, NOW),
    ({}, {"trial": False}, NOW),
    ({}, {"end": NOW}, NOW),
    ({}, {"end": NOW + timedelta(hours=40)}, NOW),
    ({"trial": False}, {}, NOW),
    ({}, {}, NOW - timedelta(hours=5)),  # 08:30 local
    ({"expires_at": DUE + timedelta(hours=9)}, {"end": DUE + timedelta(hours=9)}, NOW + timedelta(hours=9)),
])
def test_skips_without_claiming(db, enabled, monkeypatch, stored, google, when):
    user = mk(db)
    row = subscription(db, user, **stored)
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: play_data(**google))
    sender = FakeSender()
    assert trial_end.run_trial_end_once(db, sender, when).sent == 0
    assert sender.calls == []
    assert row.trial_end_reminder_claimed_at is None


@pytest.mark.parametrize("hour,minute", [(0, 30), (3, 0), (12, 0), (23, 30)])
def test_reminder_sends_the_day_before_any_local_trial_end(db, enabled, monkeypatch, hour, minute):
    zone = ZoneInfo("America/Los_Angeles")
    send_at = datetime(2027, 1, 1, 10, tzinfo=zone)
    end = datetime(2027, 1, 2, hour, minute, tzinfo=zone)
    user = mk(db, tz=zone.key)
    row = subscription(db, user, expires_at=end.astimezone(timezone.utc))
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: play_data(end=end))
    sender = FakeSender()
    for wrong_time in (send_at - timedelta(days=1), send_at - timedelta(minutes=1),
                       send_at + timedelta(hours=10, minutes=1), send_at + timedelta(days=1)):
        assert trial_end.run_trial_end_once(db, sender, wrong_time).sent == 0
    assert trial_end.run_trial_end_once(db, sender, send_at, dry_run=True).sent == 1
    assert sender.calls == [] and row.trial_end_reminder_claimed_at is None
    assert trial_end.run_trial_end_once(db, sender, send_at).sent == 1
    (_, push), = sender.calls
    assert end.date() == send_at.date() + timedelta(days=1)
    assert push.title == "Your Premium continues tomorrow"
    assert push.body == "Your plan starts tomorrow."


def test_reminder_formats_the_app_display_price_without_extra_decimals(db, enabled, monkeypatch):
    user = mk(db)
    subscription(db, user, renewal_price={"amount_micros": 299_000_000, "currency": "INR"})
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: play_data())
    sender = FakeSender()
    assert trial_end.run_trial_end_once(db, sender, NOW).sent == 1
    assert sender.calls[0][1].body == "₹299 a month. Your best time today is ready."


def test_requires_an_active_phone_and_does_not_retry_a_push_attempt(db, enabled, monkeypatch):
    user = mk(db)
    row = subscription(db, user)
    device = db.scalar(select(DeviceToken))
    device.disabled_at = NOW
    db.commit()
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: play_data())
    sender = FakeSender("retry")
    assert trial_end.run_trial_end_once(db, sender, NOW).sent == 0
    assert sender.calls == [] and row.trial_end_reminder_claimed_at is None
    device.disabled_at = None
    db.commit()
    assert trial_end.run_trial_end_once(db, sender, NOW).failed == 1
    assert trial_end.run_trial_end_once(db, sender, NOW).failed == 0
    assert len(sender.calls) == 1


def test_export_and_deletion_include_reminder_claim(api, enabled):
    headers = login(api)
    profile(api, headers)
    api.post("/v1/me/paywall-seen", headers=headers)
    with api.session_factory() as db:
        user = db.scalar(select(User))
        row = subscription(db, user, trial_end_reminder_claimed_at=NOW,
                           renewal_price={"amount_micros": 299_000_000, "currency": "INR"})
        row_id = row.id
    response = api.get("/v1/me/export", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    claimed = data["subscriptions"][0]["trial_end_reminder_claimed_at"]
    assert aware(datetime.fromisoformat(claimed)) == NOW
    assert data["subscriptions"][0]["renewal_price"] == {"amount_micros": 299_000_000, "currency": "INR"}
    assert {"open_start", "early_paywall"} <= data["account"].keys()
    assert data["paywall_seen_at"]
    assert api.delete("/v1/me", headers=headers).status_code == 204
    with api.session_factory() as db:
        assert db.get(Subscription, row_id) is None
        assert db.scalar(select(User)) is None


def test_migration_keeps_old_subscription_writes(engine, monkeypatch):
    if engine.dialect.name != "postgresql":
        pytest.skip("exercises the production migration dialect")
    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    with Session(engine) as session:
        user_id = mk(session).id
    insert = text("INSERT INTO subscriptions (user_id, product_id, source, purchase_token, expires_at, "
                  "auto_renewing, trial, created_at, updated_at) "
                  "VALUES (:user_id, 'monthly', 'google', :token, now(), true, true, now(), now())")
    try:
        command.downgrade(cfg, "0035")
        with engine.begin() as conn:
            conn.execute(insert, {"user_id": user_id, "token": "before"})
        command.upgrade(cfg, "0036")
        with engine.begin() as conn:
            conn.execute(insert, {"user_id": user_id, "token": "after"})
            assert conn.execute(text("SELECT purchase_token, trial_end_reminder_claimed_at, renewal_price "
                                     "FROM subscriptions ORDER BY purchase_token")).all() == [
                                         ("after", None, None), ("before", None, None)]
    finally:
        command.upgrade(cfg, "head")
        get_settings.cache_clear()
