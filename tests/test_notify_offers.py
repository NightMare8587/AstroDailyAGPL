from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from astrodaily.billing.service import aware
from astrodaily.config import get_settings
from astrodaily.content.catalog import EMPTY
from astrodaily.models import ChatUsage, InboxMessage, NotificationLog, Subscription, User
from astrodaily.notify import extras, offers

from test_notifications import IST, FakeSender, db, login, mk  # noqa: F401


def at(day, hour, minute=0):
    return datetime(2025, 11, day, hour, minute, tzinfo=IST).astimezone(timezone.utc)


def run(db, sender, now, **kw):
    return offers.run_offers_once(db, sender, now=now, **kw)


def sent_offer(db, user, kind, when):
    db.add(NotificationLog(user_id=user.id, kind=kind, local_date=when.astimezone(IST).date(), status="sent",
                           created_at=when, updated_at=when))


def usage(db, user, when, *, topic=False):
    db.add(ChatUsage(user_id=user.id, created_at=when, topic=topic))


def subscription(db, user, expires, *, created=None):
    db.add(Subscription(user_id=user.id, product_id="monthly", source="google", purchase_token="test-purchase",
                        created_at=created or expires - timedelta(days=30), expires_at=expires))


@pytest.fixture
def live_offers(monkeypatch):
    monkeypatch.setenv("OFFERS_LIVE", "true")
    get_settings.cache_clear()


def test_paywall_and_notifications_api(client, db, monkeypatch):
    monkeypatch.setenv("OFFERS_LIVE", "false")
    get_settings.cache_clear()
    path = "/v1/me/paywall-seen"
    assert client.post(path).status_code == 401
    h = login(client, consent=False)
    monkeypatch.setattr("astrodaily.api.notification_routes.utcnow", lambda: at(6, 12))
    r = client.post(path, headers=h)
    assert r.status_code == 204 and r.content == b""
    monkeypatch.setattr("astrodaily.api.notification_routes.utcnow", lambda: at(7, 12))
    assert client.post(path, headers=h).status_code == 204
    assert aware(db.scalar(select(User)).paywall_seen_at) == at(7, 12)
    prefs = "/v1/me/notifications"
    assert client.get(prefs, headers=h).json()["offers_enabled"] is True
    assert client.patch("/v1/me", headers=h, json={"consent_version": "2026-11"}).status_code == 200
    assert client.put(prefs, headers=h, json={"offers_enabled": False}).json()["offers_enabled"] is False
    r = client.put(prefs, headers=h, json={"daily_enabled": False})
    assert r.json()["offers_enabled"] is False
    assert client.get("/v1/me/export", headers=h).json()["notifications"]["offers_enabled"] is False


def test_default_rollout_sends_nothing_even_with_trial_enabled(db, monkeypatch):
    monkeypatch.delenv("OFFERS_LIVE", raising=False)
    monkeypatch.setenv("OFFER_TRIAL_LIVE", "true")
    get_settings.cache_clear()
    assert get_settings().offers_live is False
    u = mk(db)
    u.created_at = at(6, 10)
    db.commit()
    s = FakeSender()
    for now in (at(9, 11), at(9, 18, 5)):
        assert run(db, s, now, dry_run=True).sent == 0
        assert run(db, s, now).sent == 0
    assert not s.calls
    assert db.scalar(select(NotificationLog)) is None
    assert db.scalar(select(InboxMessage)) is None


