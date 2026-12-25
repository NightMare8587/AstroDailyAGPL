from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

from astrodaily.models import BirthProfile, InboxMessage, NotificationLog, User
from astrodaily.notify import worship

from test_notifications import TOKEN_A, FakeSender, db, login, mk  # noqa: F401

IST = timezone(timedelta(hours=5, minutes=30))


def at(m, d, h, mi):
    return datetime(2025, m, d, h, mi, tzinfo=IST).astimezone(timezone.utc)


def run(db, sender, now, **kw):
    return worship.run_worship_once(db, sender, now=now, **kw)


@pytest.mark.parametrize("day, title", [
    ((11, 3), "Monday is Shiva's day"),
    ((11, 4), "Tuesday is Hanuman's day"),
    ((11, 5), "Wednesday is Ganesha's day"),
    ((11, 6), "Thursday is Vishnu's day"),
    ((11, 7), "Friday is Lakshmi's day"),
    ((11, 8), "Saturday is Shani's day"),
    ((11, 9), "Sunday is Surya's day"),
])
def test_each_weekday_names_its_deity_and_a_tap_opens_the_worship_screen(db, day, title):
    u = mk(db)
    u.notification_prefs.worship_enabled = True
    db.commit()
    s = FakeSender()
    assert run(db, s, at(*day, 6, 50)).sent == 1
    push = s.calls[0][1]
    assert push.title == title and push.data["click_action"] == "worship" and "mantra" in push.body
    assert db.scalar(select(InboxMessage.title)) == title  # it is in the bell too


def test_off_by_default(db):
    mk(db)  # a person who never turned it on
    s = FakeSender()
    assert run(db, s, at(11, 4, 6, 50)).considered == 0 and s.calls == []


def test_sent_once_a_day_at_its_time_only(db):
    u = mk(db)
    u.notification_prefs.worship_enabled = True
    db.commit()
    s = FakeSender()
    assert run(db, s, at(11, 4, 6, 30)).sent == 0          # before 06:45
    assert run(db, s, at(11, 4, 6, 50)).sent == 1
    assert run(db, s, at(11, 4, 7, 5)).sent == 0           # not twice
    assert run(db, s, at(11, 4, 12, 0)).sent == 0          # and not at noon
    assert len(s.calls) == 1 and db.scalar(select(NotificationLog.kind)) == "worship"


def test_hindi(db):
    u = mk(db, language="hi")
    u.notification_prefs.worship_enabled = True
    db.commit()
    s = FakeSender()
    run(db, s, at(11, 4, 6, 50))
    assert s.calls[0][1].title == "मंगलवार हनुमान जी का दिन है"


def test_language_changed_in_me_switches_existing_device_pushes(client, db):
    h = login(client)
    assert client.post("/v1/me/devices", headers=h, json={"token": TOKEN_A, "platform": "android"}).status_code == 201
    user = db.scalar(select(User))
    db.add(BirthProfile(user_id=user.id, label="Me", birth_date=date(1990, 5, 15), birth_time=time(10, 0),
                        latitude=28.65, longitude=77.23, timezone="Asia/Kolkata", place_name="Delhi"))
    db.commit()
    assert client.put("/v1/me/notifications", headers=h, json={"worship_enabled": True}).status_code == 200
    assert client.patch("/v1/me", headers=h, json={"language": "hi"}).status_code == 200
    db.expire_all()
    s = FakeSender()
    assert run(db, s, at(11, 4, 6, 50)).sent == 1
    assert s.calls[0][0] == TOKEN_A
    assert s.calls[0][1].title == "मंगलवार हनुमान जी का दिन है"


def test_dry_run_sends_and_writes_nothing(db):
    u = mk(db)
    u.notification_prefs.worship_enabled = True
    db.commit()
    s = FakeSender()
    assert run(db, s, at(11, 4, 6, 50), dry_run=True).sent == 1
    assert s.calls == [] and db.scalar(select(NotificationLog)) is None


def test_api_switch_is_off_until_turned_on(client):
    from test_notifications import login
    h = login(client)
    assert client.get("/v1/me/notifications", headers=h).json()["worship_enabled"] is False
    r = client.put("/v1/me/notifications", json={"worship_enabled": True}, headers=h)
    assert r.json()["worship_enabled"] is True and r.json()["extras_enabled"] is True
