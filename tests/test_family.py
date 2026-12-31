"""Saved family members: the relation, what a rename keeps, and what deleting a person removes."""
import uuid
from datetime import date

import pytest
from sqlalchemy import func, select

from astrodaily.calc import moonsign
from astrodaily.config import get_settings
from astrodaily.models import (BirthProfile, ChatConversation, ChatMessage, ChatReport, DailyHoroscope,
                               DailyPlanetCards, DecisionAnswer, DhruvFollowup, HoroscopeFeedback, LoveReading,
                               MatchSummary)
from test_profiles import BODY, api, login, make  # noqa: F401 (api is a fixture)


def test_relation_is_optional_saved_changed_and_cleared(api):
    h = login(api)
    make(api, h)
    old_app = make(api, h, label="Asha")  # a version that never sends it
    assert old_app["relation"] is None
    p = make(api, h, label="Ravi", relation="father")
    assert p["relation"] == "father"
    url = f"/v1/profiles/{p['id']}"
    assert api.patch(url, headers=h, json={"label": "Ravi K"}).json()["relation"] == "father"  # not sent: kept
    assert api.patch(url, headers=h, json={"relation": "grandparent"}).json()["relation"] == "grandparent"
    assert [x["relation"] for x in api.get("/v1/profiles", headers=h).json()] == [None, None, "grandparent"]
    assert [x["relation"] for x in api.get("/v1/me/export", headers=h).json()["profiles"]] == [None, None, "grandparent"]
    assert api.patch(url, headers=h, json={"relation": None}).json()["relation"] is None


@pytest.mark.parametrize("relation", ["cousin", "Mother", ""])
def test_unknown_relation_is_refused(api, relation):
    h = login(api)
    assert api.post("/v1/profiles", headers=h, json={**BODY, "label": "A", "relation": relation}).status_code == 422
    p = make(api, h, label="B", relation="friend")
    assert api.patch(f"/v1/profiles/{p['id']}", headers=h, json={"relation": relation}).status_code == 422
    assert api.get(f"/v1/profiles/{p['id']}", headers=h).json()["relation"] == "friend"


def test_your_own_profile_has_no_relation(api):
    h = login(api)
    mine = make(api, h, relation="friend")
    assert mine["relation"] is None
    assert api.patch(f"/v1/profiles/{mine['id']}", headers=h, json={"relation": "other"}).json()["relation"] is None
    other = make(api, h, label="A", relation="sister")
    assert api.patch(f"/v1/profiles/{other['id']}", headers=h, json={"label": "Me"}).json()["relation"] is None


def test_ten_people_including_you(api):
    assert get_settings().max_profiles_per_user == 10
    h = login(api)
    for n in range(10):
        make(api, h, label=f"P{n}")
    assert api.post("/v1/profiles", headers=h, json=BODY).status_code == 409


def _written(api, mine, other):
    """One row of everything that points at [other]: chats, readings, cards, matches and a rating."""
    with api.session_factory() as db:
        uid = db.get(BirthProfile, uuid.UUID(mine)).user_id
        pid = uuid.UUID(other)
        chat = ChatConversation(user_id=uid, profile_id=pid)
        db.add(chat)
        db.flush()
        db.add_all([
            ChatMessage(conversation_id=chat.id, role="user", text="hi", lang="en"),
            ChatReport(user_id=uid, conversation_id=chat.id, reason="other", message_text="x"),
            DhruvFollowup(user_id=uid, conversation_id=chat.id, kind="other", label="exam", event_date=date(2027, 1, 1),
                          status="accepted"),
            DailyHoroscope(user_id=uid, profile_id=pid, local_date=date(2026, 1, 1), lang="en", text="t"),
            LoveReading(user_id=uid, profile_id=pid, lang="en", text="t"),
            DailyPlanetCards(user_id=uid, profile_id=pid, local_date=date(2026, 1, 1), lang="en", texts={}),
            MatchSummary(user_id=uid, first_profile_id=uuid.UUID(mine), second_profile_id=pid, lang="en", text="t"),
            MatchSummary(user_id=uid, first_profile_id=pid, second_profile_id=uuid.UUID(mine), lang="hi", text="t"),
            HoroscopeFeedback(user_id=uid, profile_id=pid, subject=f"profile:{pid}", local_date=date(2026, 1, 1), rating=1,
                              engine_version="1", ruleset_version="1"),
            DecisionAnswer(user_id=uid, choice="marriage", texts={"question": {"en": "q", "hi": "q"}}),
        ])
        db.commit()


ABOUT_A_PERSON = (ChatConversation, ChatMessage, DhruvFollowup, DailyHoroscope, LoveReading, DailyPlanetCards,
                  MatchSummary, HoroscopeFeedback)


def _count(api, model):
    with api.session_factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_a_new_name_or_relation_keeps_what_was_written(api):
    h = login(api)
    mine, other = make(api, h)["id"], make(api, h, label="Asha")["id"]
    _written(api, mine, other)
    before = {m: _count(api, m) for m in ABOUT_A_PERSON}
    r = api.patch(f"/v1/profiles/{other}", headers=h, json={"label": "Asha K", "relation": "mother"})
    assert r.status_code == 200, r.text
    assert {m: _count(api, m) for m in ABOUT_A_PERSON} == before


def test_choosing_the_other_moon_sign_forgets_what_was_written(api):
    h = login(api)
    mine = make(api, h)["id"]
    # A date on which the Moon changed sign in India, so there are two signs to choose from.
    day, cands = next((d, c) for d in (date(1990, 5, n) for n in range(16, 29))
                      if len(c := moonsign.candidate_signs(d, "Asia/Kolkata", None)) == 2)
    first, second = cands
    other = make(api, h, label="B", birth_time=None, birth_date=day.isoformat(), moon_sign=first)["id"]
    _written(api, mine, other)
    assert api.patch(f"/v1/profiles/{other}", headers=h, json={"moon_sign": second}).json()["moon_sign"] == second
    assert _count(api, MatchSummary) == 0 and _count(api, DailyHoroscope) == 0


def test_deleting_a_person_removes_what_was_about_them_and_nothing_else(api):
    h = login(api)
    mine, other = make(api, h)["id"], make(api, h, label="Asha", relation="spouse")["id"]
    _written(api, mine, other)
    assert api.delete(f"/v1/profiles/{other}", headers=h).status_code == 204
    assert {m: _count(api, m) for m in ABOUT_A_PERSON} == {m: 0 for m in ABOUT_A_PERSON}
    assert _count(api, BirthProfile) == 1
    # A report about a reply is kept without its chat; the one free decision answer is the account's, not the person's.
    assert _count(api, ChatReport) == 1 and _count(api, DecisionAnswer) == 1
    with api.session_factory() as db:
        assert db.scalar(select(ChatReport)).conversation_id is None
    assert api.get("/v1/me/export", headers=h).status_code == 200
