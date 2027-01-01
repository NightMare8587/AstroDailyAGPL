from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import func, select

from astrodaily.chat import dhruv
from astrodaily.config import get_settings
from astrodaily.content import catalog
from astrodaily.models import ChatMessage, ChatUsage, DeviceToken, User
from astrodaily.notify import extras, transit, worship

from test_billing import buy, fake_store  # noqa: F401
from test_chat import FakeLlm, api, convo, login, profile, ready, say, sse, stream, use_llm  # noqa: F401
from test_notifications import FakeResp, FakeSender, TOKEN_A, TOKEN_B, at, db, fcm, mk, run  # noqa: F401
from test_quick_ask import ask, bearer, issue


def welcome(api, headers, lang="en"):
    return api.post("/v1/chat/welcome", headers=headers, json={"lang": lang})


@pytest.mark.parametrize("lang, name", [("en", "Dhruv"), ("hi", "ध्रुव")])
def test_welcome_checks_consent_and_birth_details_and_is_idempotent(api, lang, name):
    assert welcome(api, {}).status_code == 401
    assert welcome(api, login(api, consent=False)).status_code == 403
    headers = login(api)
    assert welcome(api, headers).status_code == 409
    profile(api, headers, "Me")
    assert welcome(api, headers, "fr").status_code == 422
    first = welcome(api, headers, lang)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["created"] is True and name in result["message"]
    assert len(set(result["chips"])) == 3 and all(result["chips"])
    assert welcome(api, headers, "hi" if lang == "en" else "en").json() == {**result, "created": False}
    cid = result["conversation_id"]
    assert [(item["id"], item["kind"]) for item in api.get("/v1/chat/conversations", headers=headers).json()] == [
        (cid, "dhruv")]
    detail = api.get(f"/v1/chat/conversations/{cid}", headers=headers).json()
    message, = detail["messages"]
    assert message["role"] == "assistant" and message["text"] == result["message"]
    with api.session_factory() as session:
        assert session.scalar(select(func.count(ChatUsage.id))) == 0


def test_dhruv_survives_the_conversation_cap_and_gets_quick_ask_with_the_current_free_limit(ready, monkeypatch):
    api, headers = ready
    monkeypatch.delenv("CHAT_FREE_DAILY_MESSAGE_LIMIT")
    monkeypatch.setenv("CHAT_MAX_CONVERSATIONS", "1")
    get_settings.cache_clear()
    old = convo(api, headers, topic="today")
    result = welcome(api, headers).json()
    cid = result["conversation_id"]
    topic = convo(api, headers, topic="planet")
    assert api.get(f"/v1/chat/conversations/{old}", headers=headers).status_code == 404
    llm = use_llm(FakeLlm())
    ask_headers = bearer(issue(api, headers)["token"])
    assert [ask(api, ask_headers).json()["remaining_today"] for _ in range(3)] == [2, 1, 0]
    assert ask(api, ask_headers).status_code == 429
    assert say(api, headers, topic, dhruv=True).status_code == 200
    assert all("AI astrologer" in system for system, _ in llm.calls)
    system, turns = llm.calls[0]
    assert result["message"] in system and [turn.role for turn in turns] == ["user"]
    detail = api.get(f"/v1/chat/conversations/{cid}", headers=headers).json()
    assert [m["role"] for m in detail["messages"]] == ["assistant"] + ["user", "assistant"] * 3


def test_dhruv_screen_turns_share_the_legacy_screen_allowance_and_keep_main_separate(ready, monkeypatch):
    api, headers = ready
    monkeypatch.setattr(get_settings(), "chat_free_daily_message_limit", 1)
    monkeypatch.setattr(get_settings(), "rate_limit_chat_per_minute", 30)
    llm = use_llm(FakeLlm())
    cid = welcome(api, headers).json()["conversation_id"]
    legacy = convo(api, headers, topic="today")
    assert say(api, headers, legacy).json()["remaining_today"] == 2
    assert say(api, headers, cid).json()["remaining_today"] == 0
    assert say(api, headers, cid).status_code == 429

    r = stream(api, headers, cid, topic="worship", topic_label="  Tuesday\n  worship ", topic_note="  A short  mantra ")
    assert r.status_code == 200 and sse(r)[-1][1]["remaining_today"] == 1
    assert "Tuesday worship - A short mantra" in llm.calls[-1][0]
    assert say(api, headers, cid, topic="datecheck").json()["remaining_today"] == 0
    assert "Tuesday worship - A short mantra" not in llm.calls[-1][0]
    assert say(api, headers, cid, topic="planet").status_code == 429
    assert stream(api, headers, cid, topic="planet").status_code == 429
    assert say(api, headers, legacy).status_code == 429

    detail = api.get(f"/v1/chat/conversations/{cid}", headers=headers).json()
    assert detail["topic"] is None and detail["topic_label"] is None
    assert [m["role"] for m in detail["messages"]] == ["assistant"] + ["user", "assistant"] * 3


