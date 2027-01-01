"""Compute daily horoscope cards. Pure and deterministic; results are kept in a small in-process
cache (nothing is stored in the database).

Why no database cache: the engine takes about 4 ms per card, so a table would add storage, a
migration and a way for anonymous callers to fill it by varying coordinates, for no real speed
gain. Revisit when generated text (slow, costly) exists.
"""
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from ..calc import daily_rules, moonsign
from ..calc.kundli import compute_chart, resolve_birth_moment
from ..calc.panchang import daily_panchang
from .card import build_card
from .report import build_day_report, day_best_windows
from .signals import NatalContext, natal_from_chart

CACHE_SIZE = 4096
log = logging.getLogger("astrodaily.horoscope")


@dataclass(frozen=True)
class DayLocation:
    latitude: float
    longitude: float
    timezone: str
    place_name: str | None
    source: str  # explicit_place, coordinates, home, profile or default


DEFAULT_LOCATION = DayLocation(28.6139, 77.2090, "Asia/Kolkata", "New Delhi (default)", "default")


def today_in(tz_name: str) -> date:
    return datetime.now(ZoneInfo(tz_name)).date()


# One day's panchang for one city, shared by the twelve signs, the people there and the "For today" cards. Read only.
_panchang = lru_cache(maxsize=256)(daily_panchang)


@lru_cache(maxsize=CACHE_SIZE)
def day_facts(day: date, lat: float, lon: float, tz: str) -> dict[str, Any]:
    """What the "For today" cards need for one day and city: worked out once and shared by every sign and person. It
    raises when it cannot, and lru_cache keeps no failure, so the next request tries again."""
    panchang = _panchang(day, lat, lon, tz)
    good = [(w.start, w.end) for w in day_best_windows(panchang)]
    return daily_rules.day_facts(panchang, lat, lon, good)


def next_day_times(day: date, lat: float, lon: float, tz: str) -> dict[str, Any] | None:
    """For today's card only: whether today's last good time has ended, and tomorrow's Rahu Kaal and first good time.
    None for any other date, or where there is no sunrise. They depend on the city alone, not on the person."""
    now = datetime.now(ZoneInfo(tz))
    if day != now.date():
        return None
    try:
        today = day_best_windows(_panchang(day, lat, lon, tz))
        after = _panchang(day + timedelta(days=1), lat, lon, tz)
        if after["sunrise"] is None:
            return None
        rahu = after["rahu_kaal"]
        return {
            "over": all(w.end <= now for w in today),
            "date": day + timedelta(days=1),
            "rahu": (rahu.start, min(rahu.end, after["sunset"])),
            "first": min(day_best_windows(after), key=lambda w: w.start, default=None),
        }
    except Exception:  # an extra: a failure here must not take away today's card
        log.exception("next day's times failed")
        return None


def daily_cards(day: date, lat: float, lon: float, tz: str, sign: int | None, *,
                times: bool = True) -> list[dict[str, Any]]:
    """The day's cards; ``times`` False leaves the good time out. They are an extra: a failure here must not take away
    what they come with."""
    try:
        facts = day_facts(day, lat, lon, tz)
        return daily_rules.cards(facts if times else {**facts, "good": []}, sign)
    except Exception:
        log.exception("daily cards failed")
        return []


@lru_cache(maxsize=CACHE_SIZE)
def rashi_card_core(rashi: int, day: date, lat: float, lon: float, tz: str) -> dict[str, Any]:
    """Level A card for a Moon sign (1..12). No birth details needed."""
    panchang = _panchang(day, lat, lon, tz)
    report = build_day_report(day, lat, lon, tz, NatalContext(moon_sign=rashi))
    return build_card(report, panchang)


@lru_cache(maxsize=CACHE_SIZE)
def profile_card_core(
    birth_date: date, birth_time: time, birth_lat: float, birth_lon: float, birth_tz: str,
    birth_offset: int | None, day: date, lat: float, lon: float, tz: str,
) -> dict[str, Any]:
    """Level B card for one person: their natal Moon, nakshatra, lagna and running dasha, today's sky
    at the card's location. The cache key holds the birth details, so editing a profile can never serve a
    stale card."""
    birth = resolve_birth_moment(birth_date, birth_time, birth_tz, birth_offset)
    noon_utc = datetime.combine(day, time(12, 0), tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)
    chart = compute_chart(birth, birth_lat, birth_lon, "mean", noon_utc)
    natal = natal_from_chart(chart, as_of=noon_utc)
    panchang = _panchang(day, lat, lon, tz)
    report = build_day_report(day, lat, lon, tz, natal)
    return build_card(report, panchang)


def moon_sign_of(profile) -> int:
    """For a profile without a full chart: the sign stored on it, or the Moon's at the birth time when that is known."""
    if profile.birth_time is None:
        return profile.moon_sign
    return moonsign.moon_at_birth(profile.birth_date, profile.birth_time, profile.timezone, profile.utc_offset_minutes).sign


def personal_card_core(profile, day: date, lat: float, lon: float, tz: str) -> dict[str, Any]:
    """The card for a saved birth profile. With an exact birth time and place it is the full Level B card. Without
    either there is no lagna or dasha, so it is the Moon-sign (Level A) card."""
    if not profile.exact:
        return rashi_card_core(moon_sign_of(profile), day, lat, lon, tz)
    return profile_card_core(profile.birth_date, profile.birth_time, profile.latitude, profile.longitude,
                             profile.timezone, profile.utc_offset_minutes, day, lat, lon, tz)


def with_location(core: dict[str, Any], loc: DayLocation) -> dict[str, Any]:
    """Attach the location without touching the cached dict."""
    return {**core, "location": {
        "latitude": loc.latitude, "longitude": loc.longitude, "timezone": loc.timezone,
        "place_name": loc.place_name, "source": loc.source,
    }}
