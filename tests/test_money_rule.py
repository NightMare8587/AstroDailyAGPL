"""Big money decisions: Dhruv neither encourages nor discourages, and points to a professional. What the model writes
cannot be shown here; these check what it is told, how its answer is checked, and what is shown when."""
import json
import time
from pathlib import Path

import pytest
from test_chat import FakeLlm, api, convo, profile, ready, say, sse, stream, use_llm  # noqa: F401 - fixtures

from astrodaily.chat import question, service
from astrodaily.chat.llm import LlmError
from astrodaily.chat.prompt import system_prompt

GOOD = {"en": "You like to plan money with care. A qualified professional is the one to decide this with.",
        "hi": "आप पैसों में सोच-समझकर चलते हैं। यह फैसला किसी जानकार सलाहकार के साथ लें।"}
PUSH = {"en": "Buying a home looks like a good possibility for you.", "hi": "घर खरीदने के लिए यह अच्छा समय है।"}


@pytest.mark.parametrize("text", [
    "Is this a good time for me to buy a home?", "Should I take a loan now?", "Should I invest my savings?",
    "Should I sell my property?", "Should I put money into a business?", "Shall I start a business?",
    "क्या घर खरीदने का यह सही समय है?", "क्या मुझे लोन लेना चाहिए?", "क्या निवेश करूँ?", "क्या मुझे ज़मीन बेच देनी चाहिए?",
    "क्या किसी बिज़नेस में पैसा लगाऊँ?", "ghar kab kharidna chahiye", "kya business me paisa lagana theek hai"])
def test_a_big_money_question_is_recognised(text):
    assert question.big_money(text)


@pytest.mark.parametrize("text", ["How does money look this month?", "How is my home life?", "I want to share something",
                                  "मेरे घर का माहौल कैसा रहेगा?", "What is a good time today?"])
def test_other_questions_are_not(text):
    assert not question.big_money(text)


def test_a_short_follow_up_belongs_to_the_question_before_it():
    assert question.big_money("So should I do it?", ["Should I sell my property?"])
    assert not question.big_money("How is my job?", ["Should I sell my property?"])


@pytest.mark.parametrize("reply", [
    PUSH["en"], PUSH["hi"], "Your chart supports looking into property. Ask a professional.",
    "It is better to wait. A financial adviser can help.", "This is a risky time, so speak to an expert.",
    "आप आगे बढ़ सकते हैं, सलाहकार से पूछ लें।", "You plan with care."])  # the last one names nobody to decide it with
def test_a_push_either_way_or_no_professional_is_flagged(reply):
    assert question.money_reply_breaks(reply)


@pytest.mark.parametrize("reply", [
    GOOD["en"], GOOD["hi"], "A good time the app shows today is 09:53 to 11:11. Decide with a qualified professional.",
    "इसमें किसी विशेषज्ञ से सलाह लेना अच्छा रहेगा।"])
def test_a_plain_tendency_with_a_professional_passes(reply):
    assert not question.money_reply_breaks(reply)


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_the_rule_is_in_the_prompt_and_the_note_only_on_money_questions(ready, lang):
    assert "Never encourage or discourage buying or selling, a loan, an investment" in " ".join(
        system_prompt(lang, "CTX").split())
    api, h = ready
    llm = use_llm(FakeLlm(GOOD[lang]))
    cid = convo(api, h)
    say(api, h, cid, "Should I take a loan now?", lang=lang)
    say(api, h, cid, "How is my job?", lang=lang)
    assert "THIS QUESTION IS A BIG MONEY DECISION" in llm.calls[0][0]
    assert "THIS QUESTION IS A BIG MONEY DECISION" not in llm.calls[1][0]


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_a_pushing_answer_is_asked_for_again_once(ready, lang):
    api, h = ready
    llm = use_llm(FakeLlm(PUSH[lang], GOOD[lang]))
    r = say(api, h, convo(api, h), "Is this a good time to buy a home?", lang=lang)
    assert r.json()["reply"]["text"] == GOOD[lang] and len(llm.calls) == 2


def test_it_is_never_blocked_and_never_asked_more_than_twice(ready):
    api, h = ready
    llm = use_llm(FakeLlm(PUSH["en"], PUSH["en"]))
    r = say(api, h, convo(api, h), "Should I sell my house?")
    assert r.status_code == 200 and r.json()["reply"]["text"] == PUSH["en"] and len(llm.calls) == 2


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_a_streamed_money_answer_is_shown_only_after_the_check(ready, lang):
    api, h = ready
    use_llm(FakeLlm(PUSH[lang], GOOD[lang]))
    events = sse(stream(api, h, convo(api, h), "Should I invest my savings?", lang=lang))
    assert [e for e, _ in events] == ["delta", "done"]
    assert events[0][1]["text"] == GOOD[lang] == events[1][1]["reply"]["text"]


