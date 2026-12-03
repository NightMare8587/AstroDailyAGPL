from datetime import datetime, timedelta, timezone

import pytest

from astrodaily.sky import events, meaning

from tests.test_notifications import login

NOW = datetime(2026, 11, 29, 12, 47, tzinfo=timezone.utc)


def near(a, b, minutes=10):
    return abs(a - b) <= timedelta(minutes=minutes)


def test_events_are_in_order_and_inside_the_window():
    ev = events.upcoming(NOW, 60)
    assert ev and [e.when for e in ev] == sorted(e.when for e in ev)
    assert all(NOW <= e.when <= NOW + timedelta(days=60, hours=1) for e in ev)
    kinds = {e.kind for e in ev}
    assert {"ingress", "new_moon", "full_moon", "retrograde", "direct"} & kinds >= {"ingress", "new_moon", "full_moon"}


def test_moon_phases_and_the_sun_sankranti_match_the_real_sky():
    ev = events.upcoming(NOW, 60)
    new = next(e for e in ev if e.kind == "new_moon")
    full = next(e for e in ev if e.kind == "full_moon")
    assert near(new.when, datetime(2026, 12, 9, 0, 51, tzinfo=timezone.utc))
    assert near(full.when, datetime(2026, 12, 24, 1, 28, tzinfo=timezone.utc))
    assert new.planet is None and new.sign == 8  # Scorpio
    sun = next(e for e in ev if e.kind == "ingress" and e.planet == "Sun")
    assert sun.sign == 9 and near(sun.when, datetime(2026, 12, 16, 4, 55, tzinfo=timezone.utc), 20)  # Sagittarius


def test_a_station_is_found_even_when_two_fall_in_one_window():
    # Mercury turns retrograde and direct about three weeks apart: both must show in a long window.
    ev = events.upcoming(datetime(2026, 1, 1, tzinfo=timezone.utc), 120)
    merc = [e.kind for e in ev if e.planet == "Mercury" and e.kind in ("retrograde", "direct")]
    assert "retrograde" in merc and "direct" in merc


def test_meaning_names_the_house_counted_from_the_moon_sign():
    e = events.SkyEvent("ingress", "Venus", NOW, 7)  # Venus enters Libra
    assert meaning.house_of(e, 2) == 6  # Libra is the 6th from Taurus
    m = meaning.meaning(e, 2)
    assert "daily work, health habits and obstacles" in m["en"] and "रोज़ का काम, सेहत की आदतें और रुकावटें" in m["hi"]
    assert "6th" not in m["en"] and "house" not in m["en"]  # the area of life, not the number
    assert "house" not in meaning.meaning(e, None)["en"]  # no profile: the event and its themes only
    assert meaning.title(e)["en"] == "Venus enters Libra"


@pytest.mark.parametrize("kind", ["ingress", "retrograde", "direct", "new_moon", "full_moon"])
def test_every_kind_has_a_title_and_a_meaning_in_both_languages(kind):
    e = events.SkyEvent(kind, None if kind.endswith("moon") else "Mars", NOW, 5)
    for moon in (None, 4):
        for lang in ("en", "hi"):
            assert meaning.title(e)[lang] and meaning.meaning(e, moon)[lang]


def test_endpoint_needs_login_and_consent(client):
    assert client.get("/v1/me/sky/events").status_code == 401
    h = login(client, consent=False)
    assert client.get("/v1/me/sky/events", headers=h).status_code == 403


def test_endpoint_returns_personal_events(client):
    from astrodaily.models import Place
    with client.session_factory() as db:
        db.add(Place(id=1273294, name="Delhi", name_hi="दिल्ली", state="Delhi", district="Central Delhi",
                     country_code="IN", latitude=28.65195, longitude=77.23149, population=11034555,
                     timezone="Asia/Kolkata"))
        db.commit()
    h = login(client)
    before = client.get("/v1/me/sky/events?days=40", headers=h).json()
    assert before["moon_sign"] is None and all(e["house"] is None for e in before["events"])  # no profile yet
    r = client.post("/v1/profiles", headers=h, json={"label": "Me", "birth_date": "1990-05-15", "moon_sign": 9,
                                                     "place_id": 1273294})
    assert r.status_code in (200, 201), r.text
    out = client.get("/v1/me/sky/events?days=40", headers=h).json()
    assert out["moon_sign"] == 9 and out["events"]
    for e in out["events"]:
        assert e["house"] == (e["sign"] - 9) % 12 + 1  # counted from the Moon sign
        assert e["title"]["en"] and e["title"]["hi"] and e["sign_name"]["en"]
        assert e["meaning"] and "house" not in e["meaning"]["en"] and e["meaning"]["hi"]
    assert [e["when"] for e in out["events"]] == sorted(e["when"] for e in out["events"])
    assert client.get("/v1/me/sky/events?days=500", headers=h).status_code == 422