def test_disabling_rollout_restores_free_preview_even_after_an_offer(db, monkeypatch):
    monkeypatch.setenv("OFFERS_LIVE", "false")
    get_settings.cache_clear()
    u = mk(db)
    assert u.notification_prefs.offers_enabled is True
    sent_offer(db, u, offers.WEEK, at(9, 18))
    db.commit()
    s = FakeSender()
    now = at(9, 18, 5)
    assert extras.run_extras_once(db, s, EMPTY, now=now).sent == 1
    push = s.calls[0][1]
    assert push.data == {"type": "week", "click_action": "week"}
    assert push.body == "Your week is ready. Tap to see which days suit you."


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_abandon_is_next_local_day_and_written_to_inbox_once(db, live_offers, lang):
    u = mk(db, profile=False, language=lang)
    u.paywall_seen_at = at(5, 23, 50)
    db.commit()
    s = FakeSender()
    assert run(db, s, at(5, 19)).sent == 0
    assert run(db, s, at(6, 18, 59)).sent == 0
    assert run(db, s, at(6, 19), dry_run=True).sent == 1
    assert db.scalar(select(NotificationLog)) is None and not s.calls
    assert run(db, s, at(6, 19)).sent == 1
    assert run(db, s, at(6, 19, 5)).sent == 0
    push = s.calls[0][1]
    assert push.data == {"type": "offer_abandon", "campaign": "offer_abandon", "click_action": "premium"}
    assert push.body == {
        "en": "Explore what’s included with AstroDaily Premium.",
        "hi": "देखें कि AstroDaily प्रीमियम में क्या मिलता है।",
    }[lang]
    inbox = db.scalars(select(InboxMessage)).one()
    assert (inbox.body, inbox.click_action) == (push.body, "premium")


@pytest.mark.parametrize("reason", ["premium", "bought", "consent", "device", "switch"])
def test_abandon_requires_eligibility(db, reason, live_offers):
    u = mk(db, consent=reason != "consent", device=None if reason == "device" else "active-token")
    u.paywall_seen_at = at(5, 12)
    if reason == "premium":
        subscription(db, u, at(10, 12))
    if reason == "bought":
        subscription(db, u, at(6, 12), created=at(5, 15))
    if reason == "switch":
        u.notification_prefs.offers_enabled = False
    db.commit()
    s = FakeSender()
    assert run(db, s, at(6, 19)).sent == 0 and not s.calls


def test_claim_is_durable_before_send_and_failures_retry(db, live_offers):
    u = mk(db)
    u.paywall_seen_at = at(5, 12)
    db.commit()
    assert run(db, FakeSender("retry"), at(6, 19)).failed == 1
    assert db.scalar(select(InboxMessage)) is None

    class CheckClaim(FakeSender):
        def send(self, token, push):
            from sqlalchemy.orm import Session
            with Session(db.bind) as other:
                row = other.scalars(select(NotificationLog)).one()
                assert (row.status, row.attempts) == ("sending", 2)
            return super().send(token, push)

    assert run(db, CheckClaim(), at(6, 19, 5)).sent == 1
    assert db.scalars(select(InboxMessage)).one()


@pytest.mark.parametrize("reset,due", [
    ((5, 14, 5), (5, 14, 6)),
    ((5, 7, 0), (5, 9, 0)),
    ((5, 21, 0), (6, 9, 0)),
    ((5, 23, 55), (6, 9, 0)),
])
def test_quota_sends_at_first_reopened_slot_or_next_nine(db, monkeypatch, reset, due, live_offers):
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "2")
    get_settings.cache_clear()
    u = mk(db)
    first = at(*reset) - timedelta(days=1)
    usage(db, u, first)
    usage(db, u, first + timedelta(minutes=10))
    usage(db, u, first + timedelta(hours=1), topic=True)
    db.commit()
    s = FakeSender()
    assert run(db, s, at(*due) - timedelta(minutes=1)).sent == 0
    assert run(db, s, at(*due)).sent == 1
    assert s.calls[0][1].data["campaign"] == "offer_quota"
    assert run(db, s, at(*due) + timedelta(minutes=5)).sent == 0


@pytest.mark.parametrize("hours,topic", [(1, True), (25, False)])
def test_quota_ignores_topic_and_main_usage_that_never_filled_the_window(db, monkeypatch, hours, topic, live_offers):
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "2")
    get_settings.cache_clear()
    u = mk(db)
    usage(db, u, at(4, 12))
    usage(db, u, at(4, 12) - timedelta(hours=hours), topic=topic)
    db.commit()
    assert run(db, FakeSender(), at(5, 12, 5)).sent == 0


