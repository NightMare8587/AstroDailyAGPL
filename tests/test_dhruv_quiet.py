"""Quiet when ignored, the frequency setting, the free reply, and the totals."""
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from astrodaily.chat import dhruv
from astrodaily.chat.llm import LlmError
from astrodaily.config import get_settings
from astrodaily.models import ChatMessage, ChatUsage, DeviceToken, NotificationLog, User, utcnow
from astrodaily.notify import dispatch, fasts, transit, worship
from astrodaily.notify.dispatch import RunResult, deliver_reminder
from astrodaily.notify.dhruv_texts import Line
from astrodaily.notify.sender import Push
from astrodaily.tools import dhruv_stats

from test_chat import FakeLlm, api, convo, login, profile, ready, say, sse, stream, use_llm  # noqa: F401
from test_notifications import TOKEN_A, TOKEN_B, FakeSender, at, db, mk, run  # noqa: F401
from test_quick_ask import ask, bearer, issue


def person(db, *, seen=True, frequency="daily"):  # noqa: F811
    u = mk(db)
    u.devices[0].dhruv = True
    u.dhruv_seen_at = utcnow() if seen else None
    u.notification_prefs.dhruv_frequency = frequency
    db.commit()
    return u


def send(db, u, kind, day, hour=9, month=11):  # noqa: F811
    out = RunResult()
    local = datetime(2025, month, day, hour, 0, tzinfo=dispatch.ZoneInfo("Asia/Kolkata"))
    deliver_reminder(db, FakeSender(), out, u, u.profiles[0], list(u.devices), kind, local,
                     lambda: Push("t", "b", {"type": "x"}, dhruv=Line("birthday")), legacy_due=False)
    return out.sent == 1


# ---------------------------------------------------------------- quiet

def test_three_ignored_then_weekly_then_silent_until_the_person_comes_back(db):  # noqa: F811
    u = person(db)
    assert [d for d in range(1, 31) if send(db, u, "daily", d)] == [1, 2, 3, 10, 17, 24]
    assert not any(send(db, u, "daily", d, month=12) for d in (1, 8, 20, 31))
    dhruv.mark_seen(db, u.id, utcnow())
    db.commit()
    assert [d for d in range(1, 15) if send(db, u, "daily", d, month=10)] == [1, 2, 3, 10]


def test_an_older_app_that_never_reports_seen_keeps_getting_everything(db):  # noqa: F811
    u = person(db, seen=False)
    assert all(send(db, u, "daily", d) for d in range(1, 15))


def test_reminders_the_person_switched_on_are_not_reduced_and_do_not_count(db):  # noqa: F811
    u = person(db)
    for d in range(1, 7):
        assert send(db, u, "worship", d) and send(db, u, "f:ekadashi", d) and send(db, u, "fl:aaaaaaaa", d)
    assert [d for d in range(7, 11) if send(db, u, "daily", d)] == [7, 8, 9]  # none of those counted as ignored
    assert send(db, u, "worship", 11) and send(db, u, "f:pradosh", 11) and send(db, u, "fa:aaaaaaaa", 11)


def test_a_push_that_never_arrived_is_not_an_ignored_one(db):  # noqa: F811
    u = person(db)
    for d in (1, 2, 3):
        db.add(NotificationLog(user_id=u.id, kind="d:daily", local_date=date(2025, 11, d), status="failed", attempts=3))
    db.commit()
    assert send(db, u, "daily", 4)


def test_quiet_does_not_touch_older_phones_of_the_same_person(db):  # noqa: F811
    u = person(db)
    db.add(DeviceToken(user_id=u.id, token=TOKEN_B, platform="android"))
    db.commit()
    s = FakeSender()
    for d in range(1, 7):
        run(db, s, at(7, 35, day=d))
    assert [sum(t == token for t, _ in s.calls) for token in (TOKEN_A, TOKEN_B)] == [3, 6]


