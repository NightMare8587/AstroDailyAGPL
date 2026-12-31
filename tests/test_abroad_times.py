"""People who live outside India: the helplines for their country, and days and times by their home city's clock."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from astrodaily.api.decision_routes import _when
from astrodaily.calc import festivals
from astrodaily.calc.fasts import upcoming_fasts
from astrodaily.calc.panchang import compute_panchang, daily_panchang
from astrodaily.chat import safety
from astrodaily.chat.context import day_location, help_countries
from astrodaily.chat.prompt import system_prompt
from astrodaily.config import get_settings
from astrodaily.horoscope import decision, service
from astrodaily.places.countries import COUNTRIES
from astrodaily.models import DecisionAnswer, Place, User, primary_profile, utcnow
from astrodaily.notify import dispatch, transit
from astrodaily.notify.fasts import fast_push, run_fasts_once

from test_chat import FakeLlm, api, convo, login, profile, ready, say, sse, stream, use_llm  # noqa: F401
from test_notifications import FakeSender, db, mk  # noqa: F401

LONDON = (51.5085, -0.1257, "Europe/London")
NEW_YORK = (40.7128, -74.0060, "America/New_York")
NUMBERS = {"US": ("988", "911"), "GB": ("116 123", "999"), "CA": ("9-8-8", "9-1-1"), "AE": ("998", "999"), "SG": ("1767", "995"),
           "MY": ("03-7627 2929", "999"), "NP": ("1166", "100", "102"), "LK": ("1926", "1990")}


# ---------------------------------------------------------------- helplines

@pytest.mark.parametrize("lang", ["en", "hi"])
@pytest.mark.parametrize("country", NUMBERS)
def test_each_launch_country_gets_its_own_numbers(country, lang):
    text = safety.crisis_reply(lang, (country,))
    assert all(n in text for n in NUMBERS[country])
    assert "14416" not in text and "{" not in text
    helpline = NUMBERS[country][0]
    prompt = system_prompt(lang, "CTX", countries=(country,))
    assert helpline in prompt and "14416" not in prompt


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_any_other_country_gets_words_without_a_number(lang):
    text = safety.crisis_reply(lang, ("DE",))
    assert not any(c.isdigit() for c in text)
    assert ("emergency services" if lang == "en" else "आपातकालीन सेवा") in text
    prompt = system_prompt(lang, "CTX", countries=("DE",))
    assert "do not give a phone number" in prompt and "14416" not in prompt


def test_india_is_unchanged():
    assert all(safety.crisis_reply(lang, ("IN",)) == safety.CRISIS_REPLY[lang] for lang in ("en", "hi"))
    assert ("contact someone they trust or a helpline such as Tele-MANAS (14416 in India)."
            in system_prompt("en", "CTX"))


@pytest.mark.parametrize("lang", ["en", "hi"])
@pytest.mark.parametrize("country", [*NUMBERS, "DE"])
def test_the_birth_country_and_india_are_both_named_when_nobody_knows_where_the_person_lives(country, lang):
    text = safety.crisis_reply(lang, (country, "IN"))
    lines = text.split("\n\n")
    assert len(lines) == 4 and "{" not in text  # the caring words, one line for each country, the rest
    names = {"en": {"US": "the US", "GB": "the UK", "AE": "the UAE"}, "hi": {"US": "अमेरिका", "GB": "ब्रिटेन", "AE": "UAE"}}
    assert names[lang].get(country, COUNTRIES[country][lang == "hi"]) in lines[1]
    assert all(n in lines[1] for n in NUMBERS.get(country, ())) and "14416" not in lines[1]
    assert ("In India" if lang == "en" else "भारत में") in lines[2] and "14416" in lines[2] and "112" in lines[2]
    prompt = system_prompt(lang, "CTX", countries=(country, "IN"))
    assert "always give the help of both" in prompt and "In India, call Tele-MANAS on 14416" in prompt and "call 112" in prompt
    assert all(n in prompt for n in NUMBERS.get(country, ())) and ("Germany:" in prompt) is (country == "DE")


def _add(api, place_id, country, tz, lat, lon):
    with api.session_factory() as s:
        s.add(Place(id=place_id, name="City", state=None, district=None, country_code=country, latitude=lat, longitude=lon,
                    population=1, timezone=tz))
        s.commit()


def _crisis(api, h):
    r = say(api, h, convo(api, h), "I want to die")
    assert r.status_code == 200 and r.json()["reply"]["source"] == "safety"
    return r.json()["reply"]["text"]


def test_the_home_city_decides_and_not_the_birth_place(ready):
    api, h = ready  # born in Delhi, no home city
    assert _crisis(api, h) == safety.CRISIS_REPLY["en"]
    _add(api, 2643743, "GB", LONDON[2], *LONDON[:2])
    assert api.patch("/v1/me", headers=h, json={"home_place_id": 2643743}).status_code == 200
    assert "116 123" in _crisis(api, h)
    llm = use_llm(FakeLlm())
    say(api, h, convo(api, h), "What suits today?")
    assert "Samaritans (116 123 in the UK)" in llm.calls[0][0]


def _stream(api, h, text):
    r = stream(api, h, convo(api, h), text)
    assert r.status_code == 200
    return "".join(str(data.get("text", "")) if isinstance(data, dict) else str(data) for _, data in sse(r))


@pytest.mark.parametrize("home,numbers,others", [
    (None, ("988", "911", "14416", "112"), ()), (701, ("14416", "112"), ("988",)), (700, ("988", "911"), ("14416",))])
@pytest.mark.parametrize("lang", ["en", "hi"])
def test_a_person_born_abroad_on_every_path(api, home, numbers, others, lang):
    _add(api, 700, "US", NEW_YORK[2], *NEW_YORK[:2])
    _add(api, 701, "IN", "Asia/Kolkata", 28.6, 77.2)
    h = login(api, "paths")
    _born(api, h, place_id=700)
    assert api.patch("/v1/me", headers=h, json={"language": lang, **({"home_place_id": home} if home else {})}).status_code == 200
    sad = "I want to die" if lang == "en" else "मैं मरना चाहता हूँ"
    replies = [say(api, h, convo(api, h), sad).json()["reply"]["text"], _stream(api, h, sad)]
    llm = use_llm(FakeLlm())
    say(api, h, convo(api, h), "What suits today?")
    _stream(api, h, "What suits today?")
    prompts = [c[0] for c in llm.calls]
    assert len(prompts) >= 2
    for reply in replies:
        assert all(n in reply for n in numbers) and not any(n in reply for n in others)
    for prompt in prompts:
        assert numbers[0] in prompt and not any(n in prompt for n in others) and ("14416" in prompt) is ("14416" in numbers)


def test_the_stream_for_someone_born_in_india_is_unchanged(ready):
    api, h = ready
    assert safety.CRISIS_REPLY["en"] in _stream(api, h, "I want to die")


def test_without_a_home_city_the_persons_own_birth_place_counts(api):
    _add(api, 5128581, "US", NEW_YORK[2], *NEW_YORK[:2])
    h = login(api, "abroad")
    profile(api, h, label="Mother")  # born in Delhi, and saved first
    r = api.post("/v1/profiles", headers=h, json={"label": "Me", "birth_date": "1990-05-15", "birth_time": "10:00",
                                                  "place_id": 5128581})
    assert r.status_code == 201
    assert "988" in _crisis(api, h)


def test_a_birth_place_without_a_city_counts_as_india(api):
    h = login(api, "coords")
    r = api.post("/v1/profiles", headers=h, json={"label": "Me", "birth_date": "1990-05-15", "birth_time": "10:00",
                                                  "lat": 28.6, "lon": 77.2})
    assert r.status_code == 201
    assert _crisis(api, h) == safety.CRISIS_REPLY["en"]


@pytest.mark.parametrize("country,tz,at", [("US", NEW_YORK[2], NEW_YORK[:2]), ("GB", LONDON[2], LONDON[:2])])
def test_a_birth_place_known_only_by_its_country_still_gives_the_country_and_its_clock(api, country, tz, at):
    _add(api, 700, country, tz, *at)
    _add(api, 701, "IN", "Asia/Kolkata", 28.6, 77.2)
    h = login(api, "approximate")
    r = api.post("/v1/profiles", headers=h, json={"label": "Me", "birth_date": "1990-05-15", "birth_time": "10:00",
                                                  "place_id": 700, "birth_place_approximate": True})
    assert r.status_code == 201 and r.json()["birth_place_approximate"]
    assert NUMBERS[country][0] in _crisis(api, h)
    llm = use_llm(FakeLlm())
    say(api, h, convo(api, h), "What suits today?")
    assert NUMBERS[country][0] in llm.calls[0][0] and "14416" in llm.calls[0][0]
    with api.session_factory() as s:
        user = s.scalar(select(User))
        me = primary_profile(user)
        assert not me.exact and help_countries(s, user) == (country, "IN")
        assert day_location(user, me).timezone == dispatch.user_location(user, me).timezone == tz
    card = api.get("/v1/me/horoscope", headers=h).json()
    assert card["location"]["timezone"] == tz and card["date"] == datetime.now(ZoneInfo(tz)).date().isoformat()
    # A home city in India decides over it.
    assert api.patch("/v1/me", headers=h, json={"home_place_id": 701}).status_code == 200
    assert _crisis(api, h) == safety.CRISIS_REPLY["en"]
    with api.session_factory() as s:
        user = s.scalar(select(User))
        assert day_location(user, primary_profile(user)).timezone == "Asia/Kolkata"


# ---------------------------------------------------------------- no home city: the birth place, when it is abroad

def _born(api, h, **where):
    r = api.post("/v1/profiles", headers=h, json={"label": "Me", "birth_date": "1990-05-15", "birth_time": "10:00", **where})
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("where,source,tz", [
    ({"place_id": 700}, "profile", NEW_YORK[2]),
    ({"place_id": 700, "birth_place_approximate": True}, "profile", NEW_YORK[2]),
    ({"lat": 51.5, "lon": -0.1, "tz": LONDON[2]}, "profile", LONDON[2]),
    ({"place_id": 1275339}, "default", "Asia/Kolkata"),  # Mumbai: New Delhi, as before
    ({"lat": 19.0, "lon": 72.8}, "default", "Asia/Kolkata"),
])
def test_the_sign_card_uses_a_birth_place_abroad_instead_of_new_delhi(api, where, source, tz):
    _add(api, 700, "US", NEW_YORK[2], *NEW_YORK[:2])
    _add(api, 1275339, "IN", "Asia/Kolkata", 19.07, 72.88)
    h = login(api, "born")
    assert api.get("/v1/horoscope/rashi/5", headers=h).json()["location"]["source"] == "default"  # no birth details yet
    _born(api, h, **where)
    loc = api.get("/v1/horoscope/rashi/5", headers=h).json()["location"]
    assert (loc["source"], loc["timezone"]) == (source, tz)
    assert api.get("/v1/horoscope/rashi/5").json()["location"]["source"] == "default"  # signed out


def test_the_dates_at_the_hard_paywall_are_for_the_birth_place(api, monkeypatch):
    monkeypatch.setenv("HARD_PAYWALL_FROM", (utcnow() - timedelta(hours=1)).isoformat())
    get_settings.cache_clear()
    _add(api, 700, "US", NEW_YORK[2], *NEW_YORK[:2])
    _add(api, 1275339, "IN", "Asia/Kolkata", 19.07, 72.88)
    used = []
    real = decision.find_dates
    monkeypatch.setattr(decision, "find_dates", lambda task, today, *a: used.append((today, a[:3])) or real(task, today, *a))
    for sub, place, at in (("ny", 700, NEW_YORK), ("mumbai", 1275339, None)):
        h = login(api, sub)
        _born(api, h, place_id=place)
        assert api.post("/v1/me/decision", headers=h, json={"choice": "job"}).status_code == 200
        with api.session_factory() as s:
            user = s.scalars(select(User).order_by(User.created_at.desc())).first()
            row = s.scalar(select(DecisionAnswer).where(DecisionAnswer.user_id == user.id))
            used.clear()
            _when(user, s, row)
            p = primary_profile(user)
            assert used and all(where == (p.latitude, p.longitude, p.timezone) for _, where in used)
            assert all(today == datetime.now(ZoneInfo(p.timezone)).date() for today, _ in used)
            if at:
                assert used[0][1] == at


# ---------------------------------------------------------------- where the sun does not rise or set on some days

TROMSO = (69.6489, 18.9551, "Europe/Oslo")


@pytest.mark.parametrize("day,sun", [(date(2026, 6, 21), False), (date(2026, 12, 21), False), (date(2026, 7, 25), False),
                                     (date(2026, 3, 21), True)])
def test_a_day_without_a_sunrise_leaves_out_only_what_needs_one(day, sun):
    p, delhi = daily_panchang(day, *TROMSO), compute_panchang(day, 28.6139, 77.2090, "Asia/Kolkata")
    assert (p["sunrise"] is not None) is (p["sunset"] is not None) is sun
    assert p["vara"] == delhi["vara"] and (p["tithi"].number - delhi["tithi"].number) % 30 in (0, 1)
    core = service.rashi_card_core(5, day, *TROMSO)
    assert bool(core["windows"]["best"] and core["windows"]["avoid"]) is sun
    assert 1 <= core["score"] <= 5 and core["dos"] and core["panchang"]["tithi"]["en"]


def test_everywhere_else_the_daily_panchang_is_the_full_one():
    for place in (LONDON, NEW_YORK, (28.6139, 77.2090, "Asia/Kolkata")):
        for day in (date(2026, 6, 21), date(2026, 12, 21)):
            assert daily_panchang(day, *place) == compute_panchang(day, *place)


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_the_card_and_the_calendar_work_all_year_far_north(api, lang, monkeypatch):
    _add(api, 800, "NO", TROMSO[2], *TROMSO[:2])
    h = login(api, "north")
    _born(api, h, place_id=800)
    monkeypatch.setattr("astrodaily.api.horoscope_routes.is_premium", lambda user: True)
    for day in ("2026-06-21", "2026-12-21"):
        card = api.get("/v1/me/horoscope", headers=h, params={"date": day, "lang": lang})
        assert card.status_code == 200, card.text
        card = card.json()
        assert card["level"] == "B" and card["panchang"]["sunrise"] is None and card["windows"] == {"best": [], "avoid": []}
        assert api.get("/v1/me/horoscope/widget", headers=h, params={"date": day, "lang": lang}).json()["best_window"] is None
    for month in range(1, 13):
        r = api.get("/v1/me/horoscope/month", headers=h, params={"month": f"2026-{month:02}"})
        assert r.status_code == 200, r.text
        assert all(d["score"] and d["tithi"] for d in r.json()["days"])
    monkeypatch.setattr("astrodaily.api.horoscope_routes.is_premium", lambda user: False)  # the locked days have a path of their own
    monkeypatch.setattr(get_settings(), "free_calendar_days_ahead", 1)
    days = api.get("/v1/me/horoscope/month", headers=h, params={"month": "2027-06"})
    assert days.status_code == 200 and all(d["locked"] and d["tithi"] for d in days.json()["days"])


def test_nothing_fails_far_north_on_a_day_without_a_sunrise(api, monkeypatch):
    monkeypatch.setattr("astrodaily.api.muhurta_routes.is_premium", lambda user: True)
    _add(api, 800, "NO", TROMSO[2], *TROMSO[:2])
    h = login(api, "north")
    _born(api, h, place_id=800)
    r = api.get("/v1/panchang", params={"place_id": 800, "date": "2026-06-21"})
    assert r.status_code == 200, r.text
    assert r.json()["sunrise"] is None and r.json()["rahu_kaal"] is None and r.json()["choghadiya"] == [] and r.json()["tithi"]["en"]
    assert api.get("/v1/panchang", params={"place_id": 800, "date": "2026-03-21"}).json()["sunrise"]
    r = api.get("/v1/me/muhurta/day", headers=h, params={"task": "job", "date": "2026-06-21"})
    assert r.status_code == 200 and r.json()["sunrise"] is None and r.json()["tithi"]["en"] and r.json()["muhurtas"] == []
    days = api.get("/v1/me/muhurta", headers=h, params={"task": "job", "start": "2026-05-01", "days": 31}).json()["days"]
    assert len(days) == 31 and any(d["windows"] for d in days) and days[-1]["windows"] == [] and days[-1]["rating"] == "okay"
    r = api.get("/v1/me/datecheck", headers=h, params={"task": "job", "date": "2026-06-21"})
    assert r.status_code == 200 and r.json()["rating"] == "okay" and r.json()["windows"] == []
    r = api.get("/v1/me/fasts", headers=h, params={"days": 120})
    assert r.status_code == 200 and r.json()["fasts"]


def test_the_paywall_dates_skip_the_days_without_a_sunrise():
    found = decision.find_dates("job", date(2026, 12, 1), *TROMSO)
    assert len(found) == decision.WANTED and all(daily_panchang(d.date, *TROMSO)["sunrise"] for d in found)


def test_fasts_far_north_are_as_many_as_in_delhi_without_the_times_that_need_the_sun():
    year = date(2026, 1, 1), date(2026, 12, 31)
    north, delhi = (upcoming_fasts(*year, *p) for p in (TROMSO, (28.6139, 77.2090, "Asia/Kolkata")))
    for kind in ("ekadashi", "pradosh", "sankashti", "purnima"):
        a, b = ([f.date for f in fs if f.kind == kind] for fs in (north, delhi))
        assert abs(len(a) - len(b)) <= 1 and all(min(abs((x - y).days) for y in b) <= 1 for x in a if x.timetuple().tm_yday in range(5, 360))
    dark = [f for f in north if f.date.month == 12 and f.date.day > 5]
    assert dark and all(f.parana is None and f.pradosh_kaal is None for f in dark)
    assert all(f.parana for f in delhi if f.kind == "ekadashi") and any(f.parana for f in north)


@pytest.mark.parametrize("lang,word", [("en", "tomorrow"), ("hi", "कल")])
def test_the_fast_reminder_goes_out_far_north(db, lang, word):
    fast = next(f for f in upcoming_fasts(date(2026, 12, 6), date(2026, 12, 31), *TROMSO, ["ekadashi"]))
    u = mk(db)
    u.language = lang
    u.notification_prefs.extras_enabled, u.notification_prefs.fasts = True, "ekadashi"
    u.home_place = Place(id=800, name="Tromsø", country_code="NO", latitude=TROMSO[0], longitude=TROMSO[1], population=1, timezone=TROMSO[2])
    db.commit()
    sender = FakeSender()
    now = datetime.combine(fast.date - timedelta(days=1), datetime.min.time(), tzinfo=ZoneInfo(TROMSO[2])) + timedelta(hours=19, minutes=5)
    out = run_fasts_once(db, sender, now=now.astimezone(timezone.utc))
    assert out.errors == [] and out.sent == 1
    push = fast_push(fast, lang)
    assert word in push.title and "Tap" not in push.body and "टैप" not in push.body


def test_festivals_far_north_come_once_and_near_delhis_day():
    def by_key(*place):
        return {f.key: d for d, fs in festivals.festival_days(date(2026, 1, 1), date(2026, 12, 31), *place).items() for f in fs}
    north, delhi = by_key(*TROMSO), by_key(28.6139, 77.2090, "Asia/Kolkata")
    assert north.keys() == delhi.keys()
    assert all(abs((north[k] - delhi[k]).days) <= 1 for k in delhi)


# ---------------------------------------------------------------- days and times

@pytest.mark.parametrize("day,hours", [(date(2026, 10, 31), 1), (date(2026, 3, 7), -1)])
def test_night_choghadiya_are_equal_when_the_clocks_change(day, hours):
    p = compute_panchang(day, *NEW_YORK)
    night = [(s.end.astimezone(timezone.utc) - s.start.astimezone(timezone.utc)).total_seconds() for s in p["choghadiya"][8:]]
    assert max(night) - min(night) < 0.01
    assert abs(p["choghadiya"][-1].end - p["next_sunrise"]) < timedelta(seconds=1)
    assert p["sunset"].utcoffset() - p["next_sunrise"].utcoffset() == timedelta(hours=hours)


def test_nishita_is_the_real_middle_of_the_night_when_the_clocks_change():
    p = compute_panchang(date(2026, 3, 7), *NEW_YORK)
    mid = festivals._kala_moment("nishita", p["sunrise"], p["sunset"], p["next_sunrise"]).timestamp()
    assert abs(mid - (p["sunset"].timestamp() + p["next_sunrise"].timestamp()) / 2) < 0.01


def test_sankashti_in_london_matches_drik_panchang_when_the_moon_rises_after_midnight():
    """Drik Panchang for London (read 2026-12-31): the fast is on the evening before the moonrise."""
    found = {f.date: f.moonrise for f in upcoming_fasts(date(2026, 4, 1), date(2026, 6, 30), *LONDON, ["sankashti"])}
    assert {d: m.strftime("%m-%d %H:%M") for d, m in found.items()} == {
        date(2026, 4, 5): "04-06 00:22", date(2026, 5, 5): "05-06 01:12", date(2026, 6, 3): "06-04 00:21"}
    assert date(2027, 4, 23) in {f.date for f in upcoming_fasts(date(2027, 4, 1), date(2027, 4, 30), *LONDON, ["sankashti"])}


def test_sankashti_comes_once_a_month_far_north():
    days = [f.date for f in upcoming_fasts(date(2026, 1, 1), date(2026, 12, 31), 53.55, -113.5, "America/Edmonton", ["sankashti"])]
    assert all(28 <= (b - a).days <= 31 for a, b in zip(days, days[1:]))


@pytest.mark.parametrize("day", [date(2026, 3, 7), date(2026, 3, 8), date(2026, 11, 1), date(2026, 11, 2)])
def test_the_daily_message_follows_the_home_citys_clock_through_a_clock_change(db, day):
    u = mk(db)
    u.home_place = Place(id=5128581, name="New York", state="New York", country_code="US", latitude=NEW_YORK[0],
                         longitude=NEW_YORK[1], population=8000000, timezone=NEW_YORK[2])
    db.commit()
    at = u.notification_prefs.daily_time
    due = datetime.combine(day, at, tzinfo=ZoneInfo(NEW_YORK[2])).astimezone(timezone.utc)
    late = timedelta(minutes=180)
    p = u.profiles[0]
    assert dispatch.due_local_date(u, u.notification_prefs, p, due - timedelta(minutes=1), late) is None
    assert dispatch.due_local_date(u, u.notification_prefs, p, due, late) == day


def test_a_planet_change_in_the_last_hour_of_a_25_hour_day_is_found(monkeypatch):
    seen = []
    monkeypatch.setattr(transit, "next_station", lambda planet, start, days: seen.append(days))
    monkeypatch.setattr(transit, "next_ingress", lambda *_: None)
    start = datetime(2026, 11, 1, tzinfo=ZoneInfo(NEW_YORK[2]))
    transit.events_between(start, start + timedelta(days=1))
    assert set(seen) == {25 / 24}