@pytest.mark.parametrize("language,body", [
    ("en", "With Premium, ask Dhruv as much as you like."),
    ("hi", "प्रीमियम के साथ ध्रुव से जितना चाहें, उतना पूछें।"),
])
def test_quota_offer_words_and_only_for_free_accounts(db, monkeypatch, language, body, live_offers):
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "1")
    get_settings.cache_clear()
    free = mk(db, language=language)
    paying = mk(db, sub="paying", device="paying-device")
    subscription(db, paying, datetime.now(timezone.utc) + timedelta(days=3650), created=at(1, 12))
    usage(db, free, at(4, 12))
    usage(db, paying, at(4, 12))
    db.commit()
    s = FakeSender()
    assert run(db, s, at(5, 12, 5)).sent == 1
    assert s.calls[0][1].body == body and s.calls[0][1].data["campaign"] == "offer_quota"


def test_trial_flag_and_subscription_history(db, monkeypatch, live_offers):
    u = mk(db, language="hi")
    u.created_at = at(3, 22)
    db.commit()
    s = FakeSender()
    assert run(db, s, at(6, 11)).sent == 0
    monkeypatch.setenv("OFFER_TRIAL_LIVE", "true")
    get_settings.cache_clear()
    assert run(db, s, at(6, 10, 59)).sent == 0
    assert run(db, s, at(6, 11)).sent == 1
    push = s.calls[0][1]
    assert push.data["campaign"] == "offer_trial" and "मुफ़्त" in push.body
    u.created_at = at(4, 22)
    db.commit()
    assert run(db, s, at(7, 11)).sent == 0  # once ever, even if the apparent local signup day changes
    other = mk(db, sub="past", device="other-device")
    other.created_at = at(4, 22)
    subscription(db, other, at(6, 11))
    db.commit()
    assert run(db, s, at(7, 11)).sent == 0


@pytest.mark.parametrize("enabled", [True, False])
def test_sunday_offer_replaces_only_the_free_preview(db, enabled, live_offers):
    u = mk(db)
    u.notification_prefs.offers_enabled = enabled
    db.commit()
    s = FakeSender()
    now = at(9, 18, 5)
    assert extras.run_extras_once(db, s, EMPTY, now=now).sent == int(not enabled)
    assert run(db, s, now).sent == int(enabled)
    assert len(s.calls) == 1
    assert s.calls[0][1].data["click_action"] == ("premium" if enabled else "week")
    u.notification_prefs.offers_enabled = not enabled
    db.commit()
    assert extras.run_extras_once(db, s, EMPTY, now=now).sent == run(db, s, now).sent == 0


def test_limits_are_shared_and_rolling_then_pause_for_thirty_days(db, live_offers):
    u = mk(db)
    third = at(9, 18)
    sent_offer(db, u, offers.ABANDON, at(2, 19))
    sent_offer(db, u, offers.QUOTA, at(8, 9))
    db.commit()
    s = FakeSender()
    assert run(db, s, third).sent == 0  # both offers are within seven rolling days
    third = at(9, 19)
    assert run(db, s, third).sent == 1
    assert aware(u.offers_paused_until) == third + timedelta(days=30)
    u.paywall_seen_at = at(15, 11)
    db.commit()
    assert run(db, s, at(16, 18)).sent == 0  # a view during the pause leaves its end date intact
    after = third + timedelta(days=30)
    u.paywall_seen_at = after - timedelta(days=1)
    db.commit()
    assert run(db, s, after).sent == 1


def test_a_view_resets_the_unopened_streak_and_daily_cap_crosses_campaigns(db, live_offers):
    u = mk(db)
    sent_offer(db, u, offers.QUOTA, at(1, 9))
    sent_offer(db, u, offers.WEEK, at(2, 18))
    u.paywall_seen_at = at(8, 15)
    db.commit()
    s = FakeSender()
    assert run(db, s, at(9, 18)).sent == 1
    assert run(db, s, at(9, 19)).sent == 0  # abandon would otherwise be due
    assert u.offers_paused_until is None
