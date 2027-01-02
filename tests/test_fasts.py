from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from astrodaily.calc.fasts import FAST_KINDS, upcoming_fasts
from astrodaily.content import catalog as cat
from astrodaily.models import NotificationLog, Place
from astrodaily.notify import extras, fasts as notify_fasts

from test_notifications import IST, FakeSender, db, login, mk  # noqa: F401

DELHI = (28.6139, 77.2090, "Asia/Kolkata")
PUNE = (18.5204, 73.8567, "Asia/Kolkata")


def _utc(d: date, h: int, m: int, tz_name: str = "Asia/Kolkata") -> datetime:
    return datetime(d.year, d.month, d.day, h, m, tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)


def test_delhi_known_2026_dates_and_timings():
    items = upcoming_fasts(date(2026, 1, 1), date(2026, 3, 31), *DELHI)
    by_kind_date = {(f.kind, f.date): f for f in items}

    # Shattila Ekadashi (Jan 14) & Jaya Ekadashi (Jan 29): Pratah Kaal parana window
    shattila = by_kind_date[("ekadashi", date(2026, 1, 14))]
    assert shattila.paksha == "krishna"
    assert shattila.parana is not None
    assert shattila.parana.start.date() == date(2026, 1, 15)
    assert shattila.parana.start.strftime("%H:%M") == "07:15"
    assert shattila.parana.end is not None and shattila.parana.end.strftime("%H:%M") == "09:21"

    jaya = by_kind_date[("ekadashi", date(2026, 1, 29))]
    assert jaya.paksha == "shukla"
    assert jaya.parana is not None and jaya.parana.start.strftime("%H:%M") == "07:10"
    assert jaya.parana.end is not None and jaya.parana.end.strftime("%H:%M") == "09:20"

    # When Dwadashi ends inside Pratah Kaal, parana ends at Dwadashi end
    kamada = by_kind_date[("ekadashi", date(2026, 3, 29))]
    assert kamada.parana is not None
    assert kamada.parana.start.strftime("%H:%M") == "06:13"
    assert kamada.parana.end is not None and kamada.parana.end.strftime("%H:%M") == "07:10"

    # Pradosh dates & Pradosh Kaal (sunset to sunset + night/5 intersected with Trayodashi)
    expected_pradosh = {
        date(2026, 1, 1): ("17:35", "20:19"),
        date(2026, 1, 16): ("17:46", "20:28"),
        date(2026, 1, 30): ("17:58", "20:36"),
        date(2026, 2, 14): ("18:10", "20:44"),
        date(2026, 3, 1): ("18:20", "19:09"),  # Trayodashi ends at 19:09
        date(2026, 3, 16): ("18:29", "20:53"),
        date(2026, 3, 30): ("18:37", "20:56"),
    }
    for d, (start_s, end_s) in expected_pradosh.items():
        pr = by_kind_date[("pradosh", d)]
        assert pr.pradosh_kaal is not None
        assert pr.pradosh_kaal.start.strftime("%H:%M") == start_s
        assert pr.pradosh_kaal.end is not None and pr.pradosh_kaal.end.strftime("%H:%M") == end_s

    # Sankashti Chaturthi moonrise (disc centre, no refraction)
    assert by_kind_date[("sankashti", date(2026, 1, 6))].moonrise.strftime("%H:%M") == "20:59"
    assert by_kind_date[("sankashti", date(2026, 2, 5))].moonrise.strftime("%H:%M") == "21:39"

    # Purnima moonrise (disc centre, no refraction; 17:33:50 and 18:25:58 match Drik's 17:34 / 18:26 to ~10s)
    assert by_kind_date[("purnima", date(2026, 1, 3))].moonrise.strftime("%H:%M") == "17:33"
    assert by_kind_date[("purnima", date(2026, 2, 1))].moonrise.strftime("%H:%M") == "17:31"
    assert by_kind_date[("purnima", date(2026, 3, 3))].moonrise.strftime("%H:%M") == "18:25"