def test_dhruv_screen_turn_leaves_premium_main_allowance_available(ready, fake_store):
    api, headers = ready
    assert buy(api, headers).status_code == 200
    use_llm(FakeLlm())
    cid = welcome(api, headers).json()["conversation_id"]
    assert say(api, headers, cid, topic="week", topic_note="Overview").json()["remaining_today"] == 999
    reply = say(api, headers, cid).json()
    assert reply["remaining_today"] == 999 and "retry_after_seconds" not in reply


@pytest.mark.parametrize("send", [say, stream])
@pytest.mark.parametrize("topic, expected_hours", [(None, 4), ("today", 18)])
def test_dhruv_reports_when_the_used_allowance_frees_up(ready, monkeypatch, send, topic, expected_hours):
    api, headers = ready
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_free_daily_message_limit", 2)
    monkeypatch.setattr(settings, "chat_free_topic_message_limit", 2)
    use_llm(FakeLlm())
    cid = welcome(api, headers).json()["conversation_id"]
    now = datetime.now(timezone.utc)
    with api.session_factory() as session:
        uid = session.scalar(select(User.id))
        session.add_all([
            ChatUsage(user_id=uid, topic=False, created_at=now - timedelta(hours=20)),
            ChatUsage(user_id=uid, topic=True, created_at=now - timedelta(hours=6)),
        ])
        session.commit()
    fields = {"topic": topic} if topic else {}
    result = send(api, headers, cid, **fields)
    assert result.status_code == 200
    reply = sse(result)[-1][1] if send is stream else result.json()
    assert reply["remaining_today"] == 0
    seconds = expected_hours * 3600
    assert seconds - 10 <= reply["retry_after_seconds"] <= seconds

    blocked = send(api, headers, cid, **fields)
    assert blocked.status_code == 429
    body = blocked.json()
    assert set(body) == {"detail", "reason", "premium", "retry_after_seconds"}
    assert body["reason"] == "daily_limit" and body["premium"] is False
    assert seconds - 10 <= body["retry_after_seconds"] <= seconds
    assert blocked.headers["Retry-After"] == str(body["retry_after_seconds"])


@pytest.mark.parametrize("send", [say, stream])
def test_dhruv_rate_limit_is_distinct_from_reply_limit(ready, monkeypatch, send):
    api, headers = ready
    monkeypatch.setattr(get_settings(), "rate_limit_chat_per_minute", 1)
    cid = welcome(api, headers).json()["conversation_id"]
    result = send(api, headers, cid, topic="today")
    assert result.status_code == 429
    assert result.json() == {"detail": "Too many requests. Please slow down."}


def test_topic_fields_are_validated_for_dhruv_and_ignored_in_legacy_chats(ready, monkeypatch):
    api, headers = ready
    monkeypatch.setattr(get_settings(), "rate_limit_chat_per_minute", 30)
    llm = use_llm(FakeLlm())
    cid = welcome(api, headers).json()["conversation_id"]
    bad_fields = [
        {"topic": "unknown"},
        {"topic_label": "x" * 81, "topic": "today"},
        {"topic_note": "x" * 601, "topic": "today"},
        {"topic_note": ["invalid"], "topic": "today"},
    ]
    for fields in bad_fields:
        assert say(api, headers, cid, **fields).status_code == 422
        assert stream(api, headers, cid, **fields).status_code == 422
    assert not llm.calls
    legacy = convo(api, headers, topic="today", topic_note="Original screen")
    invalid = {"topic": "unknown", "topic_label": "x" * 81, "topic_note": ["invalid"]}
    assert say(api, headers, legacy, **invalid).json()["remaining_today"] == 2
    assert sse(stream(api, headers, legacy, **invalid))[-1][1]["remaining_today"] == 1
    assert all("Original screen" in system for system, _ in llm.calls)


