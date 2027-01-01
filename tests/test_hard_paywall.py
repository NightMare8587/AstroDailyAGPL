"""The hard paywall for new accounts: who it holds, the one free answer, and that no date leaks before paying."""
import json
import re
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

from astrodaily.auth.tokens import create_ask_token, create_widget_token
from astrodaily.billing import paywall as gatekeeper
from astrodaily.calc import muhurta
from astrodaily.config import get_settings
from astrodaily.horoscope import decision, prebuild
from astrodaily.models import BirthProfile, DecisionAnswer, Subscription, User, utcnow
from astrodaily.notify import dispatch, offers
from test_billing import api, buy, fake_store, today  # noqa: F401
from test_daily_text import login, profile
from test_notifications import FakeSender, db, mk  # noqa: F401

PATH = "/v1/me/decision"
# Open to every free account while the switch is off...
OPEN = ["/v1/me/horoscope", "/v1/me/horoscope/month", "/v1/me/datecheck?date=2027-01-10&task=job",
         "/v1/me/sky/events", "/v1/me/reading/love", "/v1/chat/conversations"]
# ...and all of it, with what was Premium anyway, closed to a locked one.
GATED = [*OPEN, "/v1/me/muhurta?task=job"]


def switch(monkeypatch, value):
    monkeypatch.setenv("HARD_PAYWALL_FROM", value)
    get_settings.cache_clear()


@pytest.fixture
def on(monkeypatch):
    switch(monkeypatch, (utcnow() - timedelta(hours=1)).isoformat())


@pytest.fixture
def h(api, on, fake_store):  # noqa: F811
    headers = login(api)
    profile(api, headers)
    return headers