# ---------------------------------------------------------------- frequency

def test_off_starts_nothing(db):  # noqa: F811
    u = person(db, frequency="off")
    assert not any(send(db, u, k, 1) for k in ("daily", "x:birthday", "x:period", "th:Sat:in", "fl:aaaaaaaa", "fa:aaaaaaaa"))
    assert db.scalar(select(func.count(NotificationLog.id))) == 0 and db.scalar(select(func.count(ChatMessage.id))) == 0


@pytest.mark.parametrize("kind, passes", [
    ("daily", False), ("x:moonday", False), ("x:week", False), ("x:askguide", False), ("tr:Mer:in", False), ("tr:Sat:dr", False),
    ("x:birthday", True), ("x:period", True), ("th:Mer:rx", True), ("tr:Mer:rx", True), ("tr:Sat:in", True), ("fl:aaaaaaaa", True)])
def test_important_lets_only_the_big_things_through(db, kind, passes):  # noqa: F811
    assert send(db, person(db, frequency="important"), kind, 1) is passes


def test_the_big_planet_changes_are_the_ones_with_a_heads_up():
    for planet in transit.INGRESS_PLANETS:
        for change in ("in", "rx", "dr"):
            e = transit.Event(change, planet, datetime(2026, 1, 1, tzinfo=timezone.utc), 1)
            assert dispatch._is_important("d:" + e.log_kind) is e.has_heads_up


def test_important_is_at_most_one_a_day(db):  # noqa: F811
    u = person(db, frequency="important")
    assert send(db, u, "x:birthday", 1) and not send(db, u, "x:period", 1, hour=10) and send(db, u, "x:period", 2)


def turn_on(u, worship_on, kept):
    u.notification_prefs.worship_enabled, u.notification_prefs.fasts = worship_on, kept
    u.notification_prefs.daily_enabled = u.notification_prefs.transit_enabled = False


@pytest.mark.parametrize("frequency", ["important", "off"])
@pytest.mark.parametrize("worship_on, kept", [(True, ""), (False, "ekadashi"), (True, "ekadashi"), (False, "")])
def test_worship_and_fasts_follow_only_their_own_switches(db, frequency, worship_on, kept):  # noqa: F811
    u = person(db, frequency=frequency)
    turn_on(u, worship_on, kept)
    db.commit()
    s = FakeSender()
    day = datetime(2026, 1, 13, tzinfo=dispatch.ZoneInfo("Asia/Kolkata"))  # Ekadashi is on the 14th
    for hour, minute in ((6, 50), (7, 5), (19, 5), (21, 5)):  # quiet hours stay: nothing before 07:00 or from 21:00
        now = day.replace(hour=hour, minute=minute).astimezone(timezone.utc)
        worship.run_worship_once(db, s, now=now)
        fasts.run_fasts_once(db, s, now=now)
    assert [p.data["type"] for _, p in s.calls] == ["worship"] * worship_on + ["fast"] * bool(kept)


def test_a_fast_reminder_does_not_use_the_one_important_message(db):  # noqa: F811
    u = person(db, frequency="important")
    assert send(db, u, "f:ekadashi", 1) and send(db, u, "x:birthday", 1) and not send(db, u, "x:period", 1)
    assert send(db, u, "x:birthday", 2) and send(db, u, "f:ekadashi", 2) and send(db, u, "worship", 2)


@pytest.mark.parametrize("frequency", ["daily", "important", "off"])
def test_two_a_day_still_holds_for_fasts(db, frequency):  # noqa: F811
    u = person(db, frequency=frequency)
    assert [send(db, u, f"f:{k}", 1) for k in ("ekadashi", "pradosh", "purnima")] == [True, True, False]


def test_off_also_stops_a_retry(db):  # noqa: F811
    u = person(db)
    assert run(db, FakeSender("retry"), at(7, 35)).failed == 1
    u.notification_prefs.dhruv_frequency = "off"
    db.commit()
    s = FakeSender()
    assert run(db, s, at(7, 45)).sent == 0 and not s.calls