@pytest.mark.parametrize("send", [say, stream])
def test_match_topic_reaches_dhruv_and_only_a_send_uses_quota(ready, send):
    api, headers = ready
    llm = use_llm(FakeLlm())
    fields = {
        "topic": "match",
        "topic_label": "Compatibility",
        "topic_note": "Focus: yoni 1/4. Total: 33/36. Band: A very good match. Checks: yoni 1/4, nadi 8/8.",
    }
    legacy = convo(api, headers, **fields)
    cid = welcome(api, headers).json()["conversation_id"]
    def get_chat(chat_id):
        return api.get(f"/v1/chat/conversations/{chat_id}", headers=headers).json()

    assert get_chat(legacy)["topic"] == "match"
    assert get_chat(legacy)["messages"] == []
    assert [message["role"] for message in get_chat(cid)["messages"]] == ["assistant"]
    assert not llm.calls
    with api.session_factory() as session:
        assert session.scalar(select(func.count(ChatUsage.id))) == 0

    response = send(api, headers, cid, text="How can we talk about closeness?", **fields)
    assert response.status_code == 200
    system, _ = llm.calls[-1]
    assert f"Compatibility - {fields['topic_note']}" in system
    assert get_chat(cid)["topic"] is None
    with api.session_factory() as session:
        usage, = session.scalars(select(ChatUsage)).all()
        assert usage.topic is True


def test_device_capability_is_per_token_and_defaults_to_false(ready):
    api, headers = ready
    for body in ({"token": TOKEN_A, "dhruv": True}, {"token": TOKEN_B}):
        assert api.post("/v1/me/devices", headers=headers, json={**body, "platform": "android"}).status_code == 201
    with api.session_factory() as session:
        assert set(session.execute(select(DeviceToken.token, DeviceToken.dhruv))) == {(TOKEN_A, True), (TOKEN_B, False)}
    assert api.post("/v1/me/devices", headers=headers, json={"token": TOKEN_A, "platform": "android"}).status_code == 201
    with api.session_factory() as session:
        assert not session.scalar(select(DeviceToken.dhruv).where(DeviceToken.token == TOKEN_A))


def test_confirmed_push_payload_matches_one_persisted_message_across_devices_and_retries(db):
    user = mk(db, language="hi")
    user.devices[0].dhruv = True
    db.add(DeviceToken(user_id=user.id, token=TOKEN_B, platform="android", dhruv=True))
    db.commit()
    sender = FakeSender("retry")
    assert run(db, sender, at(7, 30)).failed == 1
    sender.outcome = "ok"
    assert run(db, sender, at(7, 40)).sent == 1
    assert len(sender.calls) == 4
    sent = sender.calls[0][1]
    assert all(push == sent for _, push in sender.calls)
    chat = dhruv.conversation(db, user.id)
    msg, = chat.messages
    assert sent.data_only and msg.text == sent.body == sent.data["body"]
    assert sent.data["click_action"] == "dhruv"
    assert sent.data["conversation_id"] == str(chat.id) and sent.data["type"] == "daily"
    assert sent.data["dhruv"] == "1" and sent.data["title"] == "Dhruv"
    assert msg.text.endswith("?") and msg.lang == "hi" and 2 <= len(msg.chips) <= 3
    assert db.scalar(select(func.count(ChatUsage.id))) == 0
    fcm_sender, transport = fcm(FakeResp(200))
    assert fcm_sender.send(TOKEN_A, sent) == "ok"
    assert transport.posts[0][2] == {
        "message": {"token": TOKEN_A, "data": sent.data, "android": {"priority": "high"}}}


def test_cap_is_shared_by_reminders_but_does_not_drop_legacy_or_worship(db, monkeypatch):
    user = mk(db)
    db.add(DeviceToken(user_id=user.id, token=TOKEN_B, platform="android", dhruv=True))
    user.notification_prefs.worship_enabled = True
    db.commit()
    sender = FakeSender()
    morning = at(9, 0, day=9)
    event = transit.Event("in", "Mars", morning + timedelta(hours=2), 7)
    monkeypatch.setattr(transit, "events_between", lambda *_: [event])
    assert run(db, sender, at(7, 30, day=9)).sent == 1
    assert transit.run_transit_once(db, sender, now=morning).sent == 1
    assert extras.run_extras_once(db, sender, catalog.EMPTY, now=at(18, 0, day=9)).sent == 1
    # This worship run is late but within its configured send window.
    assert worship.run_worship_once(db, sender, now=morning).sent == 1
    legacy = [push for token, push in sender.calls if token == TOKEN_A]
    current = [push for token, push in sender.calls if token == TOKEN_B]
    assert [p.data["type"] for p in legacy] == ["daily", "transit", "week", "worship"]
    assert all(not p.data_only and "dhruv" not in p.data for p in legacy)
    assert [p.data["type"] for p in current] == ["daily", "transit", "worship"]
    assert db.scalar(select(func.count(ChatMessage.id))) == 3
    assert run(db, sender, at(7, 30, day=10)).sent == 1
    assert db.scalar(select(func.count(ChatMessage.id))) == 4