def partner(api, h, **kw):
    r = api.post("/v1/profiles", headers=h, json={"label": "Asha", "birth_date": "1992-08-03", "birth_time": "04:20",
                                                  "place_id": 1273294, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def me(api, h):
    body = api.get("/v1/me", headers=h).json()
    return body["hard_paywall"], body["locked"]


def person_id(api, h):
    return api.get("/v1/profiles", headers=h).json()[0]["id"]


# ---------------------------------------------------------------- who it applies to

def test_off_by_default_nothing_changes(api):  # noqa: F811
    assert get_settings().hard_paywall_from is None
    h = login(api)
    profile(api, h)
    assert me(api, h) == (False, False)
    assert api.get(PATH, headers=h).status_code == 404
    assert api.post(PATH, headers=h, json={"choice": "job"}).status_code == 404
    assert all(api.get(p, headers=h).status_code != 402 for p in OPEN)
    with api.session_factory() as s:
        assert s.scalar(select(User)).paywall_gated_at is None and s.scalar(select(DecisionAnswer)) is None


def test_an_empty_setting_is_off(monkeypatch):
    switch(monkeypatch, "")
    assert get_settings().hard_paywall_from is None


def test_only_accounts_created_after_the_switch_on_time(api, monkeypatch):  # noqa: F811
    h = login(api)
    profile(api, h)
    switch(monkeypatch, (utcnow() + timedelta(seconds=30)).isoformat())  # set for later: not on yet
    assert me(api, h) == (False, False)
    with api.session_factory() as s:
        user = s.scalar(select(User))
        user.created_at = utcnow() - timedelta(days=2)
        s.commit()
        switch(monkeypatch, (utcnow() - timedelta(days=1)).isoformat())
        assert not gatekeeper.applies(user)
        user.created_at = utcnow()
        assert gatekeeper.is_locked(user) and not gatekeeper.enforced(user)


def test_an_older_app_keeps_working_until_the_new_one_opens(api, h):
    assert me(api, h) == (True, True)
    assert all(api.get(p, headers=h).status_code != 402 for p in OPEN)  # an old app never asks for the decision
    assert api.get(PATH, headers=h).json() == {"locked": True, "answer": None}
    for p in GATED:
        r = api.get(p, headers=h)
        assert (r.status_code, r.json()["detail"]) == (402, "premium_required"), p


def test_turning_the_switch_off_lets_everyone_in_again(api, h, monkeypatch):
    api.get(PATH, headers=h)
    switch(monkeypatch, "")
    assert me(api, h) == (False, False)
    assert all(api.get(p, headers=h).status_code != 402 for p in OPEN)


# ---------------------------------------------------------------- the gate

def test_chat_widget_and_quick_ask_are_closed_too(api, h):
    api.get(PATH, headers=h)
    with api.session_factory() as s:
        uid = s.scalar(select(User)).id
    widget = {"Authorization": f"Bearer {create_widget_token(uid)[0]}"}
    ask = {"Authorization": f"Bearer {create_ask_token(uid)[0]}"}
    pid = person_id(api, h)
    for method, path, headers in [
            ("GET", "/v1/widget/card", widget), ("GET", "/v1/widget/planets", widget), ("POST", "/v1/quick-ask", ask),
            ("POST", "/v1/me/widget-token", h), ("POST", "/v1/me/ask-token", h), ("POST", "/v1/chat/conversations", h),
            ("POST", "/v1/chat/welcome", h), ("GET", f"/v1/profiles/{pid}/kundli", h),
            ("GET", f"/v1/profiles/{pid}/horoscope", h), ("GET", "/v1/me/muhurta/preview?task=job", h)]:
        r = api.request(method, path, headers=headers, json={"message": "hi", "text": "hi"} if method == "POST" else None)
        assert (r.status_code, r.json()["detail"]) == (402, "premium_required"), path


def test_the_account_stays_open_while_locked(api, h):
    api.get(PATH, headers=h)
    for free in ("/v1/me", "/v1/me/export", "/v1/me/subscription", "/v1/plans", PATH, "/v1/profiles"):
        assert api.get(free, headers=h).status_code == 200, free
    assert api.delete("/v1/me", headers=h).status_code in (200, 204)


def test_no_token_or_a_bad_one_is_still_401(api, h):
    assert api.get(GATED[0]).status_code == 401
    assert api.get(GATED[0], headers={"Authorization": "Bearer nope"}).status_code == 401


# ---------------------------------------------------------------- the free answer

def test_the_answer_is_given_once_per_account(api, h):
    first = api.post(PATH, headers=h, json={"choice": "job"})
    assert first.status_code == 200, first.text
    answer = first.json()["answer"]
    assert first.json()["locked"] is True and answer["choice"] == "job"
    assert len(answer["messages"]) == 3
    assert all(m["en"] and m["hi"] for m in [answer["question"], *answer["messages"], answer["when_line"]])
    again = api.post(PATH, headers=h, json={"choice": "money"}).json()["answer"]
    assert again == answer
    fresh = login(api)  # reinstalled: signed in again
    assert api.get(PATH, headers=fresh).json()["answer"] == answer
    with api.session_factory() as s:
        assert len(s.scalars(select(DecisionAnswer)).all()) == 1


@pytest.mark.parametrize("body", [
    {"choice": "job"}, {"choice": "money"}, {"choice": "marriage"}, {"choice": "date", "task": "marriage"}])
def test_no_date_is_sent_while_locked_and_real_ones_after_buying(api, h, body):
    if body["choice"] == "marriage":
        body = {**body, "partner_profile_id": partner(api, h)}
    if body["choice"] == "date":
        body = {**body, "date": (today() + timedelta(days=20)).isoformat()}
    r = api.post(PATH, headers=h, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["answer"]["when"] is None and "window" not in r.text and "groups" not in r.text
    # Everything in the locked response, except the two dates that are not a result: when the person asked, and the
    # date they typed themselves. Today can be one of the good dates, so the timestamp would otherwise match it.
    locked = r.json()
    assert locked["answer"].pop("created_at")
    if "date" in body:
        assert locked["answer"].pop("date") == body["date"]
    locked_text = json.dumps(locked, ensure_ascii=False)

    assert buy(api, h, token="fake:monthly:trial:t1111111").status_code == 200
    assert me(api, h) == (True, False)
    out = api.get(PATH, headers=h).json()
    when = out["answer"]["when"]
    assert out["locked"] is False
    days = [d for g in when["groups"] for d in g["days"]]
    assert days and all(d["rating"] in ("good", "best") and d["windows"] for d in days)
    assert all(d["date"] >= today().isoformat() for d in days)
    assert not any(d["date"] in locked_text for d in days)
    # the words of the locked answer must not name an unlocked day either
    named = {decision.day_text(date.fromisoformat(d["date"]))[0] for d in days}
    assert not any(n in locked_text for n in named)
    # and they are what the ordinary date finder says
    for g in when["groups"]:
        for d in g["days"]:
            day = muhurta.evaluate_range(g["task"], date.fromisoformat(d["date"]), 1, 28.65195, 77.23149, "Asia/Kolkata")[0]
            assert day.rating == d["rating"]
    if body["choice"] == "date":
        assert when["day"]["date"] == body["date"]
    if body["choice"] == "money":
        assert [g["task"] for g in when["groups"]] == ["property", "vehicle", "business"]
    assert api.get(GATED[0], headers=h).status_code != 402


def test_it_locks_again_when_the_subscription_ends(api, h):
    api.post(PATH, headers=h, json={"choice": "job"})
    buy(api, h)
    assert api.get(PATH, headers=h).json()["answer"]["when"]
    with api.session_factory() as s:
        for sub in s.scalars(select(Subscription)):
            sub.expires_at = utcnow() - timedelta(minutes=1)
        s.commit()
    body = api.get(PATH, headers=h).json()
    assert body["locked"] is True and body["answer"]["when"] is None and len(body["answer"]["messages"]) == 3
    assert api.get(GATED[0], headers=h).status_code == 402


def test_what_the_question_needs(api, h):
    day = today().isoformat()
    for bad in ({"choice": "marriage"}, {"choice": "date"}, {"choice": "date", "date": day}, {"choice": "love"},
                {"choice": "date", "task": "job", "date": (today() - timedelta(days=1)).isoformat()},
                {"choice": "date", "task": "job", "date": (today() + timedelta(days=800)).isoformat()}):
        assert api.post(PATH, headers=h, json=bad).status_code == 422, bad
    mine = next(p["id"] for p in api.get("/v1/profiles", headers=h).json())
    assert api.post(PATH, headers=h, json={"choice": "marriage", "partner_profile_id": mine}).status_code == 422
    other = login(api, "bob")
    theirs = partner(api, other)
    assert api.post(PATH, headers=h, json={"choice": "marriage", "partner_profile_id": theirs}).status_code == 404
    assert api.get(PATH, headers=h).json()["answer"] is None  # none of these used up the free answer


def test_it_needs_sign_in_and_consent(api, on):
    assert api.get(PATH).status_code == 401
    assert api.get(PATH, headers=login(api, consent=False)).status_code == 403


def test_it_is_exported_and_deleted_with_the_account(api, h):
    assert api.get("/v1/me/export", headers=h).json()["decision_answer"] is None
    api.post(PATH, headers=h, json={"choice": "job"})
    assert api.get("/v1/me/export", headers=h).json()["decision_answer"]["choice"] == "job"
    api.delete("/v1/me", headers=h)
    with api.session_factory() as s:
        assert s.scalar(select(DecisionAnswer)) is None


# ---------------------------------------------------------------- the words

def person(t=time(10), sign=None, label="Me"):
    return BirthProfile(label=label, birth_date=date(1990, 5, 15), birth_time=t, moon_sign=sign, latitude=28.65,
                        longitude=77.23, timezone="Asia/Kolkata")


NOW = datetime(2026, 12, 29, 6, tzinfo=timezone.utc)


def texts(choice, p, lang="en", **kw):
    return [m[lang] for m in decision.compose(choice, "Asha", p, NOW, **kw)["messages"]]


def test_the_answer_uses_the_real_chart():
    from astrodaily.horoscope import love_reading
    chart = love_reading.chart_for(person())
    first, second, third = texts("job", person())
    lord = chart["houses"][9]["lord"]
    assert f"Your career planet is {lord}" in first
    run = next((m["lord"], a) for m in chart["dasha"]["mahadashas"] for a in m["antardashas"] if a["start"] <= NOW < a["end"])
    assert run[0] in second and run[1]["lord"] in second and decision.day_text(run[1]["end"].date())[0] in second


def test_without_a_birth_time_only_the_moon_sign_is_used():
    for choice in ("job", "money", "marriage"):
        kw = {"partner": person(None, 6, "Asha")} if choice == "marriage" else {}
        whole = " ".join(texts(choice, person(None, 10), **kw))
        assert "Capricorn" in whole
        assert not re.search(r"You are in|planet is|out of 36|until", whole)
    with pytest.raises(decision.MoonUnknown):
        texts("job", person(None, None))


def test_every_text_is_short_filled_in_and_has_hindi():
    for hour in range(0, 24, 3):
        for choice in ("job", "money", "marriage", "date"):
            kw = {}
            if choice == "marriage":
                kw["partner"] = person(time(4), label="Asha")
            if choice == "date":
                day = muhurta.evaluate_range("job", date(2027, 1, 1) + timedelta(days=hour), 1, 28.65, 77.23, "Asia/Kolkata")[0]
                kw["event"] = decision.Event("job", day, True)
            out = decision.compose(choice, "Asha", person(time(hour)), NOW, **kw)
            for m in [out["question"], *out["messages"], out["when_line"]]:
                assert "{" not in m["en"] + m["hi"] and len(m["en"]) < 260
                assert re.search("[ऀ-ॿ]", m["hi"]) and not re.search("[ऀ-ॿ]", m["en"])


# ---------------------------------------------------------------- notifications

def locked_user(db, choice="job"):  # noqa: F811
    u = mk(db)
    u.created_at = utcnow()
    u.paywall_gated_at = utcnow()
    if choice:
        u.decision_answer = DecisionAnswer(choice=choice, texts={})
    db.commit()
    return u


@pytest.mark.parametrize("lang,words", [("en", "Your dates for the job are waiting."), ("hi", "नौकरी के लिए आपकी तारीखें तैयार हैं।")])
def test_the_saw_premium_message_speaks_of_the_waiting_dates(db, on, monkeypatch, lang, words):  # noqa: F811
    monkeypatch.setenv("OFFER_TRIAL_LIVE", "true")
    get_settings.cache_clear()
    u = locked_user(db)
    u.language = lang
    push = offers._push(offers.ABANDON, u, True)
    assert push.body == words and push.data["click_action"] == "premium"
    monkeypatch.setenv("HARD_PAYWALL_FROM", "")
    get_settings.cache_clear()
    assert offers._push(offers.ABANDON, u, False).body == offers.BODIES[offers.ABANDON][lang == "hi"]


def test_daily_messages_and_prepared_days_stop_while_locked(db, on, monkeypatch):  # noqa: F811
    u = locked_user(db)
    out, sender = dispatch.RunResult(), FakeSender()
    dispatch.deliver_reminder(db, sender, out, u, None, date(2027, 1, 1), "daily", utcnow(), lambda: 1 / 0)
    assert out.skipped == 1 and not sender.calls
    monkeypatch.setattr(prebuild, "active_user_ids", lambda *a: [u.id])
    assert prebuild._work(db, utcnow(), 3) == []
    switch(monkeypatch, "")
    assert len(prebuild._work(db, utcnow(), 3)) == 1