def test_the_setting_in_the_api_is_additive(ready):  # noqa: F811
    api, h = ready
    url = "/v1/me/notifications"
    assert api.get(url, headers=h).json()["dhruv_frequency"] == "daily"
    assert api.put(url, headers=h, json={"daily_enabled": True}).json()["dhruv_frequency"] == "daily"
    assert api.put(url, headers=h, json={"dhruv_frequency": "important"}).json()["dhruv_frequency"] == "important"
    assert api.put(url, headers=h, json={"daily_time": "08:00"}).json()["dhruv_frequency"] == "important"
    assert api.put(url, headers=h, json={"dhruv_frequency": "weekly"}).status_code == 422
    assert api.get("/v1/me/export", headers=h).json()["notifications"]["dhruv_frequency"] == "important"


# ---------------------------------------------------------------- the free reply, seen

def started(api, ago=timedelta(minutes=5), chips=("Money", "Family"), text="Jupiter moves into Taurus today. Which is on your mind?",  # noqa: F811
            day=date(2026, 12, 1)):
    """A message Dhruv started, already in the chat."""
    with api.session_factory() as s:
        u = s.scalar(select(User).order_by(User.created_at))
        dhruv.lock_account(s, u.id)
        conv = dhruv.ensure_conversation(s, u.id, u.profiles[0])
        row = NotificationLog(user_id=u.id, kind="d:tr:Jup:in", local_date=day, status="sent", template="transit_in:0",
                              created_at=utcnow() - ago)
        s.add(row)
        s.flush()
        dhruv.append_message(s, conv, text, "en", "reminder", utcnow() - ago, row.id, list(chips))
        s.commit()
        return str(conv.id), row.id


def used(api):  # noqa: F811
    with api.session_factory() as s:
        return s.scalar(select(func.count(ChatUsage.id)))


def entry(api, log_id):  # noqa: F811
    with api.session_factory() as s:
        return s.get(NotificationLog, log_id)


@pytest.mark.parametrize("post", [say, stream])
def test_the_first_reply_is_free_even_with_nothing_left_and_the_second_is_not(ready, monkeypatch, post):  # noqa: F811
    api, h = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 0)
    llm = use_llm(FakeLlm())
    cid, log_id = started(api)
    assert post(api, h, cid, text="money").status_code == 200
    row = entry(api, log_id)
    assert row.replied_at and row.seen_at and row.chip_reply is True and used(api) == 0
    system, turns = llm.calls[0]
    assert "YOUR LAST MESSAGE" in system and "Jupiter moves into Taurus" in system and "Money | Family" in system
    assert turns[-1].text == "money"
    assert post(api, h, cid, text="more").status_code == 429
    started(api, day=date(2026, 12, 2))  # the next one has its own
    assert post(api, h, cid, text="something else").status_code == 200 and used(api) == 0


def test_after_48_hours_or_from_a_screen_a_reply_counts_as_usual(ready):  # noqa: F811
    api, h = ready
    llm = use_llm(FakeLlm())
    cid, log_id = started(api, ago=timedelta(hours=49))
    assert say(api, h, cid).json()["remaining_today"] == 29 and used(api) == 1
    cid, log_id = started(api, day=date(2026, 12, 2))
    say(api, h, cid, topic="today", topic_note="Today")
    assert used(api) == 2 and entry(api, log_id).replied_at is None and entry(api, log_id).seen_at
    assert "YOUR LAST MESSAGE" not in llm.calls[-1][0]
    assert say(api, h, cid).json()["remaining_today"] == 29 and entry(api, log_id).chip_reply is False


def test_the_quick_reply_from_the_notification_is_free_too(ready, monkeypatch):  # noqa: F811
    api, h = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 0)
    use_llm(FakeLlm())
    started(api)
    auth = bearer(issue(api, h)["token"])
    assert ask(api, auth).status_code == 200 and ask(api, auth).status_code == 429


