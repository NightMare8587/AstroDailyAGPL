from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

from astrodaily.content import catalog as cat
from astrodaily.models import NotificationLog, NotificationPrefs
from astrodaily.notify import extras

from test_notifications import IST, FakeSender, db, login, mk  # noqa: F401


def at(m, d, h, mi):
    return datetime(2025, m, d, h, mi, tzinfo=IST).astimezone(timezone.utc)


def run(db, sender, now, **kw):
    return extras.run_extras_once(db, sender, cat.EMPTY, now=now, **kw)


def kinds(db):
    return sorted(r.kind for r in db.scalars(select(NotificationLog)).all() if r.kind.startswith("x:"))


@pytest.mark.parametrize("day, kind, hour, minute", [
    ((11, 5), "x:moonday", 8, 35),     # Full Moon
    ((11, 2), "x:moonday", 8, 35),     # Ekadashi
    ((11, 9), "x:week", 18, 5),        # a Sunday
    ((11, 10), "x:askguide", 18, 5),   # a big planet change today
    ((11, 3), "x:evening", 20, 5),     # nothing special: tomorrow's message
    ((11, 1), "x:sleep", 21, 35),      # one evening in four: the sound nudge instead
    ((11, 23), "x:moonsign", 10, 5),   # the Moon enters the person's own sign
    ((5, 15), "x:birthday", 10, 5),    # their birthday (born 15 May)
])
def test_the_right_message_goes_out_at_its_time(db, day, kind, hour, minute):
    u = mk(db)
    u.notification_prefs.offers_enabled = False
    db.commit()
    s = FakeSender()
    r = run(db, s, at(*day, hour, minute))
    assert (r.sent, r.failed) == (1, 0) and len(s.calls) == 1, s.calls
    assert kinds(db) == [kind]
    push = s.calls[0][1]
    assert push.title and push.body and push.data["click_action"]


def test_ekadashi_moonday_opens_fasts_while_full_moon_opens_today(db):
    u = mk(db)
    u.notification_prefs.offers_enabled = False
    db.commit()
    s = FakeSender()
    assert run(db, s, at(11, 2, 8, 35)).sent == 1  # Ekadashi
    assert s.calls[0][1].data["click_action"] == "fasts"

    db.query(NotificationLog).delete()
    db.commit()
    assert run(db, s, at(11, 5, 8, 35)).sent == 1  # Full Moon
    assert s.calls[1][1].data["click_action"] == "today"


def test_nothing_before_its_time_or_long_after(db):
    mk(db)
    s = FakeSender()
    assert run(db, s, at(11, 3, 19, 55)).sent == 0
    assert run(db, s, at(11, 3, 23, 30)).sent == 0
    assert s.calls == []


def test_at_most_one_extra_a_day_and_never_twice(db):
    mk(db)
    s = FakeSender()
    # 11 Nov: a planet change (18:00) outranks the evening message (20:00)
    run(db, s, at(11, 11, 18, 5))
    for h, m in ((18, 10), (20, 5), (21, 40)):
        assert run(db, s, at(11, 11, h, m)).sent == 0
    assert len(s.calls) == 1 and kinds(db) == ["x:askguide"]


def test_the_most_important_one_wins(db):
    mk(db)
    s = FakeSender()
    run(db, s, at(5, 15, 10, 5))  # birthday is chosen over whatever else applies that day
    assert kinds(db) == ["x:birthday"]


def test_switch_off_sends_nothing(db):
    u = mk(db)
    u.notification_prefs.extras_enabled = False
    db.commit()
    s = FakeSender()
    assert run(db, s, at(11, 3, 20, 5)).sent == 0 and s.calls == []


def test_a_failed_send_retries_up_to_three_times(db):
    mk(db)
    s = FakeSender("error")
    assert run(db, s, at(11, 3, 20, 5)).failed == 1
    assert run(db, s, at(11, 3, 20, 10)).failed == 1
    assert run(db, s, at(11, 3, 20, 15)).failed == 1
    assert run(db, s, at(11, 3, 20, 20)).sent == 0  # three tries, then it stops
    assert len(s.calls) == 3


def test_dry_run_writes_and_sends_nothing(db):
    mk(db)
    s = FakeSender()
    assert run(db, s, at(11, 3, 20, 5), dry_run=True).sent == 1
    assert s.calls == [] and db.scalar(select(NotificationLog)) is None