def test_ekadashi_and_other_edge_cases_across_2026_2027_in_delhi_and_pune():
    for loc in (DELHI, PUNE):
        items = upcoming_fasts(date(2026, 1, 1), date(2027, 12, 31), *loc)
        by_kind = {k: [f for f in items if f.kind == k] for k in FAST_KINDS}
        assert len(by_kind["ekadashi"]) == 49
        assert len(by_kind["pradosh"]) == 50
        assert len(by_kind["sankashti"]) == 25
        assert len(by_kind["purnima"]) == 25

        ek_dates = {f.date for f in by_kind["ekadashi"]}
        # Padmini Ekadashi: May 26 is Dashami-viddha at Arunodaya when spanning two sunrises -> May 27
        assert date(2026, 5, 27) in ek_dates and date(2026, 5, 26) not in ek_dates
        # Yogini & Devutthana Ekadashi (skipped at sunrise): Smarta observes start day Jul 10 / Nov 20
        assert date(2026, 7, 10) in ek_dates
        assert date(2026, 11, 20) in ek_dates
        # Jan 2027: no sunrise falls in the following Dwadashi -> the day before (Jan 18)
        assert date(2027, 1, 18) in ek_dates and date(2027, 1, 19) not in ek_dates
        # Mar 2027: Ekadashi covers two sunrises -> the second day
        assert date(2027, 3, 4) in ek_dates and date(2027, 3, 3) not in ek_dates

        # Sankashti skipped at moonrise on Feb 24, 2027 -> still caught; Jun 3, 2026 overlap -> single date
        sk_dates = {f.date for f in by_kind["sankashti"]}
        assert date(2027, 2, 24) in sk_dates
        assert date(2026, 6, 3) in sk_dates and date(2026, 6, 4) not in sk_dates

        # Purnima skipped at sunrise on Dec 23, 2026 -> caught; Jun 29-30, 2026 overlap -> Jun 29 only
        pu_dates = {f.date for f in by_kind["purnima"]}
        assert date(2026, 12, 23) in pu_dates
        assert date(2026, 6, 29) in pu_dates and date(2026, 6, 30) not in pu_dates


def test_dates_and_windows_match_drik_panchang_where_rules_differ_by_day():
    # Values read from drikpanchang.com for New Delhi.
    items = upcoming_fasts(date(2027, 1, 1), date(2027, 12, 31), *DELHI)
    by_day = {(f.kind, f.date): f for f in items}
    parana = by_day[("ekadashi", date(2027, 1, 18))].parana
    assert (parana.start.strftime("%d %H:%M"), parana.end.strftime("%H:%M")) == ("19 13:35", "15:42")
    # Trayodashi starts after sunset on May 3 but covers more of that evening than of May 4
    kaal = by_day[("pradosh", date(2027, 5, 3))].pradosh_kaal
    assert "20:02" <= kaal.start.strftime("%H:%M") <= "20:04"
    assert "21:05" <= kaal.end.strftime("%H:%M") <= "21:07"
    # Purnima Vrat is a day before the calendar full moon here
    assert ("purnima", date(2027, 8, 16)) in by_day and ("purnima", date(2027, 11, 13)) in by_day


