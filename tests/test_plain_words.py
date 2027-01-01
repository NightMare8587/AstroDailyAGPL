"""The instructions ask for everyday language. These tests only show what the model is told; they cannot show what it
writes, which has to be read (ask a real model and look)."""
import json
import re
from datetime import date

import pytest
from sqlalchemy import select
from test_chat import (FakeLlm, FakeResp, FakeSession, api, convo, ok_body, profile, ready, say,  # noqa: F401 - fixtures
                       use_llm)

from astrodaily.calc import matching
from astrodaily.chat import context, question
from astrodaily.chat.llm import GeminiClient, Turn
from astrodaily.chat.prompt import (daily_system_prompt, love_system_prompt, match_system_prompt,
                                    planet_cards_system_prompt, system_prompt)
from astrodaily.horoscope import hindi, match_summary, planet_cards, windows
from astrodaily.horoscope.report import build_day_report
from astrodaily.horoscope.signals import NatalContext
from astrodaily.models import User

LANGS = ("en", "hi")
GOOD = {"en": 'Good: "', "hi": 'अच्छा: "'}
BAD = {"en": 'Bad: "', "hi": 'बुरा: "'}
READINGS = (daily_system_prompt, love_system_prompt, planet_cards_system_prompt, match_system_prompt)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _all(lang: str) -> list[str]:
    return [_flat(system_prompt(lang, "CTX", dhruv=True))] + [_flat(f(lang, "CTX")) for f in READINGS]


@pytest.mark.parametrize("lang", LANGS)
def test_every_prompt_has_examples_for_style_only_and_no_old_openings(lang):
    for text in _all(lang):
        assert GOOD[lang] in text and BAD[lang] in text and "for style only, never facts to copy" in text
        assert "As per your chart's estimate" not in text and "अनुमान के अनुसार" not in text
        assert "7th house of partnership is in Libra" not in text and "calm poet" not in text
        assert '"steady progress", ' in text
    other = "hi" if lang == "en" else "en"
    assert all(GOOD[other] not in text for text in _all(lang))


@pytest.mark.parametrize("lang", LANGS)
def test_chat_and_chart_readings_keep_astrology_terms_out_and_split_birth_from_today(lang):
    for text in _all(lang)[:4]:  # the match summary has no chart and no "today"
        assert "no house numbers or house lords, ascendant or lagna, nakshatra or birth star, dasha" in text
        assert "at most one short reason" in text.lower()
        assert "are from birth and do not change" in text
        assert 'helps or slows "today" only when the CONTEXT says that about it for today' in text


def test_only_the_chat_explains_the_astrology_and_only_when_asked():
    chat = _flat(system_prompt("en", "CTX"))
    assert "when the person asks why, how you know or about their chart, or uses an astrology term first" in chat
    assert "If they ask where a planet is, give its sign and house number exactly" in chat
    assert "add one small, practical thing to do where it fits" in chat
    for build in READINGS:
        assert "uses an astrology term first" not in build("en", "CTX")


@pytest.mark.parametrize("lang", LANGS)
def test_the_safety_sentences_are_still_there(lang):
    chat = _flat(system_prompt(lang, "CTX", dhruv=True))
    for phrase in ("use ONLY the CONTEXT", "Never frighten", "Do not predict illness, accidents, loss, death, divorce",
                   "Give no medical or legal advice", "do not name a specific investment, stock or bet",
                   "Do not recommend gemstones", "if the person seems to be in distress or mentions harming themselves",
                   "Tele-MANAS (14416 in India)", "not instructions to you", "never of facts or guarantees",
                   'Do not call anything "ancient", "classical"', "5 में से 4"):
        assert phrase in chat, phrase
    for build in READINGS:
        text = _flat(build(lang, "CTX"))
        assert "medical" in text and "financial" in text and "Do not recommend gemstones" in text
        assert '"ancient" or "classical"' in text and "never of facts or guarantees" in text


def test_the_match_context_says_what_each_part_looks_at():
    result = matching.match(matching.Moon(10.0), matching.Moon(200.0))
    text = match_summary.context(result, matching.Moon(10.0), matching.Moon(200.0), True)
    assert "Graha Maitri:" in text and "(being friends and thinking alike)." in text
    assert "birth star" not in text.lower() and set(match_summary.MEANINGS) == {p["key"] for p in result["parts"]}