def test_week_preview_names_days_only_for_paying_users(db, monkeypatch):
    u = mk(db)
    u.notification_prefs.offers_enabled = False
    db.commit()
    s = FakeSender()
    run(db, s, at(11, 9, 18, 5))
    assert "Tap to see which days suit you" in s.calls[0][1].body
    assert s.calls[0][1].data["click_action"] == "week"
    u.notification_prefs.offers_enabled = True
    monkeypatch.setattr(extras, "is_premium", lambda user: True)
    db.query(NotificationLog).delete()
    db.commit()
    run(db, s, at(11, 9, 18, 5))
    body = s.calls[1][1].body
    assert "looks best for you this week" in body and "Tap to see all seven days" in body


def test_hindi_users_get_hindi(db):
    mk(db, language="hi")
    s = FakeSender()
    run(db, s, at(11, 5, 8, 35))
    assert "पूर्णिमा" in s.calls[0][1].title


def test_a_new_life_period_message_names_the_planet_not_the_birth_details(db, monkeypatch):
    mk(db)
    day = date(2025, 11, 3)
    starts = ((datetime(2025, 11, 3, 4, 0, tzinfo=IST), "main", "Jupiter"),)
    monkeypatch.setattr(extras, "_period_starts", lambda *a: starts)
    s = FakeSender()
    run(db, s, at(11, 3, 10, 5))
    push = s.calls[0][1]
    assert kinds(db) == ["x:period"] and "Jupiter" in push.body and push.data["click_action"] == "chart"
    assert "1990" not in push.body


def test_api_switch_and_export(client):
    h = login(client)
    r = client.get("/v1/me/notifications", headers=h)
    assert r.json()["extras_enabled"] is True
    r = client.put("/v1/me/notifications", json={"extras_enabled": False}, headers=h)
    assert r.json()["extras_enabled"] is False and r.json()["daily_enabled"] is True


# ---------------------------------------------------------------- the bell

def test_a_sent_message_lands_in_the_bell_once_and_a_failed_one_does_not(db):
    from astrodaily.models import InboxMessage
    mk(db)
    run(db, FakeSender("error"), at(11, 3, 20, 5))
    assert db.scalar(select(InboxMessage)) is None  # no phone took it
    run(db, FakeSender(), at(11, 3, 20, 10))
    rows = db.scalars(select(InboxMessage)).all()
    assert len(rows) == 1 and rows[0].title == "Tomorrow at a glance" and rows[0].click_action == "calendar"
    assert rows[0].read_at is None


def test_the_bell_keeps_only_the_latest_fifty(db):
    from astrodaily.models import InboxMessage
    from astrodaily.notify.inbox import KEEP, record
    from astrodaily.notify.sender import Push
    u = mk(db)
    for n in range(KEEP + 5):
        record(db, u, Push(f"t{n}", "b", {}))
    db.commit()
    titles = [r.title for r in db.scalars(select(InboxMessage).order_by(InboxMessage.id)).all()]
    assert len(titles) == KEEP and titles[0] == "t5" and titles[-1] == f"t{KEEP + 4}"


def test_api_inbox_lists_newest_first_and_marks_read(client, db):
    from astrodaily.models import InboxMessage, User
    from astrodaily.notify.inbox import record
    from astrodaily.notify.sender import Push
    h = login(client)
    assert client.get("/v1/me/inbox", headers=h).json() == {"unread": 0, "items": []}
    user = db.scalar(select(User))
    record(db, user, Push("First", "one", {"click_action": "sky"}))
    record(db, user, Push("Second", "two", {}))
    db.commit()
    j = client.get("/v1/me/inbox", headers=h).json()
    assert j["unread"] == 2 and [i["title"] for i in j["items"]] == ["Second", "First"]
    assert j["items"][1]["click_action"] == "sky" and j["items"][0]["read"] is False
    assert client.post("/v1/me/inbox/read", headers=h).status_code == 204
    j = client.get("/v1/me/inbox", headers=h).json()
    assert j["unread"] == 0 and all(i["read"] for i in j["items"])


def test_api_inbox_needs_login(client):
    assert client.get("/v1/me/inbox").status_code == 401
