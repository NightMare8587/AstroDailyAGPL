"""Good days and times for a task. The rules are a draft (docs/muhurta.md); these tests check the engine keeps to them."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from astrodaily.calc import muhurta
from astrodaily.calc.muhurta import TASKS, evaluate_day, evaluate_range
from astrodaily.calc import ephem
from astrodaily.calc.panchang import compute_panchang
from astrodaily.api import muhurta_routes
from astrodaily.models import Place
from test_billing import api, buy, fake_store, paywall  # noqa: F401  (fixtures)
from test_daily_text import login, profile

DELHI = (28.6139, 77.2090, "Asia/Kolkata")


def month(task, first, days=31):
    return evaluate_range(task, first, days, *DELHI)


def reasons(d):
    return " | ".join(r.en for r in d.avoid)


@pytest.mark.parametrize("task", list(TASKS))
def test_windows_are_clean_daylight_stretches_that_keep_the_rules(task):
    for d in month(task, date(2026, 12, 1)):
        pan = compute_panchang(d.date, *DELHI)
        assert len(d.windows) <= 3 and d.windows == sorted(d.windows, key=lambda w: w.start)
        for w in d.windows:
            assert pan["sunrise"] <= w.start < w.end <= pan["sunset"]
            assert w.end - w.start >= timedelta(minutes=30)
            assert w.score == len(w.reasons) and 1 <= w.score <= 4 or w.score == 0
            for k in ("rahu_kaal", "yamaganda", "gulika_kaal"):
                assert w.end <= pan[k].start or w.start >= pan[k].end, (d.date, k)
        if d.rating == "avoid":
            assert not d.windows and d.avoid
        else:
            assert not d.avoid


def test_rating_follows_the_best_window():
    for d in month("business", date(2026, 12, 1)):
        if d.windows:
            best = d.windows[0].score
            assert d.rating == ("best" if best >= 3 else "good" if best == 2 else "okay")


def test_tuesday_and_saturday_are_avoided_for_a_vehicle_and_only_tuesday_for_business():
    for d in month("vehicle", date(2026, 12, 1)):
        if d.date.weekday() in (1, 5):
            assert d.rating == "avoid" and "weekday is avoided" in reasons(d)
    business = month("business", date(2026, 12, 1))
    assert all(d.rating == "avoid" and "weekday is avoided" in reasons(d) for d in business if d.date.weekday() == 1)
    assert any(d.rating != "avoid" for d in business if d.date.weekday() == 5)  # Saturday is not avoided


def test_housewarming_avoids_sunday_and_tuesday_among_the_weekdays():
    days = {d.date: d for d in month("housewarming", date(2027, 1, 18), 14)}
    assert "weekday is avoided" in reasons(days[date(2027, 1, 19)])  # a Tuesday
    assert "weekday is avoided" in reasons(days[date(2027, 1, 24)])  # a Sunday (Drik Panchang: prohibited weekday)
    assert "weekday is avoided" not in reasons(days[date(2027, 1, 23)])  # a Saturday


def test_new_moon_day_is_avoided():
    amavasya = [d for d in month("vehicle", date(2026, 12, 6), 4) if "Amavasya" in reasons(d)]
    assert amavasya and all(d.date == date(2026, 12, 8) for d in amavasya)


def test_rikta_tithis_are_avoided_for_travel_and_business():
    assert any("Rikta" in reasons(d) for d in month("travel", date(2026, 12, 1)))
    assert any("Rikta" in reasons(d) for d in month("business", date(2026, 12, 1)))


def test_chaturmas_rules_out_housewarming_only():
    d = evaluate_day(TASKS["housewarming"], date(2026, 8, 5), *DELHI)  # between Devshayani and Prabodhini Ekadashi
    assert d.rating == "avoid" and "Chaturmas" in reasons(d)
    assert "Chaturmas" not in reasons(evaluate_day(TASKS["housewarming"], date(2026, 12, 3), *DELHI))
    assert "Chaturmas" not in reasons(evaluate_day(TASKS["vehicle"], date(2026, 8, 5), *DELHI))


def test_chaturmas_starts_and_ends_on_the_ekadashis():
    # 2026: Devshayani Ekadashi is 25 July and Prabodhini (Dev Uthani) Ekadashi is 20 November.
    inside = lambda day: "Chaturmas" in reasons(evaluate_day(TASKS["housewarming"], day, *DELHI))
    assert not inside(date(2026, 7, 22)) and inside(date(2026, 7, 28))
    assert inside(date(2026, 11, 18)) and not inside(date(2026, 11, 24))


def test_pitru_paksha_is_avoided_for_travel_and_not_for_housewarming():
    assert "Pitru Paksha" in reasons(evaluate_day(TASKS["travel"], date(2026, 10, 5), *DELHI))
    assert "Pitru Paksha" not in reasons(evaluate_day(TASKS["travel"], date(2026, 10, 14), *DELHI))
    assert "Pitru Paksha" not in reasons(evaluate_day(TASKS["housewarming"], date(2026, 10, 5), *DELHI))


def test_adhika_month_is_avoided_for_a_vehicle():
    assert "adhika" in reasons(evaluate_day(TASKS["vehicle"], date(2026, 5, 27), *DELHI))  # the extra Jyeshtha of 2026
    assert "adhika" not in reasons(evaluate_day(TASKS["vehicle"], date(2026, 7, 2), *DELHI))
    assert "adhika" not in reasons(evaluate_day(TASKS["business"], date(2026, 5, 27), *DELHI))


def test_kharmas_is_avoided_for_housewarming_while_the_sun_is_in_sagittarius():
    assert "Kharmas" in reasons(evaluate_day(TASKS["housewarming"], date(2026, 12, 25), *DELHI))
    assert "Kharmas" not in reasons(evaluate_day(TASKS["housewarming"], date(2027, 1, 22), *DELHI))


def test_combust_planets_use_the_degree_limits():
    assert muhurta._combust(100.0, 108.0, 10.0) and not muhurta._combust(100.0, 111.0, 10.0)
    assert muhurta._combust(358.0, 4.0, 10.0)  # across 0 degrees


def test_a_good_day_names_what_makes_it_good():
    best = [d for d in month("vehicle", date(2026, 12, 1)) if d.rating == "best"]
    assert best
    w = best[0].windows[0]
    assert w.score >= 3 and all(r.en and r.hi for r in w.reasons)
    assert any("favourable" in r.en or "choghadiya" in r.en for r in w.reasons)


def test_vehicle_days_in_december_2026_agree_with_drik_panchang_where_the_rules_overlap():
    # Drik Panchang (New Delhi, read 2026-11-29) shows vehicle buying as available on 3, 4, 6, 13, 14, 23, 30 and 31
    # December. 6 (Swati, named only by Drik) and 13 (late afternoon, after the evening Rikta tithi) fall outside our
    # daytime-only, two-source rules; the other six days are allowed here too.
    ours = {d.date.day for d in month("vehicle", date(2026, 12, 1)) if d.rating != "avoid"}
    assert {3, 4, 14, 23, 30, 31} <= ours
    assert not ours & {1, 5, 7, 8, 12, 15, 19, 22, 26, 29}  # Drik's prohibited weekdays and tithis stay ruled out


def test_two_months_are_worked_out_quickly():
    import time
    t = time.time()
    month("housewarming", date(2026, 12, 1), 62)
    assert time.time() - t < 5


def test_windows_start_and_end_at_the_exact_minute_something_changes():
    d = evaluate_day(TASKS["travel"], date(2026, 12, 4), *DELHI)
    pan = compute_panchang(d.date, *DELHI)
    assert pan["nakshatra"].en == "Hasta" and pan["nakshatra"].ends_at.second == 4  # Hasta ends 10:23:04
    # Hasta is favourable for a journey, so the best window ends when Hasta does (not at a 15-minute step)
    assert d.windows[0].end == pan["nakshatra"].ends_at.replace(second=0, microsecond=0)
    assert all(w.start.second == 0 and w.end.second == 0 and w.start.microsecond == 0 for w in d.windows)


def test_a_journey_in_an_avoided_direction_on_that_weekday_is_ruled_out():
    thu = date(2026, 12, 3)  # a Thursday: Disha Shool is the south
    assert evaluate_day(TASKS["travel"], thu, *DELHI).rating == "best"
    south = evaluate_day(TASKS["travel"], thu, *DELHI, direction="south")
    assert south.rating == "avoid" and "Disha Shool" in reasons(south) and not south.windows
    assert evaluate_day(TASKS["travel"], thu, *DELHI, direction="north").rating == "best"
    # the other tasks ignore a direction
    assert evaluate_day(TASKS["housewarming"], thu, *DELHI, direction="south").rating == \
        evaluate_day(TASKS["housewarming"], thu, *DELHI).rating


def test_the_disha_shool_table():
    from astrodaily.calc.muhurta import DISHA_SHOOL
    assert DISHA_SHOOL == {"east": {1, 6}, "south": {4}, "west": {0, 5}, "north": {2, 3}}  # Mon and Sat, Thu, Sun and Fri, Tue and Wed
    assert set().union(*DISHA_SHOOL.values()) == {0, 1, 2, 3, 4, 5, 6}  # every weekday has exactly one direction
    assert sum(len(v) for v in DISHA_SHOOL.values()) == 7


def test_tara_bala_rules_out_the_hours_when_the_moon_is_on_an_unfavourable_star_from_the_birth_star():
    day = date(2026, 12, 4)  # the Moon is in Hasta (index 12) until 10:23
    pan = compute_panchang(day, *DELHI)
    same = evaluate_day(TASKS["travel"], day, *DELHI, birth_nak=12)  # Hasta is the birth star: tara 1 (Janma)
    assert all(w.start >= pan["nakshatra"].ends_at for w in same.windows)
    assert evaluate_day(TASKS["travel"], day, *DELHI, birth_nak=14).windows == evaluate_day(TASKS["travel"], day, *DELHI).windows
    # no birth star known: nothing is checked; the other tasks do not check it
    assert evaluate_day(TASKS["vehicle"], day, *DELHI, birth_nak=12).windows == evaluate_day(TASKS["vehicle"], day, *DELHI).windows
    # a day the Moon stays on one star: with that star as the birth star (Janma) the whole day is avoided, with the reason
    one_star = next(d for d in (date(2026, 12, 1) + timedelta(days=n) for n in range(31))
                    if compute_panchang(d, *DELHI)["nakshatra"].ends_at > compute_panchang(d, *DELHI)["sunset"])
    star = compute_panchang(one_star, *DELHI)["nakshatra"].number - 1
    banned = evaluate_day(TASKS["travel"], one_star, *DELHI, birth_nak=star)
    assert banned.rating == "avoid" and "Tara" in reasons(banned) and not banned.windows


def test_property_days_agree_with_drik_panchangs_december_2026_list_where_the_rules_overlap():
    # Drik (property registration, New Delhi, read 2026-11-29, summary of the page): 10, 11, 17, 18, 24 and 25 December.
    ok = {d.date.day for d in month("property", date(2026, 12, 1)) if d.rating != "avoid"}
    assert {10, 11, 17, 25} <= ok  # 18 has a Rikta tithi here and 24's nakshatra starts after midnight: see docs/muhurta.md


def test_business_avoids_tuesday_and_rikta_the_property_list_has_the_nakshatras_drik_names():
    from astrodaily.calc.muhurta import MULA, PUNARVASU, PURVA_ASHADHA, PURVA_BHADRAPADA
    assert {MULA, PURVA_ASHADHA, PUNARVASU, PURVA_BHADRAPADA} <= TASKS["property"].good_nakshatras
    assert 2 in TASKS["business"].poor_weekdays and TASKS["business"].rikta


# ---------------------------------------------------------------- API

def get(api, h, **params):
    return api.get("/v1/me/muhurta", headers=h, params=params)


def test_muhurta_is_for_paying_accounts(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    assert get(api, h, task="travel").status_code == 402
    buy(api, h)
    r = get(api, h, task="travel", start="2026-12-01", days=10)
    assert r.status_code == 200
    d = r.json()
    assert d["task"] == "travel" and d["timezone"] == "Asia/Kolkata" and len(d["days"]) == 10
    day = next(x for x in d["days"] if x["windows"])
    assert day["rating"] in ("best", "good", "okay") and day["windows"][0]["start"] < day["windows"][0]["end"]
    assert day["windows"][0]["reasons"][0]["hi"]
    avoided = next(x for x in d["days"] if x["rating"] == "avoid")
    assert avoided["avoid"] and not avoided["windows"]


def preview(api, h, **params):
    return api.get("/v1/me/muhurta/preview", headers=h, params=params)


@pytest.mark.parametrize("premium", [False, True])
def test_preview_is_fixed_to_the_event_place_and_never_exposes_hidden_times_or_best_dates(
    api, fake_store, paywall, monkeypatch, premium,
):
    h = login(api)
    profile(api, h)
    if premium:
        assert buy(api, h).status_code == 200
    else:
        assert get(api, h, task="travel").status_code == 402
        assert api.get("/v1/me/muhurta/day", headers=h, params={"task": "travel"}).status_code == 402

    with api.session_factory() as db:
        db.add(Place(id=6167865, name="Toronto", country_code="CA", latitude=43.7, longitude=-79.4,
                     timezone="America/Toronto"))
        db.commit()
    today = date(2026, 12, 5)
    zones = []

    class LateEvening(datetime):
        @classmethod
        def now(cls, tz=None):
            zones.append(tz.key)
            return datetime.fromisoformat("2026-12-06T04:38:00+00:00").astimezone(tz)

    def range_at(task, first, days, lat, lon, zone, direction, nak, starting_after):
        assert (task, first, days, lat, lon, zone, direction) == (
            "travel", today, 30, 43.7, -79.4, "America/Toronto", "south",
        )
        assert nak is not None and 0 <= nak < 27
        assert starting_after.isoformat() == "2026-12-05T23:38:00-05:00"
        ratings = {0: "best", 1: "good", 2: "best", 4: "good", 29: "best"}
        result = []
        for offset in range(days):
            day = first + timedelta(days=offset)
            start = datetime(day.year, day.month, day.day, 10, offset, tzinfo=ZoneInfo(zone))
            reason = muhurta.Reason(f"Reason {offset}", f"कारण {offset}")
            result.append(muhurta.MuhurtaDay(
                day, ratings.get(offset, "okay"),
                [muhurta.MuhurtaWindow(start, start + timedelta(hours=1), 2, [reason])] if start > starting_after else [],
            ))
        return result

    monkeypatch.setattr(muhurta_routes, "datetime", LateEvening)
    monkeypatch.setattr(muhurta, "evaluate_range", range_at)
    response = preview(api, h, task="travel", place_id=6167865, direction="south",
                       start="2027-01-01", days=1)
    assert response.status_code == 200, response.text
    assert zones == ["America/Toronto"]
    assert response.json() == {
        "first": {
            "date": "2026-12-06", "rating": "good", "avoid": [],
            "windows": [{"start": "2026-12-06T10:01:00-05:00", "end": "2026-12-06T11:01:00-05:00",
                         "score": 2, "reasons": [{"en": "Reason 1", "hi": "कारण 1"}]}],
        },
        "second": {"date": "2026-12-09", "rating": "good"},
        "best_ahead": True, "more_count": 2, "timezone": "America/Toronto", "tara_applied": True,
    }


@pytest.mark.parametrize("ratings,best_ahead,more_count", [
    ([], False, 0),
    (["best"], False, 0),
    (["best", "best"], True, 1),
])
def test_preview_accepts_no_good_days_or_only_best_days(api, monkeypatch, ratings, best_ahead, more_count):
    h = login(api)
    profile(api, h)

    def range_at(task, first, days, lat, lon, zone, direction, nak, starting_after):
        results = []
        for i in range(days):
            day = first + timedelta(days=i)
            start = datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo(zone)) + timedelta(days=1, hours=-1)
            results.append(muhurta.MuhurtaDay(
                day, ratings[i] if i < len(ratings) else "okay",
                [muhurta.MuhurtaWindow(start, start + timedelta(minutes=30), 3, [])],
            ))
        return results

    monkeypatch.setattr(muhurta, "evaluate_range", range_at)
    response = preview(api, h, task="vehicle")
    assert response.status_code == 200
    value = response.json()
    assert (value["first"]["rating"] if value["first"] else None) == (ratings[0] if ratings else None)
    assert value["second"] is None
    assert value["best_ahead"] is best_ahead
    assert value["more_count"] == more_count
    assert value["tara_applied"] is False


@pytest.mark.parametrize("task", TASKS)
def test_preview_cutoff_is_strict_for_every_activity_and_keeps_full_day_history(task):
    today = date(2027, 1, 1)
    zone = ZoneInfo(DELHI[2])
    now = datetime(2027, 1, 1, 23, 38, tzinfo=zone)
    full = evaluate_range(task, today, 3, *DELHI)
    upcoming = evaluate_range(task, today, 3, *DELHI, starting_after=now)
    assert not upcoming[0].windows
    assert upcoming[0].rating == full[0].rating
    assert upcoming[1:] == full[1:]
    for day in full:
        if day.windows:
            start = day.windows[0].start
            at_start = evaluate_range(task, day.date, 1, *DELHI, starting_after=start)[0]
            assert all(w.start > start for w in at_start.windows)
            break


def test_preview_requires_consent_and_validates_task_direction_and_place(api):
    assert preview(api, {}, task="travel").status_code == 401
    h = login(api, consent=False)
    assert preview(api, h, task="travel").status_code == 403
    h = login(api)
    profile(api, h)
    assert preview(api, h, task="unknown").status_code == 422
    assert preview(api, h, task="travel", direction="up").status_code == 422
    assert preview(api, h, task="travel", place_id=1).status_code == 404


def test_bad_input_and_no_login(api, fake_store):
    h = login(api)
    profile(api, h)
    buy(api, h)
    assert get(api, h, task="skydiving").status_code == 422
    assert get(api, h, task="travel", days=63).status_code == 422
    assert get(api, h, task="travel", days=0).status_code == 422
    assert get(api, h, task="travel", start="1700-01-01").status_code == 422
    assert api.get("/v1/me/muhurta", params={"task": "travel"}).status_code == 401


def test_needs_a_profile_for_the_place(api, fake_store):
    h = login(api, "noprofile")
    buy(api, h, token="fake:monthly:paid:np123456")
    assert get(api, h, task="travel").status_code == 404


def test_day_detail_has_the_panchang_pieces_and_the_task_verdict(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    assert api.get("/v1/me/muhurta/day", headers=h, params={"task": "travel"}).status_code == 402
    buy(api, h)
    r = api.get("/v1/me/muhurta/day", headers=h, params={"task": "vehicle", "date": "2026-12-04"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["date"] == "2026-12-04" and d["timezone"] == "Asia/Kolkata" and d["paksha"] == "krishna"
    assert d["tithi"]["en"] == "Ekadashi" and d["nakshatra"]["hi"] == "हस्त"
    assert len(d["choghadiya"]) == 16 and sum(not s["night"] for s in d["choghadiya"]) == 8
    assert all(s["nature"] in ("good", "neutral", "bad") and s["meaning"]["en"] and s["meaning"]["hi"] for s in d["choghadiya"])
    assert [s["key"] for s in d["spans"]] == ["rahu_kaal", "yamaganda", "gulika_kaal", "abhijit"]
    assert d["task"]["rating"] == "best" and d["task"]["windows"]
    m = d["muhurtas"]
    assert [x["number"] for x in m] == list(range(1, 16)) and m[0]["name"]["en"] == "Rudra" and m[5]["name"]["en"] == "Ambu"
    from datetime import datetime as dt
    close = lambda a, b: abs((dt.fromisoformat(a) - dt.fromisoformat(b)).total_seconds()) < 1
    assert close(m[0]["start"], d["sunrise"]) and close(m[-1]["end"], d["sunset"])  # the daytime is split into 15 parts
    assert m[7]["name"]["en"] == "Vidhi" and m[7]["nature"] == "good"  # Drik states no weekday exception (4 Dec 2026 is a Friday)
    assert m[2]["nature"] == "good" and m[0]["nature"] == "bad"


def test_travel_accepts_pushya_shravana_and_dhanishta():
    from astrodaily.calc.muhurta import DHANISHTA, PUSHYA, SHRAVANA
    assert {PUSHYA, SHRAVANA, DHANISHTA} <= TASKS["travel"].good_nakshatras


def test_abhijit_is_not_shown_on_wednesday():
    from astrodaily.calc.muhurta import day_detail
    keys = lambda d: [s.key for s in day_detail("travel", d, *DELHI).spans]
    assert "abhijit" not in keys(date(2026, 12, 2))  # a Wednesday
    assert "abhijit" in keys(date(2026, 12, 3))


def test_the_15_muhurtas_are_drik_panchangs_list_and_cover_the_daytime():
    from astrodaily.calc.muhurta import day_detail
    wed = day_detail("travel", date(2026, 12, 2), *DELHI)
    sun = day_detail("travel", date(2026, 11, 29), *DELHI)
    mon = day_detail("travel", date(2026, 11, 30), *DELHI)
    # Drik Panchang's list has no weekday exceptions: the same six are inauspicious every day
    bad = ["Rudra", "Uraga", "Pitara", "Indragni", "Daitya", "Bhaga"]
    for d in (wed, sun, mon):
        assert [m.en for m in d.muhurtas if m.nature == "bad"] == bad
        assert len(d.muhurtas) == 15
    assert [m.en for m in wed.muhurtas][5] == "Ambu" and [m.en for m in wed.muhurtas][8] == "Brahma"
    gaps = [(b.start - a.end).total_seconds() for a, b in zip(wed.muhurtas, wed.muhurtas[1:])]
    assert all(abs(g) < 1 for g in gaps) and len({round((m.end - m.start).total_seconds()) for m in wed.muhurtas}) == 1


def test_day_detail_rejects_bad_input(api, fake_store):
    h = login(api)
    profile(api, h)
    buy(api, h)
    assert api.get("/v1/me/muhurta/day", headers=h, params={"task": "skydiving"}).status_code == 422
    assert api.get("/v1/me/muhurta/day", headers=h, params={"task": "travel", "date": "1700-01-01"}).status_code == 422
    assert api.get("/v1/me/muhurta/day", params={"task": "travel"}).status_code == 401


def _mumbai(api):
    from astrodaily.models import Place
    with api.session_factory() as db:
        db.add(Place(id=1275339, name="Mumbai", name_hi="मुंबई", state="Maharashtra", district="Mumbai", country_code="IN",
                     latitude=19.07283, longitude=72.88261, population=12691836, timezone="Asia/Kolkata"))
        db.commit()


def test_the_event_place_replaces_the_home_city(api, fake_store, paywall):
    _mumbai(api)
    h = login(api)
    profile(api, h)
    buy(api, h)
    here = api.get("/v1/me/muhurta/day", headers=h, params={"task": "travel", "date": "2026-12-04"}).json()
    there = api.get("/v1/me/muhurta/day", headers=h, params={"task": "travel", "date": "2026-12-04", "place_id": 1275339}).json()
    assert there["sunrise"] != here["sunrise"]  # Mumbai's sunrise, not Delhi's
    month = api.get("/v1/me/muhurta", headers=h, params={"task": "travel", "start": "2026-12-01", "days": 3, "place_id": 1275339})
    assert month.status_code == 200 and len(month.json()["days"]) == 3
    assert api.get("/v1/me/muhurta", headers=h, params={"task": "travel", "place_id": 1}).status_code == 404


def test_direction_and_the_birth_star_check_over_the_api(api, fake_store, paywall):
    h = login(api)
    profile(api, h)  # has a birth time
    buy(api, h)
    day = {"task": "travel", "date": "2026-12-03"}
    r = api.get("/v1/me/muhurta/day", headers=h, params=day)
    assert r.json()["tara_applied"] is True  # travel looks at the birth star
    south = api.get("/v1/me/muhurta/day", headers=h, params={**day, "direction": "south"}).json()
    assert south["task"]["rating"] == "avoid" and "Disha Shool" in south["task"]["avoid"][0]["en"]
    assert api.get("/v1/me/muhurta/day", headers=h, params={**day, "direction": "up"}).status_code == 422
    assert api.get("/v1/me/muhurta/day", headers=h, params={"task": "vehicle", "date": "2026-12-03"}).json()["tara_applied"] is False
    assert get(api, h, task="travel", days=2).json()["tara_applied"] is True



# ---------------------------------------------------------------- pick a date

def check(api, h, **p):
    return api.get("/v1/me/datecheck", headers=h, params=p)


def test_new_activities_exist_and_marriage_is_strict():
    for t in ("marriage", "celebration", "job", "study"):
        assert t in muhurta.TASKS
    m = muhurta.TASKS["marriage"]
    assert m.nakshatra_required and m.chaturmas and m.kharmas and m.asta
    assert muhurta.MAGHA in m.good_nakshatras and 1 in m.good_weekdays


def test_a_free_account_gets_the_verdict_and_one_reason_for_a_few_activities(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    r = check(api, h, task="celebration", date="2026-12-04")
    assert r.status_code == 200
    j = r.json()
    assert j["rating"] in ("best", "good", "okay", "avoid") and j["full"] is False
    assert j["reasons"] == [] and j["windows"] == [] and j["better"] == []
    assert check(api, h, task="travel", date="2026-12-04").status_code == 200
    assert check(api, h, task="job", date="2026-12-04").status_code == 200


def test_the_other_activities_are_premium(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    for t in ("marriage", "business", "vehicle", "housewarming", "property", "study"):
        assert check(api, h, task=t, date="2026-12-04").status_code == 402, t


def test_premium_gets_everything_and_better_days_rate_higher(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    buy(api, h)
    order = {"avoid": 0, "okay": 1, "good": 2, "best": 3}
    j = check(api, h, task="marriage", date="2026-12-01").json()
    assert j["full"] is True and j["reasons"]
    assert len(j["better"]) <= 3
    for b in j["better"]:
        assert order[b["rating"]] > order[j["rating"]] and b["date"] != "2026-12-01"
    assert check(api, h, task="travel", date="2026-12-03").json()["tara_applied"] is True


def test_the_date_check_needs_a_login_and_a_sane_date(api, fake_store, paywall):
    assert api.get("/v1/me/datecheck", params={"task": "travel", "date": "2026-12-04"}).status_code in (401, 403)
    h = login(api)
    profile(api, h)
    assert check(api, h, task="travel", date="not-a-date").status_code == 422
    assert check(api, h, task="skydiving", date="2026-12-04").status_code == 422
