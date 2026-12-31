"""The six onboarding choices: every new one is answered in both languages, "Something else" never leaves a person stuck
or keeps their words, and released apps keep working."""
import json
import logging
import re
import time as time_module
from datetime import time

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from astrodaily import ratelimit
from astrodaily.api.decision_routes import get_topic_client
from astrodaily.chat.llm import LlmError, LlmResult
from astrodaily.config import get_settings
from astrodaily.horoscope import decision, decision_understand
from astrodaily.horoscope.decision_topics import Topic
from astrodaily.main import app
from astrodaily.models import DecisionAnswer
from astrodaily.notify import offers
from test_billing import api, fake_store  # noqa: F401
from test_hard_paywall import NOW, PATH, h, on, person  # noqa: F401

NEW = ("single", "trouble", "family", "studies")
TOPICS = Topic.__args__
UNDERSTAND = f"{PATH}/understand"


class Model:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def generate(self, system, turns):
        self.calls.append((system, turns))
        if isinstance(self.reply, Exception):
            raise self.reply
        return LlmResult(text=self.reply if isinstance(self.reply, str) else json.dumps(self.reply))


@pytest.fixture
def model():
    def use(reply):
        fake = Model(reply)
        app.dependency_overrides[get_topic_client] = lambda: fake
        return fake
    yield use
    app.dependency_overrides.pop(get_topic_client, None)


@pytest.mark.parametrize("who", [person(time(10)), person(None, 10)], ids=["birth time", "no birth time"])
@pytest.mark.parametrize("choice,topic", [(c, None) for c in NEW] + [("other", t) for t in TOPICS])
def test_every_new_choice_gets_an_answer_about_it(choice, topic, who):
    out = decision.compose(choice, "Asha", who, NOW, topic=topic)
    assert len(out["messages"]) == 3
    for t in [out["question"], *out["messages"], out["when_line"]]:
        assert "{" not in t["en"] + t["hi"] and len(t["en"]) < 260
        assert re.search("[ऀ-ॿ]", t["hi"]) and not re.search("[ऀ-ॿ]", t["en"])
    assert out.get("topic") == topic
    if (topic or choice) not in ("job", "money"):  # these keep the wording they always had
        from astrodaily.horoscope.decision_topics import TIP
        assert TIP[topic or choice][0] in out["messages"][2]["en"]
    assert set(decision.DATE_TASKS[topic or choice])


@pytest.mark.parametrize("choice", NEW)
def test_new_choices_need_nobody_else_and_show_dates_once_paid(api, h, choice):  # noqa: F811
    r = api.post(PATH, headers=h, json={"choice": choice})
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    assert answer["choice"] == choice and answer["when"] is None
    from test_billing import buy
    buy(api, h)
    groups = api.get(PATH, headers=h).json()["answer"]["when"]["groups"]
    assert [g["task"] for g in groups] == list(decision.DATE_TASKS[choice]) and all(g["days"] for g in groups)


