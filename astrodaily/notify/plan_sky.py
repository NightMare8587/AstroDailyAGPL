"""What is really in the sky over a city at one moment, for the 3D sky messages: how high and which way.

Every function may raise (a place the ephemeris cannot handle, a bad value). The caller then skips the text.
"""
import math
from datetime import datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import swisseph as swe

from ..calc import ephem

# The planets a person can find without a telescope.
PLANETS = {"Mercury": swe.MERCURY, "Venus": swe.VENUS, "Mars": swe.MARS, "Jupiter": swe.JUPITER, "Saturn": swe.SATURN}
# J2000 right ascension and declination in degrees. The drift since then is far smaller than the height limits below.
STARS = {
    "lubdhak": (101.287, -16.716),    # Sirius
    "rohini": (68.980, 16.509),       # Aldebaran
    "krittika": (56.871, 24.105),     # Pleiades
    "ardra": (88.793, 7.407),         # Betelgeuse
    "dhruv": (37.955, 89.264),        # Polaris
}
UP_AT = 15.0        # degrees high: lower than this, buildings and haze hide it
DHRUV_UP_AT = 10.0  # Dhruv Tara never climbs higher than the city's latitude
NEAR_MOON = 6.0     # degrees
DIRECTIONS = ("north", "east", "south", "west")


def _direction(azimuth_from_south: float) -> str:
    bearing = (azimuth_from_south + 180.0) % 360.0  # Swiss Ephemeris counts from the south, westwards
    return DIRECTIONS[int((bearing + 45.0) // 90.0) % 4]


def _horizontal(jd: float, lat: float, lon: float, kind: int, a: float, b: float) -> tuple[float, str]:
    azimuth, altitude, _ = swe.azalt(jd, kind, (lon, lat, 0.0), 0.0, 10.0, (a, b, 1.0))
    return altitude, _direction(azimuth)


def _ecliptic(jd: float, body: int) -> tuple[float, float]:
    """Tropical longitude and latitude (what the horizon calculation needs)."""
    ephem._prepare()
    xx, _ = swe.calc_ut(jd, body, ephem._base_flags)
    return xx[0], xx[1]


def _apart(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    cos = math.sin(lat1) * math.sin(lat2) + math.cos(lat1) * math.cos(lat2) * math.cos(lon1 - lon2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def planets_up(at: datetime, lat: float, lon: float) -> dict[str, str]:
    """The naked-eye planets high enough to see, as planet: direction."""
    jd = ephem.datetime_to_jd(at)
    out = {}
    for name, body in PLANETS.items():
        altitude, direction = _horizontal(jd, lat, lon, swe.ECL2HOR, *_ecliptic(jd, body))
        if altitude >= UP_AT:
            out[name] = direction
    return out


def near_moon(at: datetime, up: dict[str, str]) -> list[str]:
    """Of the planets that are up, those the Moon is close to."""
    jd = ephem.datetime_to_jd(at)
    moon = _ecliptic(jd, swe.MOON)
    return [name for name in up if _apart(moon, _ecliptic(jd, PLANETS[name])) <= NEAR_MOON]


def star_up(star: str, at: datetime, lat: float, lon: float) -> str | None:
    """The direction to look in, or None when the star is too low."""
    altitude, direction = _horizontal(ephem.datetime_to_jd(at), lat, lon, swe.EQU2HOR, *STARS[star])
    return direction if altitude >= (DHRUV_UP_AT if star == "dhruv" else UP_AT) else None


@lru_cache(maxsize=2048)
def sunset(day, lat: float, lon: float, tz: str) -> datetime | None:
    """Local sunset of the day, or None where the Sun does not set."""
    zone = ZoneInfo(tz)
    noon = datetime.combine(day, time(12, 0), tzinfo=zone)
    try:
        at = ephem.jd_to_datetime(ephem.next_sunset(ephem.datetime_to_jd(noon), lat, lon), zone)
    except ephem.NoRiseOrSet:
        return None
    return at if at - noon < timedelta(hours=20) else None
