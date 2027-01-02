"""The daily notification plan (notify/plan.py). The long test runs the real send run for 14 days over every kind of
account and checks the limit, the gaps, the repeats and the quiet hours on what was actually sent."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from itertools import product
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from astrodaily.config import get_settings
from astrodaily.models import (BirthProfile, DeviceToken, FeatureOpen, NotificationLog, NotificationPrefs, Subscription,
                               User)
from astrodaily.notify import plan, trial_end
from astrodaily.notify.plan_texts import TEXTS
from astrodaily.tools.send_notifications import run_all
from test_notifications import FakeSender, db, login  # noqa: F401

START = date(2027, 1, 11)  # a Monday
ZONES = ("Asia/Kolkata", "Europe/London", "America/New_York")
PLACES = {"Asia/Kolkata": (28.65, 77.23), "Europe/London": (51.5, -0.12), "America/New_York": (40.71, -74.0)}
IST = "Asia/Kolkata"


@pytest.fixture(autouse=True)
def _plan_on(monkeypatch):
    monkeypatch.setenv("NOTIFY_PLAN_ENABLED", "true")
    monkeypatch.setenv("DAILY_HOROSCOPE_REQUIRES_PREMIUM", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def person(db, name="u", *, tz=IST, language="en", exact=True, tier="free", plan_phone=1, level=None,
           now=None, profile=True, **prefs):
    lat, lon = PLACES[tz]
    now = now or at(START, "06:00", tz)
    u = User(google_sub=name, email=f"{name}@example.com", language=language, consented_at=now,
             created_at=now - timedelta(days=30), app_opened_at=now)
    db.add(u)
    db.flush()
    if profile:
        db.add(BirthProfile(user_id=u.id, label="Me", birth_date=date(1990, 5, 15),
                            birth_time=time(10, 0) if exact else None, moon_sign=None if exact else 4,
                            latitude=lat, longitude=lon, timezone=tz, place_name="City"))
    values = {"daily_enabled": True, "extras_enabled": True, "transit_enabled": True, **prefs}
    db.add(NotificationPrefs(user_id=u.id, daily_time=time(7, 30), push_level=level, **values))
    db.add(DeviceToken(user_id=u.id, token=f"token-{name}".ljust(32, "x"), platform="android", plan=plan_phone,
                       last_seen_at=now))
    if tier != "free":
        db.add(Subscription(user_id=u.id, product_id="monthly", source="google", purchase_token=f"pt-{name}",
                            trial=tier == "trial", auto_renewing=True,
                            expires_at=at(START + timedelta(days=5 if tier == "trial" else 400), "12:00", tz)))
    db.commit()
    return u


def at(day: date, clock: str, tz: str = IST) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock), tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)


def store_says(monkeypatch, sub):
    """Google Play as the reminder reads it: an active trial ending when our row says."""
    monkeypatch.setattr(trial_end.GoogleVerifier, "fetch", lambda *_: {"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE"})
    monkeypatch.setattr(trial_end.GoogleVerifier, "info", lambda *_: SimpleNamespace(
        trial=True, auto_renewing=True, expires_at=plan.aware(sub.expires_at), product_id="monthly"))


def run(db, now, sender=None):
    sender = sender or FakeSender()
    runs = run_all(db, sender, now=now)
    assert [e for r in runs.values() for e in r.errors] == []
    return sender


def day_of(db, user, day=START, tz=IST, every=5, sender=None):
    sender = sender or FakeSender()
    moment = at(day, "00:00", tz)
    while moment < at(day + timedelta(days=1), "00:00", tz):
        run(db, moment, sender)
        moment += timedelta(minutes=every)
    return rows_of(db, user, day)


def rows_of(db, user, day=None):
    q = select(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.status == "sent")
    if day:
        q = q.where(NotificationLog.local_date == day)
    return sorted((r for r in db.scalars(q) if r.kind.startswith("p:")), key=lambda r: (plan.aware(r.created_at), r.id))


def opened(db, user, when):
    plan.record_open(user, when)
    db.commit()


# ---------------------------------------------------------------- fourteen days, every kind of account

def test_fourteen_days_keep_every_rule(db):
    people = []
    for i, (tier, exact, language, tz) in enumerate(product(("free", "trial", "premium"), (True, False), ("en", "hi"),
                                                           ZONES)):
        people.append((person(db, f"p{i}", tz=tz, language=language, exact=exact, tier=tier,
                              now=at(START, "00:00", tz)), tier, exact, language, tz))
    sender = FakeSender()
    sent_at = []  # (token, push, moment)
    moment = at(START, "00:00", IST)
    end = at(START + timedelta(days=14), "00:00", "America/New_York")
    opened_days = set()
    while moment < end:
        for u, *_, tz in people:  # everyone opens the app each morning, so nobody turns quiet
            local = moment.astimezone(ZoneInfo(tz))
            if local.hour == 6 and (u.id, local.date()) not in opened_days:
                opened_days.add((u.id, local.date()))
                plan.record_open(u, moment)
        db.commit()
        before = len(sender.calls)
        run(db, moment, sender)
        sent_at += [(token, push, moment) for token, push in sender.calls[before:]]
        moment += timedelta(minutes=15)

    by_token = defaultdict(list)
    for token, push, when in sent_at:
        by_token[token].append((push, when))
    for u, tier, exact, language, tz in people:
        zone = ZoneInfo(tz)
        got = by_token[u.devices[0].token]
        label = f"{tier} exact={exact} {language} {tz}"
        days = defaultdict(list)
        for push, when in got:
            local = when.astimezone(zone)
            assert time(7) <= local.time() < time(22), (label, local)  # quiet hours
            assert 0 < push.ttl <= 3600 and local + timedelta(seconds=push.ttl) <= local.replace(
                hour=22, minute=0) or push.ttl == 60, (label, local, push.ttl)
            assert push.channel in ("morning", "evening", "night", "fasts_worship", "offers"), label
            assert "{" not in push.title + push.body, (label, push)
            assert push.data["click_action"], label
            if START <= local.date() < START + timedelta(days=14):
                days[local.date()].append((push, local))
        assert len(days) == 14, (label, sorted(days))
        for day, messages in days.items():
            assert len(messages) <= 6, (label, day, [m[0].data for m in messages])
            for (_, first), (_, second) in zip(messages, messages[1:]):
                assert second - first >= timedelta(minutes=60), (label, day, first, second)
        # repeats, from the log
        rows = rows_of(db, u)
        texts = defaultdict(list)
        features = defaultdict(set)
        for r in rows:
            if r.template in plan.TEXT_BY_ID:
                texts[r.template].append(r.local_date)
            f = plan.feature_of(r.template)
            if f:
                assert f not in features[r.local_date], (label, r.local_date, f)
                features[r.local_date].add(f)
        for template, seen in texts.items():
            if template.startswith("week"):
                continue
            assert all((b - a).days >= 14 for a, b in zip(seen, seen[1:])), (label, template, seen)
        for day, today in features.items():
            again = today & features.get(day - timedelta(days=1), set()) - {"planets", "solar", "week", "dasha", "sky",
                                                                           "fasts", "your_day"}
            assert not again, (label, day, again)
        # what an account may get
        for r in rows:
            text = plan.TEXT_BY_ID.get(r.template)
            if text and text.premium:
                assert tier != "free", (label, r.template)
            if r.template in plan.TEXT_BY_ID and plan.TEXT_BY_ID[r.template].feature in ("planets", "yogas", "dasha",
                                                                                          "chart", "love", "match"):
                assert exact, (label, r.template)
        morning = [r.template for r in rows if r.kind == "p:m1"]
        assert len(morning) >= 13 and all((t == "day") is not exact for t in morning), (label, morning)
        assert sum(map(len, days.values())) >= 60, (label, sum(map(len, days.values())))


# ---------------------------------------------------------------- the number, the switches and the quiet rule

@pytest.mark.parametrize("cap,places", [(6, "m1 m2 e1 e2 n1 n2"), (4, "m1 e1 e2 n1"), (2, "m1 n1"), (1, "m1"),
                                        (0, "")])
def test_the_daily_number_closes_places(db, monkeypatch, cap, places):
    monkeypatch.setenv("NOTIFY_PLAN_DAILY", str(cap))
    get_settings.cache_clear()
    u = person(db, tier="premium")
    assert {r.kind for r in day_of(db, u)} == {f"p:{s}" for s in places.split()}


def test_a_bad_daily_number_means_two(monkeypatch):
    for raw, want in (("six", 2), ("-1", 2), ("99", 2), ("4", 4), ("", 6)):
        monkeypatch.setenv("NOTIFY_PLAN_DAILY", raw)
        get_settings.cache_clear()
        assert get_settings().notify_plan_daily == want, raw


@pytest.mark.parametrize("level,places", [("all", 6), ("fewer", 2), ("off", 0)])
def test_the_setting(db, level, places):
    u = person(db, tier="premium", level=level)
    assert len(day_of(db, u)) == places


@pytest.mark.parametrize("old", ["off", "important"])
def test_people_who_had_turned_it_down_do_not_get_more(db, old):
    u = person(db, tier="premium", dhruv_frequency=old)
    rows = day_of(db, u)
    assert len(rows) <= (0 if old == "off" else 1) and all(r.template not in plan.TEXT_BY_ID for r in rows)


@pytest.mark.parametrize("quiet_days,want", [(0, 6), (1, 6), (2, 4), (3, 4), (4, 2), (6, 2), (7, 0), (29, 0), (30, 0)])
def test_quiet_rule(db, quiet_days, want):
    u = person(db, tier="premium")  # a Monday
    u.app_opened_at = at(START - timedelta(days=quiet_days + 1), "09:00")
    db.commit()
    assert len(day_of(db, u)) == want


@pytest.mark.parametrize("quiet_days,want", [(7, 1), (29, 1), (30, 0)])
def test_quiet_for_a_week_gets_the_sunday_message_only(db, quiet_days, want):
    sunday = START + timedelta(days=6)
    u = person(db, tier="premium")
    u.app_opened_at = at(sunday - timedelta(days=quiet_days + 1), "09:00")
    db.commit()
    rows = day_of(db, u, sunday)
    assert [r.kind for r in rows] == ["p:e1"] * want and [r.template for r in rows] == ["week"] * want


def test_opening_the_app_brings_the_six_back_the_next_day_and_not_the_same_day(db):
    u = person(db, tier="premium")
    u.app_opened_at = at(START - timedelta(days=6), "09:00")
    db.commit()
    opened(db, u, at(START, "06:00"))
    assert len(day_of(db, u)) == 2
    assert len(day_of(db, u, START + timedelta(days=1))) == 6


def test_trial_end_worship_and_fasts_always_go_out_and_use_places(db, monkeypatch):
    monkeypatch.setenv("OPEN_START_FROM", "2026-01-01T00:00:00Z")
    monkeypatch.setenv("FCM_SERVICE_ACCOUNT_JSON", "set")  # the send run only rehearses this reminder without it
    get_settings.cache_clear()
    u = person(db, tier="trial", worship_enabled=True, fasts="ekadashi,pradosh,chaturthi,purnima,amavasya,shivratri")
    sub = u.subscriptions[0]
    store_says(monkeypatch, sub)
    # a day before a fast, with the trial ending the next day too
    day = next(START + timedelta(days=n) for n in range(30) if plan._fasts(
        START + timedelta(days=n + 1), START + timedelta(days=n + 1), *PLACES[IST], IST,
        ("ekadashi", "pradosh", "chaturthi", "purnima", "amavasya", "shivratri")))
    sub.expires_at = at(day + timedelta(days=1), "12:00")
    u.app_opened_at = at(day, "06:00")
    db.commit()
    rows = day_of(db, u, day)
    kinds = [r.kind for r in rows]
    assert "p:worship" in kinds and "p:trial" in kinds and any(k.startswith("p:f:") for k in kinds), kinds
    assert "p:m2" not in kinds and "p:e2" not in kinds and len(kinds) <= 6, kinds
    # they go even to someone who chose "Off"
    u.notification_prefs.push_level = "off"
    db.commit()
    db.query(NotificationLog).delete()
    u.subscriptions[0].trial_end_reminder_claimed_at = None
    db.commit()
    assert {r.kind.split(":")[1] for r in day_of(db, u, day)} == {"worship", "trial", "f"}


def test_a_fast_reminder_is_not_lost_when_the_day_is_full(db, monkeypatch):
    monkeypatch.setenv("NOTIFY_PLAN_DAILY", "1")
    get_settings.cache_clear()
    u = person(db, fasts="ekadashi,pradosh,chaturthi,purnima,amavasya,shivratri")
    day = next(START + timedelta(days=n) for n in range(30) if plan._fasts(
        START + timedelta(days=n + 1), START + timedelta(days=n + 1), *PLACES[IST], IST,
        ("ekadashi", "pradosh", "chaturthi", "purnima", "amavasya", "shivratri")))
    u.app_opened_at = at(day, "06:00")
    db.commit()
    assert any(r.kind.startswith("p:f:") for r in day_of(db, u, day))


def test_late_messages_are_dropped_after_45_minutes(db):
    u = person(db)
    run(db, at(START, "08:16"))
    assert rows_of(db, u) == []
    run(db, at(START, "08:15"))
    assert [r.kind for r in rows_of(db, u)] == ["p:m1"]


def test_a_run_repeated_or_retried_never_sends_twice(db):
    u = person(db)
    failing = FakeSender("failed")
    run(db, at(START, "07:30"), failing)
    assert len(failing.calls) == 1 and rows_of(db, u) == []
    ok = FakeSender()
    for minutes in (35, 35, 40, 40, 45):
        run(db, at(START, f"07:{minutes}"), ok)
    assert len(ok.calls) == 1 and [r.attempts for r in rows_of(db, u)] == [2]


def test_offers_are_for_free_accounts_at_1845_once_a_week(db, monkeypatch):
    monkeypatch.setenv("OFFERS_LIVE", "true")
    get_settings.cache_clear()
    free, paid = person(db, "free"), person(db, "paid", tier="premium")
    sender = FakeSender()
    for n in range(8):
        day = START + timedelta(days=n)
        for u in (free, paid):
            u.paywall_seen_at = at(day - timedelta(days=1), "12:00")
            plan.record_open(u, at(day, "06:00"))
        db.commit()
        run(db, at(day, "18:45"), sender)
    from astrodaily.notify import offers
    sent = [r for r in db.scalars(select(NotificationLog)) if r.kind in offers.KINDS]
    assert {r.user_id for r in sent} == {free.id} and [r.local_date for r in sorted(sent, key=lambda r: r.id)] == [
        START, START + timedelta(days=7)]
    assert sum(push.channel == "offers" for _, push in sender.calls) == 2


def test_no_place_and_no_birth_time_skip_the_sky_texts_that_need_them(db):
    u = person(db, profile=False)
    assert day_of(db, u) == []


def test_a_failed_calculation_skips_the_text_only(db, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no ephemeris")
    monkeypatch.setattr(plan.plan_sky, "planets_up", broken)
    monkeypatch.setattr(plan.plan_sky, "sunset", broken)
    u = person(db, tier="premium")
    assert len(day_of(db, u)) == 6
    assert not {r.template for r in rows_of(db, u)} & {"57", "58", "59", "60"}


def test_a_feature_opened_today_is_left_out(db):
    u = person(db, tier="premium")
    plan.record_features(db, u, ["planet_story", "solar"], at(START, "06:00"))
    db.commit()
    assert not [r for r in day_of(db, u) if plan.feature_of(r.template) == "solar"]


# ---------------------------------------------------------------- switch off, and older apps

def test_switch_off_is_as_before(db, monkeypatch):
    monkeypatch.setenv("NOTIFY_PLAN_ENABLED", "false")
    get_settings.cache_clear()
    u = person(db)
    sender = FakeSender()
    for clock in ("07:30", "10:00", "18:45", "20:15"):
        runs = run_all(db, sender, now=at(START, clock))
        assert "plan" not in runs
    assert rows_of(db, u) == [] and all(p.channel == "daily" and p.ttl is None for _, p in sender.calls)
    assert "daily" in {r.kind for r in db.scalars(select(NotificationLog))}


def test_an_older_app_keeps_the_old_messages_and_a_new_one_gets_only_the_plan(db):
    old, new = person(db, "old", plan_phone=0), person(db, "new")
    day_of(db, old, every=15)
    kinds = lambda u: {r.kind for r in db.scalars(select(NotificationLog).where(NotificationLog.user_id == u.id))}
    assert "daily" in kinds(old) and not any(k.startswith("p:") for k in kinds(old))
    assert kinds(new) and all(k.startswith("p:") for k in kinds(new))


def test_a_hand_written_message_uses_a_place(db):
    u = person(db)
    rows = [plan.claim_hand(db, u, at(START, f"{h:02}:00")) for h in range(8, 16)]
    assert sum(r is not None for r in rows) == 6
    assert plan.claim_hand(db, u, at(START, "23:00")) is None
    u.notification_prefs.push_level = "off"
    assert plan.claim_hand(db, u, at(START + timedelta(days=1), "10:00")) is None


# ---------------------------------------------------------------- where a tap goes

APP_TARGETS = {"today", "today:colour", "today:food", "today:travel", "today:hair", "today:rahu", "today:horoscope",
               "today:best_time", "tomorrow", "calendar", "date_check", "match", "fasts", "love", "muhurta", "yogas",
               "dasha", "chart", "ask", "solar", "sounds", "sky", "week", "worship", "dhruv",
               *(f"planet:{a}" for a in ("career", "money", "relationships", "health", "mind"))}


def test_every_text_has_a_target_the_app_opens():
    assert len({t.id for t in TEXTS}) == len(TEXTS)
    for t in TEXTS:
        if t.feature != "planets":
            assert plan.target_of(t.feature) in APP_TARGETS, t.feature


def test_every_text_can_be_filled_in_both_languages(db):
    """Each text on the first moment of a year it is true: nothing is left with an empty { }."""
    u = person(db, tier="premium")
    import random
    missing = {t.id for t in TEXTS if t.feature != "week"}
    for n in range(0, 60):
        for clock in ("10:00", "20:15", "00:30", "04:30"):
            p = plan.Person(db, u, u.profiles[0], None, at(START + timedelta(days=n), clock))
            for lang in ("en", "hi"):
                p.lang = lang
                for t in TEXTS:
                    if t.id in missing or lang == "hi":
                        push = plan.render(p, t, random.Random(n))
                        if push is not None:
                            assert "{" not in push.title + push.body and push.data["click_action"] in APP_TARGETS
                            missing.discard(t.id) if lang == "hi" else None
        if not missing:
            break
    assert missing <= {"85"}, missing


# ---------------------------------------------------------------- the API

def test_api_setting_open_report_and_tap(client):
    h = login(client)
    token = "t" * 32
    assert client.post("/v1/me/devices", headers=h, json={"token": token, "platform": "android", "plan": 1}).status_code < 300
    d = client.get("/v1/me/notifications", headers=h).json()
    assert d["plan"] is True and d["push_level"] == "all" and d["notified_today"] == []
    d = client.put("/v1/me/notifications", headers=h, json={"push_level": "off"}).json()
    assert d["push_level"] == "off" and d["dhruv_frequency"] == "off"
    assert client.put("/v1/me/notifications", headers=h, json={"push_level": "fewer"}).json()["push_level"] == "fewer"
    assert client.post("/v1/me/app-activity", headers=h,
                       json={"opened": True, "features": ["yogas", "planet_story", "nonsense"]}).status_code == 204
    with client.session_factory() as s:
        user = s.scalar(select(User))
        assert user.app_opened_at and {o.feature for o in s.scalars(select(FeatureOpen))} == {"yogas", "planets"}
        row = NotificationLog(user_id=user.id, kind="p:e1", local_date=date.today(), status="sent", template="29",
                              attempts=1)
        s.add(row)
        s.commit()
        nid = row.id
    other = login(client, "bob")
    assert client.post(f"/v1/me/notifications/{nid}/tapped", headers=other, json={"opened": True}).status_code == 404
    assert client.post(f"/v1/me/notifications/{nid}/tapped", headers=h, json={"opened": False}).status_code == 204
    assert client.post(f"/v1/me/notifications/{nid}/tapped", headers=h, json={"opened": True}).status_code == 204
    with client.session_factory() as s:
        row = s.get(NotificationLog, nid)
        assert row.tapped_at and row.opened_at
    export = client.get("/v1/me/export", headers=h).json()["notifications"]
    assert export["push_level"] == "fewer" and "yogas" in export["features_opened"]
    assert export["app_opened_at"] and export["app_opened_before"] is None  # opened on one day only
    [message] = export["sent"]
    assert message["message"] == "29" and message["date"] == date.today().isoformat()
    assert message["tapped_at"] and message["opened_at"]
    assert client.get("/v1/me/export", headers=other).json()["notifications"] is None  # never another person's


def test_export_has_the_opening_of_an_earlier_day_and_untapped_messages(client):
    h = login(client)
    client.post("/v1/me/devices", headers=h, json={"token": "t" * 32, "platform": "android", "plan": 1})
    with client.session_factory() as s:
        user = s.scalar(select(User))
        plan.record_open(user, datetime(2027, 1, 10, 6, tzinfo=timezone.utc))
        plan.record_open(user, datetime(2027, 1, 12, 6, tzinfo=timezone.utc))
        for kind, status in (("p:m1", "sent"), ("p:e1", "failed"), ("daily", "sent")):
            s.add(NotificationLog(user_id=user.id, kind=kind, local_date=date(2027, 1, 12), status=status,
                                  template="1", attempts=1))
        s.commit()
    export = client.get("/v1/me/export", headers=h).json()["notifications"]
    assert export["app_opened_before"].startswith("2027-01-10") and export["app_opened_at"].startswith("2027-01-12")
    assert export["sent"] == [{"date": "2027-01-12", "message": "1", "tapped_at": None, "opened_at": None}]
