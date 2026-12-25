from datetime import time, timedelta

import pytest
from sqlalchemy import func, select

from astrodaily.chat import dhruv
from astrodaily.config import get_settings
from astrodaily.content import catalog
from astrodaily.models import ChatMessage, ChatUsage, DeviceToken
from astrodaily.notify import extras, transit, worship

from test_chat import FakeLlm, api, convo, login, profile, ready, say, use_llm  # noqa: F401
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
    assert "मेरा ध्यान" in msg.text and msg.lang == "hi"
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