def test_ekadashi_parana_when_hari_vasara_ends_after_pratah_kaal():
    delhi = {f.date: f for f in upcoming_fasts(date(2026, 5, 1), date(2027, 7, 1), *DELHI, ["ekadashi"])}
    pune = {f.date: f for f in upcoming_fasts(date(2027, 6, 1), date(2027, 6, 30), *PUNE, ["ekadashi"])}

    # Padmini: Dwadashi ends at 07:57 before Pratah Kaal ends
    pad = delhi[date(2026, 5, 27)].parana
    assert pad.start.strftime("%H:%M") == "05:24" and pad.end.strftime("%H:%M") == "07:57"

    # Yogini, Shravana Putrada, Devutthana: Hari Vasara ends after Pratah Kaal -> deferred to Aparahna (after Madhyahna)
    yog = delhi[date(2026, 7, 10)].parana
    assert yog.start.strftime("%H:%M") == "13:49" and yog.end.strftime("%H:%M") == "16:35"

    put = delhi[date(2026, 8, 23)].parana
    assert put.start.strftime("%H:%M") == "13:41" and put.end.strftime("%H:%M") == "16:16"

    dev = delhi[date(2026, 11, 20)].parana
    assert dev.start.strftime("%H:%M") == "13:10" and dev.end.strftime("%H:%M") == "15:17"

    # Nirjala 2027: in Delhi Hari Vasara ends at 08:14 (4m after Pratah ends) -> Aparahna; in Pune Pratah ends 08:36 -> Pratah
    nir_d = delhi[date(2027, 6, 14)].parana
    nir_p = pune[date(2027, 6, 14)].parana
    assert nir_d.start.strftime("%H:%M") == "13:45" and nir_d.end.strftime("%H:%M") == "16:32"
    assert nir_p.start.strftime("%H:%M") == "08:14" and nir_p.end.strftime("%H:%M") == "08:36"


def test_pune_differs_from_delhi_by_local_horizon_timings():
    delhi = upcoming_fasts(date(2026, 1, 1), date(2026, 1, 31), *DELHI)
    pune = upcoming_fasts(date(2026, 1, 1), date(2026, 1, 31), *PUNE)
    d_sk = next(f for f in delhi if f.kind == "sankashti")
    p_sk = next(f for f in pune if f.kind == "sankashti")
    assert d_sk.date == p_sk.date == date(2026, 1, 6)
    assert d_sk.moonrise.strftime("%H:%M") == "20:59"
    assert p_sk.moonrise.strftime("%H:%M") == "21:24"