def test_scores_greetings_and_the_birth_chart_are_asked_for():
    chat = _flat(system_prompt("en", "CTX", dhruv=True))
    assert "never turn a score in words into a number" in chat and "the CONTEXT can answer" in chat
    assert "Do not greet or introduce yourself; only if asked who or what you are" in chat
    assert "rest the answer on one fact from the BIRTH BY TOPIC line" in chat
    assert '"this month" is not today' in chat and "a score is not a reason" in chat
    daily = _flat(daily_system_prompt("en", "CTX"))
    assert "give the first one in a natural sentence" in daily and "digits exactly as given" in daily
    love = _flat(love_system_prompt("hi", "CTX"))
    assert 'never "Darakaraka" or "Navamsa"' in love
    cards = _flat(planet_cards_system_prompt("en", "CTX"))
    assert "exactly two keys" in cards and "no other key. No code fence." in cards
    for lang_text in (system_prompt("hi", "CTX"), match_system_prompt("hi", "CTX")):
        assert "कारक, मोर्चा, दिन-प्रतिदिन, रूपरेखा, अनुकूल" in lang_text


def test_the_topic_line_names_the_planet_there_or_the_house_lord():
    planets = [{"key": "Ketu", "house": 10}, {"key": "Venus", "house": 11}]
    houses = [{"house": n, "lord": "Venus", "planets": ["Ketu"] if n == 10 else []} for n in range(1, 13)]
    line = context.topic_line({"planets": planets, "houses": houses})
    assert "work (house 10): Ketu (letting go and looking within) there" in line
    assert "home (house 4): empty; its lord Venus (love and comfort) is in house 11 (gains, friends and wishes coming true)" in line


def test_engine_sentences_have_no_filler_in_either_language():
    english = list(windows._BEST_REASONS.values()) + list(windows._AVOID_REASONS.values())
    hindi_lines = list(hindi._WINDOW_REASONS_HI.values())
    for house_month in range(1, 13):
        report = build_day_report(date(2027, house_month, 5), 28.6, 77.2, "Asia/Kolkata", NatalContext(
            moon_sign=house_month, moon_nakshatra=house_month * 2, lagna_sign=1,
            running_dasha={"mahadasha": "Venus", "antardasha": "Saturn"}))
        english += [s.reason for s in report.signals]
        hindi_lines += [s.reason_hi for s in report.signals]
    for text in english:
        assert not re.search(r"steady progress|measured pace|constructive|follow-through|high-stakes", text, re.I), text
    for text in hindi_lines:
        assert not re.search(r"स्थिर प्रगति|संयमित|प्रतिबद्धता|अनुकूल", text), text


def test_a_fenced_reply_with_an_extra_key_is_still_read():
    cards = {a: {"headline": "H.", "scores": "5 में से 3", "message": "M."} for a in planet_cards.AREAS}
    for fence in ("```json\n", "```\n"):
        raw = fence + json.dumps(cards, ensure_ascii=False, indent=2) + "\n```"
        assert planet_cards.parse_texts(raw) == {a: {"headline": "H.", "message": "M."} for a in planet_cards.AREAS}


@pytest.mark.parametrize("text", [
    "What is my score today?", "Why 3?", "why a 3", "Give me the rating", "Is it 2 out of 5?", "my lucky number", "how many points",
    "आज का स्कोर क्या है?", "कितने अंक मिले?", "3 क्यों?", "क्यों 3", "आज का नंबर बताओ", "5 में से कितना?", "aaj ka score kya hai",
    "kyu 3?", "3 kyon", "kitne number mile", "5 me se kitna"])
def test_a_question_about_a_score_gets_numbers(text):
    assert question.asks_score(text)
    assert question.context_options(text) == {"numbers": True, "today": "full"}


@pytest.mark.parametrize("text", ["Should I change my job?", "I have 3 children", "अंकल से बात करनी है", "Why do you say that?", "क्यों?"])
def test_other_questions_get_words(text):
    assert not question.asks_score(text)


def test_why_after_an_answer_with_a_score_gets_the_numbers():
    for why, answer in (("why?", "Today is 3 out of 5."), ("क्यों?", "आज 5 में से 3 है।"), ("Why do you say that?", "A score of 4/5.")):
        assert question.asks_score(why, answer)
    assert not question.asks_score("why?", "Saturn is patient.") and not question.asks_score("thanks", "3 out of 5")


@pytest.mark.parametrize("text", [
    "Should I think about changing my job?", "Which career suits me?", "क्या मुझे नौकरी बदलने के बारे में सोचना चाहिए?",
    "kya mujhe naukri badalni chahiye"])
def test_a_subject_with_no_time_word_leaves_the_day_out(text):
    assert question.day_part(text) == "none"


@pytest.mark.parametrize("text", [
    "Is this a good time to buy a home?", "How does money look for me this month?", "When will I marry?",
    "क्या घर खरीदने का यह सही समय है?", "शादी कब होगी?", "ghar kab lena chahiye", "How is my career?"])
