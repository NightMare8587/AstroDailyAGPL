"""The personal line on the day's card (horoscope/for_you.py)."""
import re
from datetime import date, time, timedelta

import pytest

from astrodaily.calc import moonsign
from astrodaily.horoscope import NatalContext, build_day_report, for_you as module, service
from astrodaily.horoscope.card import build_card
from astrodaily.horoscope.for_you import for_you

from test_horoscope_api import DAY, api, login, make_profile  # noqa: F401


def card_with(tara, moon_good, *day_signals):
    ids = ["chandra_bala_good" if moon_good else "chandra_bala_poor", *day_signals]
    why = [{"id": i, "params": {}} for i in ids]
    return {"score": 3, "why": why + [{"id": "tara_x", "params": {"tara": tara}}]}


@pytest.mark.parametrize("tara", range(1, 10))
@pytest.mark.parametrize("moon_good", [True, False])
def test_all_nine_taras_with_a_good_and_a_weak_moon(tara, moon_good):
    star_good = tara in {2, 4, 6, 8, 9}
    line = for_you(card_with(tara, moon_good), "en")
    assert line["level"] == {2: "good", 1: "normal", 0: "finish"}[star_good + moon_good]
    assert line["headline"] == {"good": "Today suits you well for new starts", "normal": "A normal day for you",
                                "finish": "Better for finishing things than starting"}[line["level"]]
    assert [r["good"] for r in line["reasons"]] == [star_good, moon_good]
    assert ("your own birth star" in line["reasons"][0]["text"]) == (tara == 1)
    assert line["names"] == "Tara Bala and Chandra Bala"


def test_hindi():
    line = for_you(card_with(2, True), "hi")
    assert line["headline"] == "आज नई शुरुआत आपके लिए अच्छी है" and line["names"] == "तारा बल और चंद्र बल"
    assert line["reasons"][0]["text"] == "आज का तारा आपके जन्म तारे से अच्छा मेल खाता है।"
    assert for_you(card_with(3, True), "hi")["headline"] == "आज का दिन आपके लिए सामान्य है"
    assert for_you(card_with(3, False), "hi")["headline"] == "आज नया शुरू करने से अच्छा, पुराना पूरा करें"
    assert for_you(card_with(1, True), "hi")["reasons"][0]["text"] == "आज का तारा आपका अपना जन्म तारा है।"


@pytest.mark.parametrize("signal", sorted(module.AGAINST_NEW_STARTS))
def test_a_good_line_does_not_promise_new_starts_on_a_day_against_them(signal):
    line = for_you(card_with(2, True, signal), "en")
    assert line["level"] == "good" and line["headline"] == "Today suits you well for work already going on"
    assert for_you(card_with(2, True, signal), "hi")["headline"] == "आज चल रहे काम आपके लिए अच्छे रहेंगे"
    assert for_you(card_with(3, True, signal), "en")["headline"] == "A normal day for you"


def test_a_slow_day_does_not_promise_new_starts():
    line = for_you({**card_with(2, True), "score": 2}, "en")
    assert line["level"] == "good" and line["headline"] == "Today suits you well for work already going on"


# What a card says when it advises against new starts, and the suits tags that say the same.
ADVICE_AGAINST = re.compile(r"(not for|avoid|rather than making|than to|than for)[^.]*(new |launch)|steady routine",
                            re.IGNORECASE)
SUITS_AGAINST = {"avoid_launches", "avoid_auspicious_starts", "avoid_new_ventures", "mixed_routine"}
STARS = [(1, 1), (2, 5), (4, 8), (6, 13), (7, 15), (9, 20), (11, 24), (12, 27)]  # (Moon sign, birth star)


def test_new_starts_are_never_promised_against_the_cards_own_words():
    """Every day of a year, for several birth stars."""
    promised, against, advising = 0, 0, set()
    for n in range(365):
        day = date(2026, 1, 1) + timedelta(days=n)
        panchang = service._panchang(day, 28.6139, 77.2090, "Asia/Kolkata")
        for sign, star in STARS:
            natal = NatalContext(moon_sign=sign, moon_nakshatra=star)
            card = build_card(build_day_report(day, 28.6139, 77.2090, "Asia/Kolkata", natal), panchang)
            line = for_you(card, "en")
            if line["level"] != "good":
                continue  # "normal" and "finish" never speak of new starts
            said = {s["id"] for s in card["why"]
                    if ADVICE_AGAINST.search(s["reason"]) or SUITS_AGAINST & set(s["params"].get("suits", []))}
            advising |= said
            if "new starts" in line["headline"]:
                promised += 1
                assert not said and card["score"] > 2, (day, sign, star, said, card["score"])
            else:
                against += 1
    assert promised and against  # both headlines really turn up
    assert advising >= {"amavasya", "rikta_tithi", "vishti_karana", "nakshatra_ugra", "nakshatra_tikshna",
                        "nakshatra_mishra"}