@pytest.mark.parametrize("post", [say, stream])
def test_a_failed_turn_gives_the_free_reply_back(ready, monkeypatch, post):  # noqa: F811
    api, h = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 0)
    cid, log_id = started(api)
    use_llm(FakeLlm(error=LlmError("down")))
    assert post(api, h, cid).status_code == 503
    assert entry(api, log_id).free_reply_at is None
    use_llm(FakeLlm())
    assert post(api, h, cid).status_code == 200 and used(api) == 0


def test_closing_the_stream_half_way_gives_the_free_reply_back(ready):  # noqa: F811
    from astrodaily.chat import service
    api, _ = ready
    _, log_id = started(api)
    with api.session_factory() as s:
        conv = s.scalar(select(ChatMessage)).conversation
        turn = service.respond_stream(s, conv.user, conv, "Money", "en", FakeLlm())
        assert next(turn)[0] == "delta" and entry(api, log_id).free_reply_at
        turn.close()
    row = entry(api, log_id)
    assert row.free_reply_at is None and row.replied_at is None and used(api) == 0


@pytest.mark.parametrize("asgi", ["2.3", "2.4"])  # hanging up arrives as a message, or as an error while sending
def test_an_app_that_hangs_up_half_way_keeps_its_free_reply(ready, monkeypatch, asgi):  # noqa: F811
    import gc
    import json
    import anyio
    api, h = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 0)
    use_llm(FakeLlm())
    cid, log_id = started(api)
    body = json.dumps({"text": "Money"}).encode()
    path = f"/v1/chat/conversations/{cid}/messages/stream"
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": asgi}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"", "client": ("test", 1), "server": ("test", 80),
             "headers": [(b"content-type", b"application/json"), (b"authorization", h["Authorization"].encode())]}
    chunks = []

    async def hang_up():
        inbox = [{"type": "http.request", "body": body, "more_body": False}]
        gone = anyio.Event()

        async def receive():
            if inbox:
                return inbox.pop()
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send_(message):
            if message.get("body"):
                chunks.append(message["body"])
                gone.set()
                if asgi == "2.4":
                    raise OSError("gone")
                await anyio.sleep_forever()
        with anyio.fail_after(10):
            await api.app(scope, receive, send_)
    gc.disable()
    try:
        try:
            anyio.run(hang_up)
        except Exception as exc:
            assert type(exc).__name__ == "ClientDisconnect", exc
            hung_up = exc  # keeps the traceback, as a server that logs it would  # noqa: F841
        assert len(chunks) == 1 and b"delta" in chunks[0]
        row = entry(api, log_id)
        assert row.free_reply_at is None and row.replied_at is None
    finally:
        gc.enable()
    assert stream(api, h, cid).status_code == 200 and used(api) == 0


@pytest.mark.parametrize("loser_ends_first", [True, False])
def test_the_send_that_lost_the_race_does_not_use_up_the_free_reply(ready, loser_ends_first):  # noqa: F811
    api, h = ready
    cid, log_id = started(api)
    s = api.session_factory()
    first = dhruv.unanswered(s, s.scalar(select(ChatMessage)).conversation)
    claim = dhruv.claim_free_reply(s, first)  # the winner, still waiting for the model
    assert claim

    class WhileWaiting(FakeLlm):
        def generate(self, system, turns):
            if not loser_ends_first:
                dhruv.release_free_reply(s, first, claim)
            return super().generate(system, turns)
    use_llm(WhileWaiting())
    assert say(api, h, cid).status_code == 200 and used(api) == 1
    if loser_ends_first:
        dhruv.release_free_reply(s, first, claim)
    s.close()
    assert entry(api, log_id).replied_at is None
    assert say(api, h, cid).status_code == 200 and used(api) == 1