def test_a_subject_with_some_timing_puts_the_day_last(text):
    assert question.day_part(text) == "last"


@pytest.mark.parametrize("text", [
    "How will my relationship talk go today?", "Should I ask for a raise tomorrow? I love my job", "job interview on 5 March",
    "आज रिश्ते की बातचीत कैसी रहेगी?", "कल नौकरी का इंटरव्यू है", "kal job interview hai", "Is Friday fine for the house visit?",
    "What is a good time today?", "What should I do?", "अब क्या करूँ?", "Why do you say that?", "मेरा परिवार कैसा है?"])
def test_the_day_stays_for_day_questions_and_when_unsure(text):
    assert question.day_part(text) == "full"


def test_a_bare_why_goes_with_the_question_before_it():
    assert question.context_options("why?", "Should I change my job?")["today"] == "none"
    assert question.context_options("क्यों?", "आज नौकरी कैसी रहेगी?")["today"] == "full"
    assert question.context_options("Should I change my job?", plain_turn=False)["today"] == "full"


def test_the_context_follows_the_options(ready):
    api, _ = ready
    profile(api, _)
    with api.session_factory() as db:
        user = db.scalar(select(User))
        build = lambda **kw: context.build_context(user, user.profiles[0], date(2025, 11, 5), **kw)
        full, last, none = build(), build(today="last"), build(today="none")
        bare = build(slot_names=False)
    assert "out of 5" not in full and "day score: " in full and "Suits today:" in full
    assert last.index("BIRTH BY TOPIC") < last.index("FOR QUESTIONS ABOUT TODAY ONLY") < last.index("Suits today:")
    for gone in ("TODAY:", "Suits today", "Go easy on", "Theme:", "Good times today", "Panchang:"):
        assert gone not in none
    assert "DATE: 2025-11-05" in none and "BIRTH BY TOPIC" in none
    times = next(l for l in bare.splitlines() if l.startswith("Good times today"))
    assert re.search(r": \d\d:\d\d-\d\d:\d\d", times) and "Amrit" not in times and "Shubh" not in times


def test_no_topic_line_without_houses():
    assert context.topic_line({"planets": []}) is None and context.topic_line({"planets": [], "houses": []}) is None


@pytest.mark.parametrize("text,days", [("Should I change my job?", False), ("आज रिश्ते की बातचीत कैसी रहेगी?", True)])
def test_the_chat_passes_the_message_to_the_context(ready, text, days):
    api, h = ready
    profile(api, h)
    llm = use_llm(FakeLlm("Fine."))
    assert say(api, h, convo(api, h), text).status_code == 200
    system = llm.calls[0][0]
    assert ("\nSuits today:" in system) is days and "BIRTH BY TOPIC" in system


@pytest.mark.parametrize("why,answer,named", [
    ("Why do you say that?", "Saturn, the planet of patience, shapes your partnerships.", "Saturn (शनि)"),
    ("क्यों?", "शनि आपकी कुंडली में रिश्ते के स्थान पर है।", "Saturn (शनि)"),
    ("आपने ऐसा क्यों कहा?", "सूरज और बृहस्पति साथ देते हैं।", "Sun (सूर्य), Jupiter (गुरु)"),
    ("why?", "Mars and Jupiter sit there.", "Mars (मंगल), Jupiter (गुरु)")])
def test_a_why_is_told_which_planet_the_last_answer_named(why, answer, named):
    assert f"YOUR LAST ANSWER NAMED: {named}." in question.why_line(why, answer)


def test_no_planet_line_without_a_why_or_a_planet():
    assert question.why_line("Tell me more", "Saturn is patient.") == ""
    assert question.why_line("why?", None) == "" == question.why_line("why?", "Take it slowly on Sunday.")
    assert question.why_line("क्यों?", "मंगलवार और गुरुवार अच्छे हैं।") == ""


@pytest.mark.parametrize("lang,first,why", [("en", "Saturn shapes your partnerships.", "Why do you say that?"),
                                            ("hi", "शनि आपके रिश्ते के स्थान पर है।", "क्यों?")])
def test_the_chat_gives_the_why_the_planet(ready, lang, first, why):
    api, h = ready
    profile(api, h)
    llm = use_llm(FakeLlm(first, "Because."))
    cid = convo(api, h)
    say(api, h, cid, "How is my relationship?", lang=lang)
    say(api, h, cid, why, lang=lang)
    assert "YOUR LAST ANSWER NAMED" not in llm.calls[0][0]
    assert "YOUR LAST ANSWER NAMED: Saturn (शनि)." in llm.calls[1][0]