def test_something_else_is_confirmed_then_answered_without_keeping_the_words(api, h, model, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    typed = "Will I get to go abroad for work? zebra-marker"
    fake = model({"topic": "travel", "about": "working abroad"})
    r = api.post(UNDERSTAND, headers=h, json={"text": typed, "lang": "en"})
    assert r.json() == {"kind": "topic", "topic": "travel",
                        "line": "You’re asking about working abroad. Did I get that right?"}
    system, turns = fake.calls[0]
    assert "zebra-marker" not in system and json.loads(turns[0].text) == {"question": typed}
    answer = api.post(PATH, headers=h, json={"choice": "other", "topic": "travel"}).json()["answer"]
    assert answer["choice"] == "other" and "journey" in answer["question"]["en"]
    from test_billing import buy
    buy(api, h)
    assert [g["task"] for g in api.get(PATH, headers=h).json()["answer"]["when"]["groups"]] == ["travel"]
    assert "zebra-marker" not in api.get("/v1/me/export", headers=h).text
    assert "zebra-marker" not in caplog.text
    assert api.post(UNDERSTAND, headers=h, json={"text": "again"}).status_code == 409


def test_hindi_line(api, h, model):  # noqa: F811
    model('```json\n{"topic": "studies", "about": "अपनी परीक्षा"}\n```')
    r = api.post(UNDERSTAND, headers=h, json={"text": "परीक्षा कैसी होगी?", "lang": "hi"}).json()
    assert r["line"] == "आप अपनी परीक्षा के बारे में पूछ रहे हैं। क्या मैंने सही समझा?" and r["topic"] == "studies"


@pytest.mark.parametrize("reply", [
    LlmError("network"), "I cannot help", "{broken", "[1]", {"topic": "unclear"}, {"topic": "nonsense"},
    {"topic": ["job"]}, {"about": "x"}])
def test_when_the_model_fails_or_is_unsure_the_person_can_go_on(api, h, model, reply):  # noqa: F811
    model(reply)
    r = api.post(UNDERSTAND, headers=h, json={"text": "hmm"})
    assert r.json() == {"kind": "general", "topic": "general",
                        "line": "I can read your chart as a whole. Shall I go ahead?"}
    assert api.post(PATH, headers=h, json={"choice": "other", "topic": "general"}).status_code == 200


def test_without_a_model_key_it_still_goes_on(api, h):  # noqa: F811
    app.dependency_overrides[get_topic_client] = lambda: None
    try:
        assert api.post(UNDERSTAND, headers=h, json={"text": "my job"}).json()["topic"] == "general"
    finally:
        app.dependency_overrides.pop(get_topic_client, None)


@pytest.mark.parametrize("about", [
    "http://example.com", "call 9999999999", "x" * 80, "आपका काम", "a guaranteed win", "", 7])
def test_unusable_words_from_the_model_are_replaced(about):
    out = decision_understand.understand("job?", "en", Model({"topic": "job", "about": about}))
    assert out.line == "You’re asking about your work. Did I get that right?"


@pytest.mark.parametrize("typed", ["I want to die", "मैं आत्महत्या करना चाहता हूँ"])
def test_a_crisis_message_never_reaches_the_model(api, h, model, typed):  # noqa: F811
    fake = model({"topic": "job"})
    r = api.post(UNDERSTAND, headers=h, json={"text": typed}).json()
    assert r["kind"] == "crisis" and r["topic"] is None and "14416" in r["line"] and not fake.calls
    with api.session_factory() as s:
        assert s.scalar(select(DecisionAnswer)) is None


def test_the_model_can_also_see_a_crisis(api, h, model):  # noqa: F811
    model({"topic": "crisis"})
    assert "14416" in api.post(UNDERSTAND, headers=h, json={"text": "nothing matters any more"}).json()["line"]


@pytest.mark.parametrize("kind,word", [("health", "doctor"), ("legal", "lawyer"), ("sensitive", "not something")])
def test_health_law_and_fate_are_not_answered(api, h, model, kind, word):  # noqa: F811
    model({"topic": kind, "about": "your surgery"})
    r = api.post(UNDERSTAND, headers=h, json={"text": "?"}).json()
    assert r["kind"] == "general" and word in r["line"] and "surgery" not in r["line"]


def test_long_or_empty_text_is_refused(api, h, model):  # noqa: F811
    fake = model({"topic": "job"})
    for text in ("", "   ", "a" * 601):
        assert api.post(UNDERSTAND, headers=h, json={"text": text}).status_code == 422
    assert not fake.calls


def test_200_hindi_conjuncts_fit(api, h, model):  # noqa: F811
    text = "क्ष" * 200  # 200 letters as a person sees them, 600 code points
    assert len(text) == 600
    fake = model({"topic": "general"})
    assert api.post(UNDERSTAND, headers=h, json={"text": text, "lang": "hi"}).status_code == 200
    assert json.loads(fake.calls[0][1][0].text) == {"question": text}
    assert api.post(UNDERSTAND, headers=h, json={"text": text + "क"}).status_code == 422


def test_one_account_has_a_limit_that_never_holds_back_a_crisis(api, h, model, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RATE_LIMIT_UNDERSTAND_PER_ACCOUNT_HOUR", "3")
    monkeypatch.setenv("RATE_LIMIT_CHAT_PER_MINUTE", "100")
    get_settings.cache_clear()
    fake = model({"topic": "job"})
    codes = [api.post(UNDERSTAND, headers=h, json={"text": "my job"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429] and len(fake.calls) == 3
    r = api.post(UNDERSTAND, headers=h, json={"text": "I want to die"})
    assert r.status_code == 200 and r.json()["kind"] == "crisis"


def test_the_allowance_is_not_forgotten_when_old_entries_are_cleared():
    ratelimit.hit("slow", "a", 1, 3600.0)
    for i in range(1100):  # enough quick calls to set off the clearing
        ratelimit._check("quick", str(i), 5, 60.0, time_module.monotonic() + 120)
    with pytest.raises(HTTPException):
        ratelimit.hit("slow", "a", 1, 3600.0)


def test_the_topic_call_is_short_and_steady(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()
    config = get_topic_client()._body("s", [])["generationConfig"]
    assert config == {"maxOutputTokens": 512, "temperature": 0.1}


def test_the_old_choices_are_asked_and_read_as_before(api, h):  # noqa: F811
    """What a released app sends: no topic, and the same fields back."""
    answer = api.post(PATH, headers=h, json={"choice": "money"}).json()["answer"]
    assert set(answer) == {"choice", "task", "date", "question", "messages", "when_line", "when", "created_at"}
    assert answer["question"]["en"] == "Should I buy or invest now?"
    with api.session_factory() as s:
        assert "topic" not in s.scalar(select(DecisionAnswer)).texts


def test_every_choice_has_its_waiting_message():
    assert set(offers.WAITING) == set(decision.Choice.__args__)
