"""The wording of the messages Dhruv starts: length, answers, both languages, and no wording twice in a row."""
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from astrodaily.calc import zodiac
from astrodaily.chat.safety import breaks_tone_rules
from astrodaily.content import plain
from astrodaily.models import ChatMessage, NotificationLog
from astrodaily.notify import dhruv_texts as T
from astrodaily.notify import extras, fasts, transit, worship
from astrodaily.notify.message import planet_push

from test_notifications import FakeSender, at, db, mk, run  # noqa: F401

LANGS = ("en", "hi")
LONGEST = {"label": "x" * 60, "name": "Padmini Ekadashi", "n": "5", "deity": "Lakshmi", "day": "Wednesday"}


def fillings(kind, i):
    """Every set of facts a wording can get, longest names included."""
    days = [extras.WEEKDAYS[LANGS[i]][n] for n in (2, 3)]
    base = {**LONGEST, "best": days[0], "slow": days[1]}
    planets = [(p[i], plain.PLANET_HINT[k][i]) for k, p in zodiac.PLANET_NAMES.items()]
    signs = [s[i] for s in zodiac.SIGNS]
    sign = max(signs, key=len)
    if kind.startswith(("transit_", "headsup_")):
        for house in T.HOUSE:
            for p, _ in planets:
                yield T.house_line(kind, house, i, planet=p, sign=sign)
    elif kind == "planet":
        for key in T.AREA:
            for p, h in planets:
                yield T.Line(kind, {**base, "area": T.AREA[key][i], "planet": p, "hint": h}, T.AREA_CHIPS[key][i])
    else:
        for mood in T.MOOD.values():
            for p, h in planets:
                yield T.Line(kind, {**base, "mood": mood[i], "planet": p, "hint": h, "sign": sign})


@pytest.mark.parametrize("kind", sorted(set(T.TEXTS) - {"worship"}))
@pytest.mark.parametrize("lang", LANGS)
def test_every_wording_is_short_ends_in_a_question_and_has_answers(kind, lang):
    variants = T.TEXTS[kind][lang]
    assert len(variants) >= 3 and len(variants) == len(T.TEXTS[kind]["en"])
    for line in fillings(kind, LANGS.index(lang)):
        for n in range(len(variants)):
            text, chips, name = T.write(line, lang, None, n)
            assert name == f"{kind}:{n}" and len(name) <= 24
            assert len(text) <= T.MAX_TEXT, (len(text), text)
            assert text.endswith("?") and "{" not in text and text.count("?") == 1, text
            assert 2 <= len(chips) <= 3 and len(set(chips)) == len(chips), chips
            assert all(c and len(c) <= T.MAX_CHIP and "{" not in c for c in chips), chips
            assert not breaks_tone_rules(" ".join([text, *chips]))
            assert not re.search(r"miss(ed)? you|premium|guarantee|याद आ रही|प्रीमियम", text, re.IGNORECASE)
            assert bool(re.search(r"[ऀ-ॿ]", text)) is (lang == "hi")


def test_wordings_rotate_and_a_new_person_starts_anywhere():
    line = T.Line("birthday")
    last, seen = None, []
    for _ in range(4):
        _, _, last = T.write(line, "en", last, seed=5)
        seen.append(last)
    assert seen == ["birthday:2", "birthday:0", "birthday:1", "birthday:2"]


def test_the_worship_reminder_keeps_its_words():
    text, chips, _ = T.write(worship.worship_push(1, "en").dhruv, "en", None, 7)
    assert text == "It’s Tuesday, traditionally Hanuman’s day. I’m here with the worship reminder you asked for." and chips is None
    assert T.write(worship.worship_push(1, "hi").dhruv, "hi", None, 7)[0].startswith("आज मंगलवार है")


@pytest.mark.parametrize("lang", LANGS)
def test_every_message_that_is_built_finds_its_wording(lang):
    when = datetime(2027, 2, 9, tzinfo=timezone.utc)
    pushes = [transit.transit_push(transit.Event(k, "Saturn", when, 7), 4, lang) for k in ("in", "rx", "dr")]
    pushes += [transit.heads_up_push(transit.Event(k, "Saturn", when, 7), 4, lang) for k in ("in", "rx")]
    pushes += [fasts.fast_push(f, lang) for f in fasts.upcoming_fasts(
        date(2026, 1, 1), date(2026, 1, 31), 28.65, 77.23, "Asia/Kolkata", ["ekadashi", "pradosh", "sankashti", "purnima"])]
    pushes.append(planet_push({"date": date(2025, 11, 5), "score": 3, "areas": [
        {"key": "money", "score": 4, "name": {"en": "Money", "hi": "पैसा"}}]}, lang))
    assert {p.dhruv.type for p in pushes} >= {"transit_in", "transit_rx", "transit_dr", "headsup_in", "headsup_rx", "planet",
                                             "fast_ekadashi", "fast_pradosh", "fast_sankashti", "fast_purnima"}
    for p in pushes:
        assert T.write(p.dhruv, lang, None, 0)[0].endswith("?")


@pytest.mark.parametrize("lang", LANGS)
def test_three_years_of_extras_always_has_a_wording(db, lang):  # noqa: F811
    from astrodaily.content import catalog
    u = mk(db, language=lang)
    types = set()
    for n in range(0, 1100):
        day = date(2025, 5, 1) + timedelta(days=n)
        c = extras.Ctx(u, u.profiles[0], 28.65, 77.23, "Asia/Kolkata", day, lang, 10, catalog.EMPTY, n % 2 == 0)
        plan = extras.plan_for(c)
        if plan is not None:
            types.add(plan.push.dhruv.type)
            text, chips, _ = T.write(plan.push.dhruv, lang, None, n)
            assert len(text) <= T.MAX_TEXT and chips
    assert types >= {"birthday", "period_short", "moon_full", "moon_new", "moon_ekadashi", "moonsign", "askguide", "week",
                     "week_days", "sleep", "evening"}


def test_the_same_person_never_gets_one_wording_twice_in_a_row_even_after_deleting_the_chat(db):  # noqa: F811
    from astrodaily.chat import dhruv
    u = mk(db)
    u.devices[0].dhruv = True
    db.commit()
    names = []
    for day in range(5, 11):
        assert run(db, FakeSender(), at(7, 35, day=day)).sent == 1
        names.append(db.query(NotificationLog.template).order_by(NotificationLog.id.desc()).first()[0])
        if day == 7:
            db.delete(dhruv.conversation(db, u.id))
            db.commit()
    assert all(a != b for a, b in zip(names, names[1:])) and len(set(names)) == 3
    assert all(len(m.chips) >= 2 for m in db.query(ChatMessage).all())