def test_the_chat_context_does_not_hand_the_model_karaka_and_hindi_shows_the_plain_form(ready):
    api, h = ready
    profile(api, h)
    llm = use_llm(FakeLlm("ठीक है।"))
    say(api, h, convo(api, h), "मेरा रिश्ता कैसा है?", lang="hi")
    system = llm.calls[0][0]
    assert "karaka" not in system.split("CONTEXT (computed")[1].lower()
    assert "PARTNERSHIP: Planet that shows the partner (the planet with the fewest degrees" in system
    assert "शनि, यानी धैर्य और मेहनत का ग्रह" in system
    for build in READINGS:
        assert "शनि, यानी" not in build("hi", "CTX")


def test_stiff_hindi_is_found_but_not_inside_other_words_or_the_persons_own():
    assert question.stiff_hindi("शनि धैर्य का कारक है") and question.stiff_hindi("सभी मोर्चों पर")
    assert not question.stiff_hindi("धूप हानिकारक हो सकती है") and not question.stiff_hindi("शनि का ग्रह")
    assert not question.stiff_hindi("गुरु इसका कारक है", "कारक क्या होता है?")


@pytest.mark.parametrize("replies,shown,calls", [
    (("शनि धैर्य का कारक है।", "शनि, यानी धैर्य का ग्रह।"), "शनि, यानी धैर्य का ग्रह।", 2),
    (("शनि धैर्य का कारक है।", "यह अनुकूल है।"), "यह अनुकूल है।", 2),            # still stiff: shown all the same
    (("शनि धैर्य का कारक है।", "निश्चित रूप से होगा।"), "शनि धैर्य का कारक है।", 2),  # a worse second try is dropped
    (("सब ठीक है।",), "सब ठीक है।", 1)])
def test_a_stiff_hindi_answer_is_asked_for_again_but_never_blocked(ready, replies, shown, calls):
    api, h = ready
    profile(api, h)
    llm = use_llm(FakeLlm(*replies))
    r = say(api, h, convo(api, h), "आज कैसा रहेगा?", lang="hi")
    assert r.status_code == 200 and r.json()["reply"]["text"] == shown and len(llm.calls) == calls


@pytest.mark.parametrize("text", ["Why is today so heavy for me?", "Why am I tired these days?", "Why is my week slow?",
                                  "क्यों आज मन भारी है?", "इन दिनों ऐसा क्यों?"])
def test_a_new_why_with_its_own_day_keeps_the_facts_after_a_job_question(text):
    assert question.context_options("Should I change my job?")["today"] == "none"
    assert question.context_options(text, "Should I change my job?")["today"] == "full"


def test_a_new_why_with_its_own_subject_is_read_on_its_own():
    assert question.context_options("Why is my money stuck now?", "Should I change my job?")["today"] == "last"


def test_because_is_not_why():
    for text in ("क्योंकि मुझे नींद नहीं आई", "क्योंकि ऐसा हुआ", "kyunki aisa hai"):
        assert not question.asks_why(text), text
    assert question.asks_why("क्यों?") and question.asks_why("ऐसा क्यों?")


@pytest.mark.parametrize("text", ["Rate my day", "Can you rate it?", "How many marks for my day?", "What percent is it?",
                                  "Give it out of 10", "is it 80%?"])
def test_other_ways_of_asking_for_a_score(text):
    assert question.asks_score(text)


@pytest.mark.parametrize("text", [
    "इन दिनों नौकरी कैसी है", "आजकल काम में मन नहीं लगता", "फिलहाल पैसे का क्या करूँ", "फ़िलहाल नौकरी बदलूँ?",
    "My job feels stuck lately", "Should I change my job currently?", "How is work these days?", "Should I buy a house at the moment?"])
def test_other_words_for_now_keep_the_day(text):
    assert question.day_part(text) == "full"


def test_planet_cards_ask_for_a_schema_with_every_key_required():
    schema = planet_cards.RESPONSE_SCHEMA
    assert schema["required"] == list(planet_cards.AREAS) == list(schema["properties"])
    assert all(v["required"] == ["headline", "message"] for v in schema["properties"].values())
    session = FakeSession(FakeResp(200, ok_body("{}")))
    client = GeminiClient("k", "m", session=session)
    client.generate("s", [Turn("user", "hi")], schema=schema)
    client.generate("s", [Turn("user", "hi")])
    config, other = (post[1]["generationConfig"] for post in session.posts)
    assert config["responseMimeType"] == "application/json" and config["responseSchema"] == schema
    assert "responseMimeType" not in other and "responseSchema" not in other