def test_fasts_api_free_home_city_save_export_and_delete(client, db, monkeypatch):
    # Even with paid features locked, fast helper stays free
    monkeypatch.setenv("DAILY_HOROSCOPE_REQUIRES_PREMIUM", "true")
    from astrodaily.config import get_settings
    get_settings.cache_clear()

    assert client.get("/v1/me/fasts").status_code == 401
    noconsent = login(client, sub="fast-noconsent", consent=False)
    assert client.get("/v1/me/fasts", headers=noconsent).status_code == 403

    db.add(Place(id=1259229, name="Pune", name_hi="पुणे", state="Maharashtra",
                 country_code="IN", latitude=18.5204, longitude=73.8567, population=3000000, timezone="Asia/Kolkata"))
    db.commit()

    h = login(client, sub="fast-user")
    assert client.patch("/v1/me", headers=h, json={"home_place_id": 1259229}).status_code == 200

    r = client.get("/v1/me/fasts", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["kept"] == []
    assert body["place"]["name"] == "Pune"
    assert body["timezone"] == "Asia/Kolkata"
    assert len(body["fasts"]) > 0

    assert client.put("/v1/me/fasts", headers=h, json={"fasts": ["bogus"]}).status_code == 422

    saved = client.put("/v1/me/fasts", headers=h, json={"fasts": ["purnima", "ekadashi", "purnima"]})
    assert saved.status_code == 200
    assert saved.json()["kept"] == ["ekadashi", "purnima"]

    exp = client.get("/v1/me/export", headers=h).json()
    assert exp["notifications"]["fasts"] == ["ekadashi", "purnima"]
    assert client.delete("/v1/me", headers=h).status_code == 204


def test_fasts_exposes_yesterdays_ekadashi_separately_until_parana_ends(client, monkeypatch):
    from astrodaily.api import fast_routes

    fast = next(f for f in upcoming_fasts(date(2026, 1, 1), date(2026, 2, 1), *DELHI, ["ekadashi"])
                if f.parana and f.parana.end)
    assert fast.parana and fast.parana.end
    instant = fast.parana.end - timedelta(minutes=1)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(fast_routes, "datetime", FixedClock)
    headers = login(client, sub="ongoing-fast")
    before = client.get("/v1/me/fasts", headers=headers).json()
    assert before["ongoing"]["date"] == fast.date.isoformat()
    assert all(item["date"] > fast.date.isoformat() for item in before["fasts"])
    saved = client.put("/v1/me/fasts", headers=headers, json={"fasts": ["ekadashi"]}).json()
    assert saved["ongoing"] == before["ongoing"]
    instant = fast.parana.end
    assert client.get("/v1/me/fasts", headers=headers).json()["ongoing"] is None


def test_evening_before_fast_reminder_respects_prefs_lang_tz_and_no_duplicates(db):
    u = mk(db, language="hi")
    u.notification_prefs.fasts = "ekadashi,sankashti"
    u.notification_prefs.offers_enabled = False
    db.commit()

    # Jan 14, 2026 is Shattila Ekadashi -> evening before is Jan 13 at 19:00 IST
    sender = FakeSender()
    assert notify_fasts.run_fasts_once(db, sender, now=_utc(date(2026, 1, 13), 18, 50)).sent == 0
    res = notify_fasts.run_fasts_once(db, sender, now=_utc(date(2026, 1, 13), 19, 5))
    assert res.sent == 1 and len(sender.calls) == 1
    push = sender.calls[0][1]
    assert "कल एकादशी है" in push.title
    assert "07:14" in push.body and "09:21" in push.body
    assert push.data["click_action"] == "fasts" and push.data["fast"] == "ekadashi"

    # Never sends twice for the same fast
    assert notify_fasts.run_fasts_once(db, sender, now=_utc(date(2026, 1, 13), 19, 15)).sent == 0
    assert len(sender.calls) == 1

    # Same-day Ekadashi in extras.py must NOT fire on Jan 14 morning
    extras.run_extras_once(db, sender, cat.EMPTY, now=_utc(date(2026, 1, 14), 8, 35))
    assert not any(
        r.kind == "x:moonday"
        for r in db.scalars(select(NotificationLog).where(NotificationLog.local_date == date(2026, 1, 14))).all()
    )

    # Even if the user turns Ekadashi off before 08:30 the next morning, the prior evening's log blocks a duplicate
    u.notification_prefs.fasts = ""
    db.commit()
    extras.run_extras_once(db, sender, cat.EMPTY, now=_utc(date(2026, 1, 14), 8, 35))
    assert not any(
        r.kind == "x:moonday"
        for r in db.scalars(select(NotificationLog).where(NotificationLog.local_date == date(2026, 1, 14))).all()
    )


def test_fast_reminder_respects_extras_disabled_and_home_city_timezone(db):
    u = mk(db, language="en")
    ny = Place(id=5128581, name="New York", state="NY", country_code="US",
               latitude=40.7128, longitude=-74.0060, population=8000000, timezone="America/New_York")
    db.add(ny)
    u.home_place = ny
    u.notification_prefs.fasts = "pradosh"
    u.notification_prefs.extras_enabled = False
    db.commit()

    sender = FakeSender()
    # In New York, Pradosh falls on Jan 15 -> evening before is Jan 14 at 19:05 America/New_York
    when = _utc(date(2026, 1, 14), 19, 5, "America/New_York")
    assert notify_fasts.run_fasts_once(db, sender, now=when).sent == 0

    u.notification_prefs.extras_enabled = True
    db.commit()
    # 19:05 IST on Jan 14 is still morning in New York -> skipped
    assert notify_fasts.run_fasts_once(db, sender, now=_utc(date(2026, 1, 14), 19, 5, "Asia/Kolkata")).sent == 0
    # 19:05 in New York -> sent
    res = notify_fasts.run_fasts_once(db, sender, now=when)
    assert res.sent == 1 and "Pradosh tomorrow" in sender.calls[0][1].title