def test_a_claim_that_was_never_finished_runs_out(ready):  # noqa: F811
    api, _ = ready
    _, log_id = started(api)
    with api.session_factory() as s:
        conv = s.scalar(select(ChatMessage)).conversation
        first = dhruv.unanswered(s, conv)
        assert dhruv.claim_free_reply(s, first) and dhruv.claim_free_reply(s, first) is None
        s.get(NotificationLog, log_id).free_reply_at = utcnow() - timedelta(minutes=6)
        s.commit()
        assert dhruv.claim_free_reply(s, first)


def test_two_replies_at_once_share_one_free_reply(ready, monkeypatch, engine):  # noqa: F811
    if engine.dialect.name != "postgresql":
        pytest.skip("needs real connections")
    api, h = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 0)
    both = threading.Barrier(4)
    use_llm(FakeLlm())
    cid, _ = started(api)
    codes = []

    def one():
        both.wait()
        codes.append(say(api, h, cid).status_code)
    threads = [threading.Thread(target=one) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 429, 429, 429] and used(api) == 0


def test_seen_marks_the_messages_and_needs_a_login(ready):  # noqa: F811
    api, h = ready
    assert api.post("/v1/me/dhruv/seen").status_code == 401
    _, log_id = started(api)
    other = login(api, "bob")
    assert api.post("/v1/me/dhruv/seen", headers=other).status_code == 204 and entry(api, log_id).seen_at is None
    assert api.post("/v1/me/dhruv/seen", headers=h).status_code == 204
    row = entry(api, log_id)
    assert row.seen_at and row.replied_at is None
    assert api.get("/v1/me/export", headers=h).json()["dhruv_seen_at"]


def test_writing_does_not_turn_quiet_on_for_an_older_app(ready):  # noqa: F811
    api, h = ready
    use_llm(FakeLlm())
    cid, _ = started(api)
    say(api, h, cid)
    with api.session_factory() as s:
        assert s.scalar(select(User.dhruv_seen_at)) is None


def test_chips_come_with_the_conversation_and_are_null_elsewhere(ready):  # noqa: F811
    api, h = ready
    use_llm(FakeLlm())
    cid, _ = started(api)
    reply = say(api, h, cid).json()
    assert "chips" not in reply["reply"] and "followup" not in reply
    messages = api.get(f"/v1/chat/conversations/{cid}", headers=h).json()["messages"]
    assert [m["chips"] for m in messages] == [["Money", "Family"], None, None]


# ---------------------------------------------------------------- the totals

def test_stats_are_totals_without_personal_data(db):  # noqa: F811
    u = person(db)
    now = utcnow()
    for n, (template, seen, replied, chip, age) in enumerate([
            ("planet:0", True, 2, True, 1), ("planet:1", True, 30, False, 2), ("planet:2", False, None, False, 3),
            (None, False, None, False, 4), ("evening:0", False, None, False, 40)]):
        sent = now - timedelta(days=age)
        db.add(NotificationLog(user_id=u.id, kind="d:daily", local_date=date(2026, 1, n + 1), status="sent", template=template,
                               seen_at=now if seen else None, chip_reply=chip, created_at=sent,
                               replied_at=sent + timedelta(hours=replied) if replied else None))
    older = mk(db, sub="u2", device=TOKEN_B)
    older.devices[0].dhruv = True
    older.notification_prefs.dhruv_frequency = "off"
    mk(db, sub="u3", device=None)
    db.commit()
    s = dhruv_stats.collect(db, 14)
    assert s.types == {"planet": dhruv_stats.Row(3, 2, 1, 1), "daily": dhruv_stats.Row(1, 0, 0, 0)}
    assert s.frequency == {"daily": 1, "off": 1} and s.quiet == {"weekly": 1, "not reported": 1}
    text = dhruv_stats.render(s, 14)
    assert "example.com" not in text and str(u.id) not in text and "planet" in text
    assert not db.new and not db.dirty
