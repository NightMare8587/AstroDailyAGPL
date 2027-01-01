"""Build 27: once today's last good time is over, today's card says so and carries tomorrow's times."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from astrodaily.config import get_settings
from astrodaily.horoscope import service
from test_billing import buy, fake_store, paywall  # noqa: F401
from test_chat import api, login, profile  # noqa: F401

INDIA = ZoneInfo("Asia/Kolkata")


def at(monkeypatch, hour, minute=0):
    """Today at that clock time in India, for the "are today's times over" question only."""
    today = datetime.now(INDIA).date()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(today, time(hour, minute), tzinfo=INDIA).astimezone(tz)

    monkeypatch.setattr(service, "datetime", Clock)
    return today


def card(api, headers, **params):
    response = api.get("/v1/me/horoscope", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def account(api):
    headers = login(api)
    profile(api, headers)
    return headers


@pytest.mark.parametrize("hour,over", [(0, False), (23, True)])
def test_free_account_hears_whether_today_is_over_and_never_sees_a_good_time(api, paywall, monkeypatch, hour, over):
    headers = account(api)
    today = at(monkeypatch, hour)
    body = card(api, headers, date=today.isoformat())
    assert body["times_over"] is over and body["windows_locked"] is True
    assert body["windows"] == {"best": [], "avoid": []}
    assert body["tomorrow"]["date"] == (today + timedelta(days=1)).isoformat()
    assert body["tomorrow"]["best"] is None
    rahu = body["tomorrow"]["rahu_kaal"]
    assert datetime.fromisoformat(rahu["start"]).date() == today + timedelta(days=1)
    assert rahu["start"] < rahu["end"]


@pytest.mark.parametrize("lang", ["en", "hi"])
def test_premium_gets_tomorrows_first_good_time(api, fake_store, paywall, monkeypatch, lang):
    headers = account(api)
    buy(api, headers)
    today = at(monkeypatch, 23)
    body = card(api, headers, date=today.isoformat(), lang=lang)
    assert body["times_over"] is True and body["windows_locked"] is False
    first = body["tomorrow"]["best"]
    tomorrow = card(api, headers, date=(today + timedelta(days=1)).isoformat(), lang=lang)
    assert first == min(tomorrow["windows"]["best"], key=lambda w: w["start"])
    assert tomorrow["tomorrow"] is None and tomorrow["times_over"] is False  # today's card only


def test_the_moon_sign_card_carries_them_too(api, monkeypatch):
    today = at(monkeypatch, 23)
    body = api.get("/v1/horoscope/rashi/6", params={"date": today.isoformat()}).json()
    assert body["times_over"] is True and body["tomorrow"]["best"]["start"]


def test_other_dates_have_neither(api, paywall, monkeypatch):
    headers = account(api)
    today = at(monkeypatch, 23)
    body = card(api, headers, date=(today - timedelta(days=3)).isoformat())
    assert body["times_over"] is False and body["tomorrow"] is None


@pytest.mark.parametrize("premium", [False, True])
def test_todays_rahu_kaal_is_sent_before_during_and_after_it(api, fake_store, paywall, monkeypatch, premium):
    """The app keeps today's on the card while it is ahead or running, so the server must send it whatever the hour."""
    headers = account(api)
    if premium:
        buy(api, headers)
    today = at(monkeypatch, 0)
    first = card(api, headers, date=today.isoformat())
    start, end = (datetime.fromisoformat(first["rahu_kaal"][k]) for k in ("start", "end"))
    good_end = []
    for moment in (start - timedelta(minutes=10), start + (end - start) / 2, end + timedelta(minutes=10)):
        local = moment.astimezone(INDIA)
        assert local.date() == today
        at(monkeypatch, local.hour, local.minute)
        body = card(api, headers, date=today.isoformat())
        assert body["rahu_kaal"] == first["rahu_kaal"]  # today's, before, during and after
        assert datetime.fromisoformat(body["tomorrow"]["rahu_kaal"]["start"]).date() == today + timedelta(days=1)
        good_end.append(body["times_over"])
    assert good_end == sorted(good_end)  # once over it stays over: it follows the good times, not Rahu Kaal