def test_quiet_hours_only_change_opted_in_devices(db):
    user = mk(db, daily_time=time(6, 55))
    db.add(DeviceToken(user_id=user.id, token=TOKEN_B, platform="android", dhruv=True))
    db.commit()
    sender = FakeSender()
    assert run(db, sender, at(6, 59)).sent == 1
    assert [token for token, _ in sender.calls] == [TOKEN_A]
    assert run(db, sender, at(7, 0)).sent == 1
    assert [token for token, _ in sender.calls] == [TOKEN_A, TOKEN_B]
    user.notification_prefs.daily_time = time(21)
    db.commit()
    assert run(db, sender, at(21, 0, day=6)).sent == 1
    assert [token for token, _ in sender.calls] == [TOKEN_A, TOKEN_B, TOKEN_A]


def test_report_dhruv_reply_requires_auth_consent_and_validates_payload(ready, monkeypatch):
    import uuid
    from astrodaily.models import ChatReport

    api, headers = ready
    other = login(api, sub="other-user")
    profile(api, other, "Me")
    other_cid = convo(api, other)
    cid = welcome(api, headers).json()["conversation_id"]
    payload = {"reason": "inaccurate", "message_text": "Wrong prediction", "conversation_id": cid}

    assert api.post("/v1/chat/reports", json=payload).status_code == 401
    assert api.post("/v1/chat/reports", headers=login(api, sub="noconsent", consent=False), json=payload).status_code == 403
    assert api.post("/v1/chat/reports", headers=headers, json={**payload, "reason": "bad"}).status_code == 422
    assert api.post("/v1/chat/reports", headers=headers, json={**payload, "message_text": "   "}).status_code == 422
    assert api.post("/v1/chat/reports", headers=headers, json={**payload, "note": "x" * 501}).status_code == 422

    # Stale/deleted or someone else's conversation_id is dropped instead of failing 404
    stale = api.post("/v1/chat/reports", headers=headers, json={**payload, "conversation_id": other_cid})
    assert stale.status_code == 201
    missing = api.post("/v1/chat/reports", headers=headers, json={**payload, "conversation_id": str(uuid.uuid4())})
    assert missing.status_code == 201
    with api.session_factory() as session:
        rows = session.scalars(select(ChatReport).order_by(ChatReport.id)).all()
        assert [r.conversation_id for r in rows] == [None, None]

    r = api.post("/v1/chat/reports", headers=headers, json={**payload, "note": "  Missed the date  "})
    assert r.status_code == 201
    assert r.json()["status"] == "received"

    r2 = api.post("/v1/chat/reports", headers=headers, json={"reason": "other", "message_text": "Reply"})
    assert r2.status_code == 201

    exp = api.get("/v1/me/export", headers=headers).json()
    assert [(item["reason"], item["note"], item["message_text"]) for item in exp["chat_reports"][-2:]] == [
        ("inaccurate", "Missed the date", "Wrong prediction"),
        ("other", None, "Reply"),
    ]


def test_report_dhruv_reply_is_rate_limited_and_deleted_with_account(ready, monkeypatch):
    from astrodaily.models import ChatReport

    api, headers = ready
    other = login(api, sub="other-reporter")
    assert api.post("/v1/chat/reports", headers=other, json={"reason": "harmful", "message_text": "Other"}).status_code == 201

    from astrodaily import ratelimit
    ratelimit.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_chat_per_minute", 2)
    body = {"reason": "offensive", "message_text": "Bad reply"}
    assert api.post("/v1/chat/reports", headers=headers, json=body).status_code == 201
    assert api.post("/v1/chat/reports", headers=headers, json=body).status_code == 201
    limited = api.post("/v1/chat/reports", headers=headers, json=body)
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers

    with api.session_factory() as session:
        assert session.scalar(select(func.count(ChatReport.id))) == 3

    assert api.delete("/v1/me", headers=headers).status_code == 204
    with api.session_factory() as session:
        remaining = session.scalars(select(ChatReport)).all()
        assert [r.message_text for r in remaining] == ["Other"]

