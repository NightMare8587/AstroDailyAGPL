from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from astrodaily.auth.tokens import create_ask_token, decode_ask_token
from astrodaily.chat.llm import LlmError
from astrodaily.chat.safety import CRISIS_REPLY, FALLBACK_REPLY
from astrodaily.config import get_settings
from astrodaily.models import ChatConversation, ChatUsage, User
from test_billing import buy, fake_store  # noqa: F401
from test_chat import FakeLlm, api, convo, login, profile, ready, say, use_llm  # noqa: F401


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def issue(api, h):
    r = api.post("/v1/me/ask-token", headers=h)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"token", "expires_at"}
    return r.json()


def ask(api, h=None, text="What suits today?", lang="en"):
    return api.post("/v1/quick-ask", headers=h, json={"text": text, "lang": lang})


def test_tokens_are_scoped_and_issuance_requires_consent(api):
    assert api.post("/v1/me/ask-token").status_code == 401
    assert api.post("/v1/me/ask-token", headers=login(api, consent=False)).status_code == 403
    h = login(api)
    token = issue(api, h)
    expires = datetime.fromisoformat(token["expires_at"])
    assert timedelta(days=29) < expires - datetime.now(timezone.utc) <= timedelta(days=30)
    with api.session_factory() as db:
        assert decode_ask_token(token["token"])[0] == db.scalar(select(User.id))
    ask_h = bearer(token["token"])
    widget_h = bearer(api.post("/v1/me/widget-token", headers=h).json()["token"])
    for auth in (None, h, widget_h, bearer("invalid")):
        assert ask(api, auth).status_code == 401
    assert api.get("/v1/me", headers=ask_h).status_code == 401
    assert api.get("/v1/widget/card", headers=ask_h).status_code == 401
    assert api.post("/v1/me/ask-token", headers=ask_h).status_code == 401


def test_expired_ask_token_is_refused(ready, monkeypatch):
    api, h = ready
    monkeypatch.setenv("WIDGET_TOKEN_DAYS", "-1")
    get_settings.cache_clear()
    assert ask(api, bearer(issue(api, h)["token"])).status_code == 401


def test_ask_tokens_are_revoked_on_logout_and_account_deletion(ready):
    api, h = ready
    use_llm(FakeLlm())
    old = bearer(issue(api, h)["token"])
    assert ask(api, old).status_code == 200
    session = api.post("/v1/auth/google", json={"id_token": "good-alice"}).json()
    assert api.post("/v1/auth/logout", json={"refresh_token": session["refresh_token"]}).status_code == 204
    assert ask(api, old).status_code == 401
    fresh = bearer(issue(api, login(api))["token"])
    assert ask(api, fresh).status_code == 200
    assert api.delete("/v1/me", headers=h).status_code == 204
    assert ask(api, fresh).status_code == 401


def test_quick_ask_checks_consent_and_birth_profile(api):
    h = login(api, consent=False)
    with api.session_factory() as db:
        token, _ = create_ask_token(db.scalar(select(User.id)))
    assert ask(api, bearer(token)).status_code == 403
    assert ask(api, bearer(issue(api, login(api))["token"])).status_code == 409


def test_quick_ask_creates_the_ongoing_chat_and_validates_input(api):
    h = login(api)
    profile(api, h)
    mine = profile(api, h, label="Me")
    llm = use_llm(FakeLlm("आज धीरे-धीरे काम करें।"))
    ask_h = bearer(issue(api, h)["token"])
    for text, lang in (("   ", "en"), ("x" * 1001, "en"), ("hi", "fr")):
        assert ask(api, ask_h, text, lang).status_code == 422
    r = ask(api, ask_h, f" {'x' * 1000} ", "hi")
    assert r.status_code == 200, r.text
    assert r.json() == {"reply": "आज धीरे-धीरे काम करें।", "remaining_today": 29}
    ongoing, = api.get("/v1/chat/conversations", headers=h).json()
    assert ongoing["profile_id"] == mine["id"] and ongoing["topic"] is None
    assert "Hindi" in llm.calls[0][0] and llm.calls[0][1][-1].text == "x" * 1000


