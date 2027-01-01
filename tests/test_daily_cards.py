"""The "For today" cards: the rules (calc/daily_rules.py) and where they are served."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from astrodaily.calc import daily_rules, ephem, zodiac
from astrodaily.calc.panchang import _tithi_index, daily_panchang
from astrodaily.config import get_settings
from astrodaily.horoscope import service
from astrodaily.models import Subscription, User
from test_daily_text import api, login, profile  # noqa: F401
from test_widget_token import wtoken

DELHI = (28.6139, 77.2090, "Asia/Kolkata")
ORDER = ["colour", "good_time", "food", "travel", "hair"]

# The approved table (its good times are now the app's own, tested below), with the two later corrections (urad dal on Chaturdashi, more days without a haircut): day, colour, food to skip, direction, hair (None = no card).
TABLE = """
2026-12-31|yellow|coconut|south|Not today
2027-01-01|white|bottle gourd (lauki)|west|
2027-01-02|dark blue|water spinach (kalmi)|east|Not today
2027-01-03|orange|sem beans|west|Not today
2027-01-04|white|Malabar spinach (poi)|east|
2027-01-05|red|brinjal|north|Not today
2027-01-06|green|urad dal|north|
2027-01-07|yellow|sesame oil|south|Not today
2027-01-08|white|pumpkin or petha|west|Good day
2027-01-09|dark blue|small brinjal|east|Not today
2027-01-10|orange|parwal|west|Not today
2027-01-11|white|parwal|east|
2027-01-12|red|radish|north|Not today
2027-01-13|green|bael|north|Good day
""".split("\n")[1:-1]


def cards_for(day, place=DELHI, sign=None):
    """By kind; of the good times, the last."""
    return {c["kind"]: c for c in service.daily_cards(day, *place, sign)}


@pytest.mark.parametrize("row", TABLE, ids=[r.split("|")[0] for r in TABLE])
def test_the_approved_table_for_delhi(row):
    iso, colour, food, direction, hair = row.split("|")
    cards = cards_for(date.fromisoformat(iso))
    assert list(cards) == [k for k in ORDER if k != "hair" or hair]
    assert cards["colour"]["title"]["en"] == f"Wear {colour}"
    assert cards["food"]["title"]["en"] == f"Skip {food}"
    assert cards["travel"]["title"]["en"] == f"Avoid going {direction}"
    assert cards.get("hair", {}).get("value", {}).get("en", "") == hair


PLACES = [
    DELHI, (13.08, 80.27, "Asia/Kolkata"), (34.08, 74.80, "Asia/Kolkata"), (51.51, -0.13, "Europe/London"),
    (-33.87, 151.21, "Australia/Sydney"), (69.65, 18.96, "Europe/Oslo"),
]


@pytest.mark.parametrize("place", PLACES, ids=[p[2] + str(int(p[0])) for p in PLACES])
def test_the_good_times_are_the_cards_own_on_every_day_of_2027(place):
    """"Best time today" and the "Your day" widget pick from the horoscope card's windows; the "For today" cards must
    offer exactly those, and none may run into Rahu Kaal."""
    shown = 0
    for n in range(365):
        day = date(2027, 1, 1) + timedelta(n)
        card = service.rashi_card_core(5, day, *place)
        best = sorted((w["start"], w["end"]) for w in card["windows"]["best"])
        cards = [c for c in service.daily_cards(day, *place, 5) if c["kind"] == "good_time"]
        assert [(c["start"], c["end"]) for c in cards] == [(f"{a:%H:%M}", f"{b:%H:%M}") for a, b in best], day
        rahu = daily_panchang(day, *place)["rahu_kaal"]
        for a, b in best:
            a, b = a.astimezone(timezone.utc), b.astimezone(timezone.utc)
            assert b <= rahu.start.astimezone(timezone.utc) or a >= rahu.end.astimezone(timezone.utc), day
        shown += bool(best)
    assert shown > 100


def test_the_widget_is_sent_the_same_windows(api, fixed_today):
    h = login(api)
    profile(api, h)
    best = api.get("/v1/me/horoscope", headers=h).json()["windows"]["best"]
    w = api.get("/v1/widget/card", headers={"Authorization": f"Bearer {wtoken(api, h)}"}).json()
    assert w["best_windows"] == best and w["best_window"] == best[0]
    mine = api.get("/v1/me/horoscope/daily-cards", headers=h).json()["days"][1]["cards"]
    assert sorted(c["start"] for c in mine if c["kind"] == "good_time") == sorted(x["start"][11:16] for x in best)


def test_no_good_time_without_a_sunrise():
    place = (69.65, 18.96, "Europe/Oslo")
    day = date(2027, 6, 21)  # the Sun does not set
    cards = cards_for(day, place)
    assert "good_time" not in cards and {"colour", "food", "travel"} <= set(cards)


def test_the_tithi_is_the_one_at_sunrise():
    lat, lon, tz = DELHI
    changed = 0
    for n in range(40):
        day = date(2027, 1, 1) + timedelta(n)
        p = daily_panchang(day, *DELHI)
        at_sunrise = _tithi_index(ephem.datetime_to_jd(p["sunrise"])) + 1
        assert daily_rules.day_facts(p, lat, lon, [])["tithi"] == at_sunrise
        assert daily_rules._tithi_at_sunrise(day, lat, lon, ZoneInfo(tz)) == at_sunrise
        evening = datetime(day.year, day.month, day.day, 23, tzinfo=ZoneInfo(tz))
        changed += _tithi_index(ephem.datetime_to_jd(evening)) + 1 != at_sunrise
    assert changed > 10  # so the test means something: by night the tithi has often moved on


def facts(day, tithi, next_hair=None):
    weekday = (day.weekday() + 1) % 7
    return {"day": day, "weekday": weekday, "tithi": tithi, "good": [], "rahu": None, "next_hair": next_hair,
            "hair_ok": weekday in daily_rules.HAIR_GOOD_DAYS and tithi not in daily_rules.HAIR_SKIP_TITHIS}


def kinds(f):
    return [c["kind"] for c in daily_rules.cards(f)]


def test_the_food_of_chaturdashi_amavasya_and_purnima():
    food = lambda tithi: daily_rules.cards(facts(date(2027, 1, 6), tithi))[1]["title"]
    for tithi in (14, 29):
        assert food(tithi) == {"en": "Skip urad dal", "hi": "उड़द दाल न खाएँ"}
    for tithi in (15, 30):
        assert food(tithi)["en"] == "Skip sesame oil"


def test_the_hair_exceptions():
    wed, fri, mon = date(2027, 1, 6), date(2027, 1, 8), date(2027, 1, 4)
    skipped = {4, 9, 11, 14, 15, 19, 24, 26, 29, 30}  # Chaturthi, Navami, Ekadashi, Chaturdashi, Purnima, Amavasya
    for tithi in range(1, 31):
        for day in (wed, fri):
            assert ("hair" in kinds(facts(day, tithi))) == (tithi not in skipped), tithi
        assert "hair" not in kinds(facts(mon, tithi))


def test_not_today_names_the_next_good_day_by_the_same_rule():
    note = lambda iso: cards_for(date.fromisoformat(iso))["hair"]["note"]
    # Fri 1 Jan is Navami and Wed 6 Jan Chaturdashi, so these all wait for Fri 8 Jan
    assert note("2026-12-31") == {"en": "Friday next week is a good day for it",
                                  "hi": "अगले हफ़्ते का शुक्रवार इसके लिए अच्छा है"}
    for iso in ("2027-01-02", "2027-01-03", "2027-01-05", "2027-01-07"):
        assert note(iso)["en"] == "Friday is a good day for it", iso
    thu = date(2026, 12, 31)
    far = daily_rules.cards(facts(thu, 8, next_hair=thu + timedelta(days=13)))[-1]["note"]
    assert far == {"en": "Wednesday, 13 January is a good day for it", "hi": "बुधवार, 13 जनवरी इसके लिए अच्छा दिन है"}


@pytest.mark.parametrize("place", [DELHI, PLACES[-1]], ids=["delhi", "tromso"])
def test_there_is_a_next_good_day_from_every_day_of_2027(place):
    lat, lon, tz = place
    waits = []
    for n in range(365):
        day = date(2027, 1, 1) + timedelta(n)
        nxt = daily_rules._next_hair_day(day, lat, lon, ZoneInfo(tz))
        assert nxt is not None, day
        waits.append((nxt - day).days)
    assert max(waits) <= 14  # well inside the three weeks that are searched


def test_the_moon_sign_line_only_when_it_adds_something():
    thu, mon, sat = date(2026, 12, 31), date(2027, 1, 4), date(2027, 1, 2)
    note = lambda day, sign: cards_for(day, sign=sign)["colour"]["note"]
    assert note(thu, None)["en"] == "Gold works too"
    assert note(thu, 4) == {"en": "White suits your Cancer Moon too", "hi": "आपकी कर्क चंद्र राशि पर सफ़ेद भी अच्छा है"}
    assert note(thu, 9)["en"] == "Gold works too"             # Sagittarius is yellow, the day's own
    assert note(mon, 2)["en"] == "Cream or silver works too"  # white already
    assert note(sat, 11)["en"] == "Black works too"           # blue is the day's blue
    assert cards_for(thu, sign=4)["colour"]["swatch"] == "yellow"


def test_every_card_has_both_languages():
    seen = set()
    for n in range(60):
        for sign in (None, n % 12 + 1):
            for c in service.daily_cards(date(2027, 1, 1) + timedelta(n), *DELHI, sign):
                seen.add(c["kind"])
                for field in ("title", "note", "value"):
                    assert c[field]["en"] and c[field]["en"].isascii() or "–" in c[field]["en"], c
                    if not (c["kind"] == "good_time" and field == "value"):
                        assert any("\u0900" <= ch <= "\u097f" for ch in c[field]["hi"]), c
    assert seen == set(ORDER)
    assert len(daily_rules.FOODS) == 15 and len(daily_rules.SIGN_COLOURS) == len(zodiac.SIGNS)


# ---------------------------------------------------------------- served

def test_the_rashi_card_carries_them_and_nothing_old_changed(api):
    body = api.get("/v1/horoscope/rashi/4", params={"date": "2026-12-31"}).json()
    assert list(dict.fromkeys(c["kind"] for c in body["daily_cards"])) == ORDER
    assert body["daily_cards"][0]["note"]["en"] == "White suits your Cancer Moon too"
    assert set(body) == {
        "date", "subject", "level", "location", "score", "areas", "dos", "donts", "theme", "coming_up", "windows",
        "windows_locked", "why", "panchang", "requested_language", "text_language", "translated", "disclaimer",
        "generated_by", "engine_version", "ruleset_version", "scoring_version", "daily_cards", "for_you", "rahu_kaal", "times_over", "tomorrow"}
    assert "daily" not in body


def test_the_city_decides(api):
    get = lambda **q: api.get("/v1/horoscope/rashi/4", params={"date": "2026-12-31", **q}).json()["daily_cards"][1]
    assert get()["value"] != get(lat=13.08, lon=80.27, tz="Asia/Kolkata")["value"]


def test_a_failure_in_the_cards_leaves_the_horoscope_and_is_not_remembered(api, monkeypatch):
    service.rashi_card_core.cache_clear()
    service.day_facts.cache_clear()
    get = lambda: api.get("/v1/horoscope/rashi/4", params={"date": "2027-03-03"})
    with monkeypatch.context() as broken:
        broken.setattr(daily_rules, "day_facts", lambda *a: 1 / 0)
        r = get()
        assert r.status_code == 200 and r.json()["daily_cards"] == [] and r.json()["score"]
    assert [c["kind"] for c in get().json()["daily_cards"]][0] == "colour"  # no restart needed


def test_the_day_is_worked_out_once_for_every_sign(api, monkeypatch):
    service.rashi_card_core.cache_clear()
    service.day_facts.cache_clear()
    calls = []
    real = daily_rules.day_facts
    monkeypatch.setattr(daily_rules, "day_facts", lambda *a: calls.append(1) or real(*a))
    for sign in range(1, 13):
        assert api.get(f"/v1/horoscope/rashi/{sign}", params={"date": "2027-03-04"}).json()["daily_cards"]
    assert len(calls) == 1


@pytest.fixture
def fixed_today(monkeypatch):
    """One date for every request of a test, also when it runs across midnight in India."""
    day = date(2026, 12, 31)
    monkeypatch.setattr(service, "today_in", lambda tz: day)
    return day


def test_the_days_ahead_for_the_app_and_the_widget(api, fixed_today):
    h = login(api)
    profile(api, h)
    r = api.get("/v1/me/horoscope/daily-cards", headers=h)
    assert r.status_code == 200, r.text
    days = r.json()["days"]
    first = fixed_today - timedelta(days=1)
    assert [date.fromisoformat(d["date"]) for d in days] == [first + timedelta(n) for n in range(8)]
    assert all(d["cards"][0]["kind"] == "colour" for d in days)
    today = api.get("/v1/me/horoscope", headers=h).json()["daily_cards"]
    assert days[1]["cards"] == today
    w = api.get("/v1/widget/daily", headers={"Authorization": f"Bearer {wtoken(api, h)}"})
    assert w.status_code == 200 and w.json() == r.json()


def test_the_days_need_the_same_things_as_the_other_widgets(api):
    assert api.get("/v1/me/horoscope/daily-cards").status_code == 401
    assert api.get("/v1/widget/daily").status_code == 401
    assert api.get("/v1/me/horoscope/daily-cards", headers=login(api, "nocons", consent=False)).status_code == 403
    h = login(api, "noprofile")
    assert api.get("/v1/me/horoscope/daily-cards", headers=h).status_code == 404
    access = h["Authorization"]
    assert api.get("/v1/widget/daily", headers={"Authorization": access}).status_code == 401


def test_a_free_account_gets_no_time_as_before(api, monkeypatch, fixed_today):
    def kinds_everywhere(h):
        card = api.get("/v1/me/horoscope", headers=h).json()
        mine = api.get("/v1/me/horoscope/daily-cards", headers=h).json()["days"]
        widget = api.get("/v1/widget/daily", headers={"Authorization": f"Bearer {wtoken(api, h)}"}).json()["days"]
        lists = [card["daily_cards"]] + [d["cards"] for d in mine + widget]
        return card["windows_locked"], [[c["kind"] for c in cards] for cards in lists]

    h = login(api)
    profile(api, h)
    try:
        with monkeypatch.context() as paid_times:
            paid_times.setenv("DAILY_HOROSCOPE_REQUIRES_PREMIUM", "true")
            get_settings.cache_clear()
            locked, lists = kinds_everywhere(h)
            assert locked is True
            assert all("colour" in kinds and "good_time" not in kinds for kinds in lists)
            # the control: the same account once it pays
            with api.session_factory() as db:
                user = db.scalar(select(User).where(User.email == "alice@example.com"))
                db.add(Subscription(user_id=user.id, product_id="monthly", source="fake",
                                    purchase_token="fake:monthly:paid:daily111",
                                    expires_at=datetime.now(timezone.utc) + timedelta(days=3)))
                db.commit()
            locked, lists = kinds_everywhere(h)
            assert locked is False
            assert all("good_time" in kinds for kinds in lists)
    finally:
        get_settings.cache_clear()