def test_a_card_by_moon_sign_alone_has_no_line():
    assert for_you(service.rashi_card_core(5, date(2025, 11, 5), 28.6139, 77.2090, "Asia/Kolkata"), "en") is None


def test_the_line_reads_the_engine_card_and_changes_nothing():
    day = date(2025, 11, 5)
    report = build_day_report(day, 28.6139, 77.2090, "Asia/Kolkata", NatalContext(moon_sign=5, moon_nakshatra=10))
    panchang = service._panchang(day, 28.6139, 77.2090, "Asia/Kolkata")
    card, same = build_card(report, panchang), build_card(report, panchang)
    assert for_you(card, "en") and card == same


# ---------------------------------------------------------------- endpoints

def test_the_persons_card_has_the_line_and_the_same_scores(api):  # noqa: F811
    h = login(api)
    p = make_profile(api, h)
    for url in ("/v1/me/horoscope", f"/v1/profiles/{p['id']}/horoscope"):
        en = api.get(url, headers=h, params={"date": DAY}).json()
        hi = api.get(url, headers=h, params={"date": DAY, "lang": "hi"}).json()
        assert en["for_you"]["level"] == hi["for_you"]["level"]
        assert hi["for_you"]["names"] == "तारा बल और चंद्र बल"
    # What was cached for this person is untouched by the line.
    core = service.profile_card_core(date(1990, 5, 15), time(10, 0), 28.65195, 77.23149, "Asia/Kolkata", None,
                                     date(2025, 11, 5), 28.65195, 77.23149, "Asia/Kolkata")
    assert "for_you" not in core


# Worked out on origin/main (4334353), before the line: career, money, relationships, health, mind.
@pytest.mark.parametrize("day,score,areas", [
    ("2025-11-05", 3, [3, 3, 3, 3, 3]),
    ("2025-11-09", 3, [3, 3, 3, 3, 3]),
    ("2025-11-20", 2, [1, 2, 2, 2, 1]),
    ("2026-03-01", 4, [4, 4, 3, 4, 4]),
])
def test_the_scores_are_the_ones_from_before_the_line(api, day, score, areas):  # noqa: F811
    h = login(api)
    make_profile(api, h)
    card = api.get("/v1/me/horoscope", headers=h, params={"date": day}).json()
    assert card["for_you"] and card["score"] == score and [a["score"] for a in card["areas"]] == areas


def test_a_sign_only_card_has_no_line(api):  # noqa: F811
    assert api.get("/v1/horoscope/rashi/5", params={"date": DAY}).json()["for_you"] is None


def test_no_line_without_a_birth_time(api):  # noqa: F811
    h = login(api)
    signs = moonsign.candidate_signs(date(1990, 5, 13), "Asia/Kolkata", None)
    make_profile(api, h, birth_date="1990-05-13", birth_time=None, moon_sign=signs[0])
    assert api.get("/v1/me/horoscope", headers=h, params={"date": DAY}).json()["for_you"] is None


def test_the_birth_time_picks_the_star_on_a_day_the_moon_changes_it(api):  # noqa: F811
    """On 15 May 1990 the Moon goes from star 20 to 21: the line follows the one at the birth time."""
    born = date(1990, 5, 15)
    h = login(api)
    pid = make_profile(api, h, birth_time="00:00")["id"]
    seen = []
    for at, star in (("00:00", 20), ("23:59", 21)):
        assert moonsign.moon_at_birth(born, time.fromisoformat(at), "Asia/Kolkata", None).nakshatra == star
        assert api.patch(f"/v1/profiles/{pid}", headers=h, json={"birth_time": at}).status_code == 200
        card = api.get("/v1/me/horoscope", headers=h, params={"date": "2025-11-06"}).json()
        tara = (card["panchang"]["nakshatra"]["number"] - star) % 9 + 1
        first = card["for_you"]["reasons"][0]
        assert first["good"] == (tara in {2, 4, 6, 8, 9})
        assert ("your own birth star" in first["text"]) == (tara == 1)
        seen.append(first["good"])
    assert seen[0] != seen[1]  # the two stars really give different lines