def test_quick_ask_continues_the_latest_ongoing_chat(ready):
    api, h = ready
    llm = use_llm(FakeLlm("Take one step today."))
    older = convo(api, h)
    latest = convo(api, h)
    assert say(api, h, latest, "What should I do?").status_code == 200
    topic = convo(api, h, topic="today")
    r = ask(api, bearer(issue(api, h)["token"]), "  And tomorrow?  ")
    assert r.status_code == 200 and r.json()["remaining_today"] == 28
    assert [t.text for t in llm.calls[-1][1]] == ["What should I do?", "Take one step today.", "And tomorrow?"]
    messages = api.get(f"/v1/chat/conversations/{latest}", headers=h).json()["messages"]
    assert [m["text"] for m in messages] == ["What should I do?", "Take one step today.",
                                            "And tomorrow?", "Take one step today."]
    for cid in (older, topic):
        assert api.get(f"/v1/chat/conversations/{cid}", headers=h).json()["messages"] == []


@pytest.mark.parametrize("premium, cap", [(False, 5)])  # Premium has no daily cap: test_premium_chat.py
def test_daily_cap_shares_usage_and_reports_rolling_retry(ready, fake_store, monkeypatch, premium, cap):
    api, h = ready
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "5")
    get_settings.cache_clear()
    if premium:
        assert buy(api, h).status_code == 200
    llm = use_llm(FakeLlm())
    cid = convo(api, h)
    now = datetime.now(timezone.utc)
    with api.session_factory() as db:
        uid = db.scalar(select(User.id))
        db.add_all([ChatUsage(user_id=uid, created_at=now - timedelta(hours=hours)) for hours in (25, 23)])
        db.add_all([ChatUsage(user_id=uid, created_at=now - timedelta(hours=2)) for _ in range(cap - 3)])
        db.add(ChatUsage(user_id=uid, created_at=now, topic=True))
        db.commit()
    assert say(api, h, cid).json()["remaining_today"] == 1
    ask_h = bearer(issue(api, h)["token"])
    assert ask(api, ask_h).json()["remaining_today"] == 0
    r = ask(api, ask_h)
    assert r.status_code == 429
    body = r.json()
    assert set(body) == {"detail", "reason", "premium", "retry_after_seconds"}
    assert body["reason"] == "daily_limit"
    assert body["premium"] is premium
    assert 3590 <= body["retry_after_seconds"] <= 3600
    assert r.headers["Retry-After"] == str(body["retry_after_seconds"])
    assert say(api, h, cid).status_code == 429
    assert ask(api, ask_h, "I want to die", "hi").json() == {"reply": CRISIS_REPLY["hi"], "remaining_today": 0}
    assert len(llm.calls) == 2
    r = ask(api, ask_h)
    assert r.status_code == 429 and 79190 <= r.json()["retry_after_seconds"] <= 79200


def test_quick_ask_shares_the_per_minute_rate_limit(ready, monkeypatch):
    api, h = ready
    cid = convo(api, h)
    ask_h = bearer(issue(api, h)["token"])
    monkeypatch.setenv("RATE_LIMIT_CHAT_PER_MINUTE", "2")
    get_settings.cache_clear()
    use_llm(FakeLlm())
    assert say(api, h, cid).status_code == 200
    r = ask(api, ask_h)
    assert r.status_code == 429
    assert r.json() == {"detail": "Too many requests. Please slow down."}
    assert int(r.headers["Retry-After"]) >= 1


def test_model_failure_does_not_spend_a_turn_and_tone_is_checked(ready):
    api, h = ready
    ask_h = bearer(issue(api, h)["token"])
    use_llm(FakeLlm(error=LlmError("down")))
    assert ask(api, ask_h).status_code == 503
    with api.session_factory() as db:
        assert db.scalar(select(func.count(ChatConversation.id))) == 0
        assert db.scalar(select(func.count(ChatUsage.id))) == 0
    llm = use_llm(FakeLlm("You will definitely get rich."))
    assert ask(api, ask_h).json() == {"reply": FALLBACK_REPLY["en"], "remaining_today": 29}
    assert len(llm.calls) == 2
