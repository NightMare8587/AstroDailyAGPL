"""The sky ahead: sign changes, retrograde turns and new and full moons, the same for everyone (sidereal, Lahiri).
What an event means for one person (the house it falls in, counted from their Moon sign) is added in ``meaning``."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal

from ..calc import ephem, transits, zodiac

# Planets whose sign changes are listed. The Moon changes sign every two days (noise) and Ketu always moves with Rahu.
INGRESS_PLANETS = ("Sun", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu")
Kind = Literal["ingress", "retrograde", "direct", "new_moon", "full_moon"]


@dataclass(frozen=True)
class SkyEvent:
    kind: Kind
    planet: str | None  # None for a new or full moon
    when: datetime      # UTC
    sign: int           # the sign it is in after the event (for a lunation: the Moon's sign)

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.planet or 'Moon'}:{self.when:%Y%m%dT%H%M}"


def _elongation(jd: float) -> float:
    """How far the Moon is ahead of the Sun, 0..360 (0 = new moon, 180 = full moon)."""
    return (ephem.sidereal_longitude(jd, ephem.MOON) - ephem.sidereal_longitude(jd, ephem.SUN)) % 360.0


def _lunations(start: datetime, end: datetime) -> list[SkyEvent]:
    out: list[SkyEvent] = []
    jd0, jd1 = ephem.datetime_to_jd(start), ephem.datetime_to_jd(end)
    step = 0.25
    lo = jd0
    prev = _elongation(lo)
    while lo < jd1:
        hi = min(lo + step, jd1)
        cur = _elongation(hi)
        # the Moon gains ~12 deg a day on the Sun, so in 6 hours it moves ~3 deg: it cannot skip 0 or 180
        for target, kind in ((0.0, "new_moon"), (180.0, "full_moon")):
            crossed = (prev > 330 and cur < 30) if target == 0 else (prev < 180 <= cur)
            if not crossed:
                continue
            b_lo, b_hi = lo, hi
            for _ in range(24):
                mid = (b_lo + b_hi) / 2.0
                e = _elongation(mid)
                before = (e > 180) if target == 0 else (e < 180)
                if before:
                    b_lo = mid
                else:
                    b_hi = mid
            when = ephem.jd_to_datetime(b_hi, timezone.utc)
            if start <= when <= end:
                sign = zodiac.sign_of(ephem.sidereal_longitude(b_hi, ephem.MOON))
                out.append(SkyEvent(kind, None, when, sign))  # type: ignore[arg-type]
        prev, lo = cur, hi
    return out


def _ingresses(start: datetime, end: datetime) -> list[SkyEvent]:
    out: list[SkyEvent] = []
    for planet in INGRESS_PLANETS:
        after = start
        while after < end:
            ing = transits.next_ingress(planet, after, (end - after).total_seconds() / 86400)
            if ing is None or ing.when > end:
                break
            out.append(SkyEvent("ingress", planet, ing.when, ing.to_sign))
            after = ing.when + timedelta(seconds=1)
    return out


def _stations(start: datetime, end: datetime) -> list[SkyEvent]:
    out: list[SkyEvent] = []
    for planet in transits.STATION_PLANETS:
        after = start
        while after < end:
            st = transits.next_station(planet, after, (end - after).total_seconds() / 86400)
            if st is None or st.when > end:
                break
            out.append(SkyEvent("retrograde" if st.retrograde else "direct", planet, st.when, transits.sign_at(planet, st.when)))
            after = st.when + timedelta(hours=1)
    return out


@lru_cache(maxsize=8)
def _between(start: datetime, end: datetime) -> tuple[SkyEvent, ...]:
    return tuple(sorted(_ingresses(start, end) + _stations(start, end) + _lunations(start, end), key=lambda e: e.when))


def upcoming(now: datetime, days: int = 60) -> list[SkyEvent]:
    """Every event from ``now`` for ``days`` days, soonest first. The window starts on the hour so the work is shared
    by everyone asking in that hour."""
    start = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    out = [e for e in _between(start, start + timedelta(days=days)) if e.when >= now]
    return out