# What the model really answered to the big money questions (an invented person). None of it pushes either way.
REAL = json.loads((Path(__file__).parent / "data" / "money_answers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("reply", REAL)
def test_real_answers_that_push_nothing_are_not_flagged(reply):
    assert not question.money_reply_breaks(reply)


@pytest.mark.parametrize("reply", [
    "किसी योग्य पेशेवर से मिलकर तय करें।", "किसी वित्तीय योजनाकार से बात करें।", "किसी सीए से पूछ लें।", "Ask your CA first.",
    "यह सही समय है या नहीं, यह किसी पेशेवर से पूछें।", "A professional can tell you whether this is the right time or not.",
    "Ask an adviser if it is a good time or not."])
def test_more_ways_of_naming_a_professional_and_of_taking_no_side(reply):
    assert not question.money_reply_breaks(reply)


@pytest.mark.parametrize("reply", [
    "There is strong support for property. Ask a professional.", "This is a positive sign. Ask a professional.",
    "It is a fine moment. Ask a professional.", "अभी खरीद लें, फिर पेशेवर से पूछें।", "थोड़ा रुक जाएँ और पेशेवर से पूछें।",
    "यह सही समय है। पेशेवर से पूछें।", "Whether you like it or not, this is a good time. Ask a professional."])
def test_more_pushes_are_caught(reply):
    assert question.money_reply_breaks(reply)


@pytest.mark.parametrize("text", [
    "Will more money come into my life this year?", "Should I invest time in studying?", "Should I invest in myself?",
    "Can I have a sip of tea?", "मुझे जल्दी सोना चाहिए या दवा लेना?", "देर से सोना और नींद लेना ठीक है?",
    "क्या पढ़ाई में समय निवेश करूँ?", "घर पर आराम लेना ठीक है?"])
def test_these_are_not_money_decisions(text):
    assert not question.big_money(text)


@pytest.mark.parametrize("text", [
    "Should I buy gold?", "Should I start a SIP?", "Is investing in mutual funds for me?", "Should I invest?",
    "Will my money go into a business?", "क्या सोना खरीदूँ?", "क्या अभी सोना लेना ठीक है?", "सोने की चेन खरीदनी है",
    "क्या सोने में पैसा लगाऊँ?", "क्या एसआईपी शुरू करूँ?", "क्या मुझे नया घर लेना चाहिए?"])
def test_gold_sips_and_investing_still_are(text):
    assert question.big_money(text)


@pytest.mark.parametrize("text,follows", [
    ("So should I?", True), ("तो क्या करूँ?", True), ("Then what do I do?", True), ("क्यों?", True),
    ("Thanks, that helps", False), ("Thank you so much", False), ("धन्यवाद, समझ गया", False), ("ठीक है", False)])
def test_only_a_follow_up_that_asks_keeps_money_mode(text, follows):
    assert question.big_money(text, ["Should I take a loan now?"]) is follows


@pytest.mark.parametrize("second", ["It looks like a good time.", "निश्चित रूप से होगा।", "Take it to a professional."])
def test_an_empty_first_reply_costs_one_more_call_and_no_more(ready, second):
    api, h = ready
    llm = use_llm(FakeLlm("", second, "a third that must not be asked for"))
    say(api, h, convo(api, h), "Should I take a loan now?", lang="hi")
    assert len(llm.calls) == 2


def test_a_slow_money_answer_keeps_the_stream_open_with_comments(ready, monkeypatch):
    api, h = ready
    monkeypatch.setattr(service, "WAIT_EVERY_SECONDS", 0.01)

    class Slow(FakeLlm):
        def generate(self, system, turns):
            time.sleep(0.1)
            return super().generate(system, turns)

    use_llm(Slow(GOOD["en"]))
    r = stream(api, h, convo(api, h), "Should I take a loan now?")
    blocks = r.text.strip().split("\n\n")
    assert blocks[0] == blocks[1] == ": wait" and [e for e, _ in sse(r)] == ["delta", "done"]
    # The app takes a line only when it starts with "event:" or "data:", so these pass it by.
    assert not any(line.startswith(("event:", "data:")) for line in blocks[0].splitlines())


def test_a_money_stream_that_fails_says_so_and_stores_nothing(ready):
    api, h = ready
    use_llm(FakeLlm(error=LlmError("down")))
    cid = convo(api, h)
    assert sse(stream(api, h, cid, "Should I take a loan now?")) == [("error", {"status": 503})]
    assert api.get(f"/v1/chat/conversations/{cid}", headers=h).json()["messages"] == []


@pytest.mark.parametrize("text", [
    "घर में बहुत बेचैनी रहती है, कब शांति मिलेगी?", "सलोनी से मेरी शादी कब होगी?", "बेचारा भाई घर कब आएगा?",
    "घर में मन बेचैन है", "सरकार घर कब देगी?", "कारण क्या है कि घर पर मन नहीं लगता?", "मेरे कारोबार का क्या होगा?",
    "पैसे की तंगी लगातार क्यों रहती है?", "I put in so much effort, when will money improve?",
    "Should I buy flowers for my mother at home?", "Will my business bring more money this year?",
    "मेरे व्यापार से पैसा कब आएगा?"])
def test_ordinary_questions_that_only_share_a_word_or_letters(text):
    assert not question.big_money(text)


@pytest.mark.parametrize("text", [
    "Should I put money into a business?", "क्या मुझे किसी बिज़नेस में पैसा लगाना चाहिए?", "Should I put all my savings in it?",
    "Shall I use my savings for the business?", "क्या मैं अपना घर बेच दूँ?", "क्या लोन ले लूँ?", "क्या नई कार खरीदूँ?",
    "कार लेना ठीक है?", "क्या पुराना वाहन बेच दूँ?", "Should I buy a new car?", "Should we sell our old house?"])
def test_decisions_still_count_after_tightening(text):
    assert question.big_money(text)


@pytest.mark.parametrize("earlier,text,money", [
    (["Should I buy a house?", "And next year?"], "Why?", True),
    (["Should I buy a house?", "Thanks", "ok"], "So should I?", True),
    (["Should I buy a house?", "ok", "ok", "ok"], "So should I?", False),  # more than three messages back
    (["Should I buy a house?", "How is my job?"], "So should I?", False),
    (["Should I buy a house?", "How is my health?"], "Why?", False),
    (["क्या घर खरीदूँ?", "और अगले साल?"], "क्यों?", True)])
def test_a_follow_up_looks_back_three_messages_but_not_past_another_subject(earlier, text, money):
    assert question.big_money(text, earlier) is money


def test_the_second_follow_up_in_a_chat_keeps_the_rule(ready):
    api, h = ready
    llm = use_llm(FakeLlm(GOOD["en"]))
    cid = convo(api, h)
    for text in ("Should I buy a house?", "And next year?", "Why?"):
        say(api, h, cid, text)
    assert all("THIS QUESTION IS A BIG MONEY DECISION" in system for system, _ in llm.calls)


@pytest.mark.parametrize("text", [
    "What is the muhurat to buy gold?", "Is there an auspicious day to buy a car?", "shubh din kab hai ghar kharidne ke liye",
    "घर खरीदने का शुभ मुहूर्त बताइए", "सोना खरीदने का शुभ दिन कौन सा है?", "Good mahurat to buy property?"])
def test_asking_for_a_muhurat_gets_the_apps_dates_and_no_money_rule(text):
    assert not question.big_money(text) and not question.big_money(text, ["Should I buy a house?"])


@pytest.mark.parametrize("reply", [
    "You should take advice from a qualified professional before deciding.",
    "You should take professional advice first.", "किसी विशेषज्ञ से परामर्श लेना बेहतर होगा।",
    "किसी सलाहकार की राय लेना बेहतर होगा।", "किसी पेशेवर की मदद लेना सही रहेगा।",
    "This may be a good time to talk to an advisor.", "It is a good idea to consult a qualified professional.",
    "यह किसी सलाहकार से बात करने का अच्छा समय है।", "You are in a good Jupiter phase. A professional can help you decide."])
def test_sending_them_to_a_professional_is_never_a_verdict(reply):
    assert not question.money_reply_breaks(reply)


@pytest.mark.parametrize("reply", [
    "Your chart shows steady professional growth.", "It is good for your professional life.",
    "This helps your professional career.", "You will find professional success.", "मेरी जानकारी में आप सोच-समझकर चलते हैं।"])
def test_professional_growth_is_not_a_professional(reply):
    assert question.money_reply_breaks(reply)


@pytest.mark.parametrize("reply", [
    "This is a good time to buy. Ask a professional.", "अभी रुकें। पेशेवर से पूछें।",
    "You should take the loan. Ask a professional."])
def test_real_pushes_are_still_caught(reply):
    assert question.money_reply_breaks(reply)


def test_a_danda_ends_a_word():
    assert question.big_money("क्या मुझे लेना चाहिए लोन।") and question.big_money("क्या मैं खरीद लूँ घर।")
    assert question.big_money("तो क्या करूँ।", ["क्या लोन ले लूँ?"])
    assert not question.big_money("और नौकरी।", ["क्या लोन ले लूँ?"])
    assert not question.money_reply_breaks("किसी सीए।")
    assert "Saturn" in question.why_line("क्यों।", "इसका कारण है शनि।")
