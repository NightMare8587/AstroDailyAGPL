"""Upcoming Hindu fast dates and home-city timings (Ekadashi, Pradosh, Sankashti, Purnima).

Rules used here and where traditions differ. They follow the main date Drik Panchang
publishes and are checked against it for 2026-2028 (see tests/test_fasts.py):
- Ekadashi (tithi 11 Shukla / 26 Krishna, 0-based 10 / 25):
  Smarta rule. Vaishnava (Gaudiya / ISKCON) dates can be a day later and are not shown.
  1. The day with Ekadashi at sunrise.
  2. When Ekadashi covers two consecutive sunrises, the second day.
  3. When Ekadashi covers one sunrise but no sunrise falls in Dwadashi (kshaya Dwadashi),
     the day before.
  4. When no sunrise falls in Ekadashi, the day on which it starts.
  - Ekadashi Parana window (on D+1, the morning after the fast):
    Parana cannot begin before sunrise or before Hari Vasara ends (the first 1/4 of Dwadashi).
    Letting daytime = next_sunset - next_sunrise split into 5 equal parts:
    - Pratah Kaal = [next_sunrise, next_sunrise + daytime/5] (preferred window).
    - Madhyahna = [next_sunrise + 2*daytime/5, next_sunrise + 3*daytime/5] (avoided for Parana).
    - Aparahna = [next_sunrise + 3*daytime/5, next_sunrise + 4*daytime/5].
    When earliest = max(next_sunrise, hari_vasara_end) falls inside Pratah Kaal, Parana is
    [earliest, min(dwadashi_end, pratah_end)]. When Hari Vasara ends at or after Pratah Kaal,
    Drik Panchang defers Parana past Madhyahna into Aparahna:
    [max(earliest, madhyahna_end), min(dwadashi_end, aparahna_end)] (or [earliest, dwadashi_end]
    if Dwadashi ends before Madhyahna ends). If Dwadashi ends before next sunrise (rare kshaya
    Dwadashi), parana_end is None (broken right after sunrise).
- Pradosh (tithi 13 Shukla / 28 Krishna, 0-based 12 / 27):
  Pradosh Kaal is the first 1/5th of the night. Observed on the evening where Trayodashi
  covers the most of it; the window shown is that overlap.
- Sankashti Chaturthi (Krishna Chaturthi, 1-based 19 / 0-based 18):
  Observed on the day Krishna Chaturthi prevails at moonrise (Chandrodaya-vyapini), taking
  the first day if two consecutive moonrises match, or falling back to sunset/sunrise if skipped
  at moonrise. Shows local moonrise time, which can be after midnight far from the equator.
- Purnima (Shukla 15, 0-based 14):
  The fast (Purnima Vrat) is on the day Purnima is running in the afternoon (Aparahna,
  probed at 70% of daytime). This can be the day before the calendar's full-moon day.
  Shows local moonrise time.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import ephem
from .panchang import NOMINAL_SUNRISE, _find_change, _tithi_index

FAST_KINDS: tuple[str, ...] = ("ekadashi", "pradosh", "sankashti", "purnima")
_APARAHNA_PART = 0.7  # fraction of daytime

FAST_NAMES: dict[str, dict[str, tuple[str, str]]] = {
    "ekadashi": {
        "shukla": ("Shukla Ekadashi", "शुक्ल एकादशी"),
        "krishna": ("Krishna Ekadashi", "कृष्ण एकादशी"),
    },
    "pradosh": {
        "shukla": ("Shukla Pradosh", "शुक्ल प्रदोष"),
        "krishna": ("Krishna Pradosh", "कृष्ण प्रदोष"),
    },
    "sankashti": {
        "krishna": ("Sankashti Chaturthi", "संकष्टी चतुर्थी"),
    },
    "purnima": {
        "shukla": ("Purnima", "पूर्णिमा"),
    },
}


@dataclass(frozen=True)
class FastWindow:
    start: datetime
    end: datetime | None = None


@dataclass(frozen=True)
class FastDay:
    kind: str
    date: date
    paksha: str
    name_en: str
    name_hi: str
    parana: FastWindow | None = None
    moonrise: datetime | None = None
    pradosh_kaal: FastWindow | None = None


@dataclass(frozen=True)
class _DaySky:
    jd_rise: float
    jd_set: float
    jd_next_rise: float
    jd_moonrise: float | None
    t_rise: int
    t_set: int
    t_moonrise: int | None
    real: bool = True  # False near the poles, on a day without a sunrise or sunset: it runs from 6 to 6 instead


def normalize_fast_kinds(kinds: list[str] | set[str] | tuple[str, ...] | str | None) -> list[str]:
    """Return canonical ordered fast keys from a list or comma-separated string."""
    if kinds is None:
        return []
    raw = kinds.split(",") if isinstance(kinds, str) else kinds
    wanted = {k.strip().lower() for k in raw if k and k.strip()}
    return [k for k in FAST_KINDS if k in wanted]


def _moonrise_between(jd_rise: float, jd_next_rise: float, lat: float, lon: float) -> float | None:
    """The moonrise of a day that runs from sunrise to sunrise. Far north in spring and summer (Britain, Canada) the
    Moon can rise after midnight; that still belongs to the evening before, as Drik Panchang lists it."""
    try:
        jd_mr = ephem.next_moonrise(jd_rise, lat, lon)
    except ValueError:
        return None
    return jd_mr if jd_mr < jd_next_rise else None


def _day_sky(day: date, lat: float, lon: float, tz: ZoneInfo) -> _DaySky:
    mid = datetime(day.year, day.month, day.day, tzinfo=tz)
    try:
        jd_rise = ephem.next_sunrise(ephem.datetime_to_jd(mid), lat, lon)
        jd_set = ephem.next_sunset(jd_rise, lat, lon)
        jd_next_rise = ephem.next_sunrise(jd_set, lat, lon)
        real = ephem.jd_to_datetime(jd_rise, tz).date() == day
    except ephem.NoRiseOrSet:
        real = False
    if not real:
        jd_rise = ephem.datetime_to_jd(datetime.combine(day, NOMINAL_SUNRISE, tzinfo=tz))
        jd_set, jd_next_rise = jd_rise + 0.5, jd_rise + 1.0
    jd_mr = _moonrise_between(jd_rise, jd_next_rise, lat, lon)
    return _DaySky(
        jd_rise=jd_rise,
        jd_set=jd_set,
        jd_next_rise=jd_next_rise,
        jd_moonrise=jd_mr,
        t_rise=_tithi_index(jd_rise),
        t_set=_tithi_index(jd_set),
        t_moonrise=_tithi_index(jd_mr) if jd_mr is not None else None,
        real=real,
    )


def _find_start(target: int, jd_ref: float, max_days: float = 2.0) -> float:
    """Backward search for when tithi ``target`` began around ``jd_ref``."""
    step = 1.0 / 48.0
    t = jd_ref
    if _tithi_index(t) != target:
        # Advance into target if jd_ref is just before it starts.
        limit = jd_ref + max_days
        while _tithi_index(t) != target and t < limit:
            t += step
    hi = t
    lo = hi - step
    limit = hi - max_days
    while _tithi_index(lo) == target and lo > limit:
        hi = lo
        lo -= step
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if _tithi_index(mid) == target:
            hi = mid
        else:
            lo = mid
    return hi


def _ekadashi_parana(sky_day: _DaySky, sky_next: _DaySky, target: int, tz: ZoneInfo) -> FastWindow | None:
    if not sky_next.real:
        return None  # it is counted from the next sunrise
    # Locate the Ekadashi tithi interval active on day `d`.
    jd_in = sky_day.jd_rise
    if sky_day.t_rise != target:
        # Skipped at sunrise: Ekadashi started after sky_day.jd_rise.
        jd_in = _find_start(target, sky_day.jd_rise + 0.25) + 1e-4
    ek_end = _find_change(_tithi_index, jd_in)
    dw_end = _find_change(_tithi_index, ek_end + 1e-4)
    hari_vasara_end = ek_end + 0.25 * (dw_end - ek_end)

    next_sunrise = ephem.jd_to_datetime(sky_next.jd_rise, tz)
    next_sunset = ephem.jd_to_datetime(sky_next.jd_set, tz)
    hv_dt = ephem.jd_to_datetime(hari_vasara_end, tz)
    dw_end_dt = ephem.jd_to_datetime(dw_end, tz)

    if dw_end_dt <= next_sunrise:
        return FastWindow(start=next_sunrise, end=None)

    fifth = (next_sunset - next_sunrise) / 5
    pratah_end = next_sunrise + fifth
    madhyahna_end = next_sunrise + fifth * 3
    aparahna_end = next_sunrise + fifth * 4

    earliest = max(next_sunrise, hv_dt)
    if earliest < pratah_end:
        return FastWindow(start=earliest, end=min(dw_end_dt, pratah_end))
    if dw_end_dt > madhyahna_end:
        return FastWindow(start=max(earliest, madhyahna_end), end=min(dw_end_dt, aparahna_end))
    return FastWindow(start=earliest, end=dw_end_dt)


def _tithi_spans(jd_from: float, jd_to: float, targets: tuple[int, ...]):
    """Yield ``(tithi, start, end)`` for each of ``targets`` starting between the two moments."""
    t = jd_from
    while t < jd_to:
        start = _find_change(_tithi_index, t)
        tithi = _tithi_index(start + 1e-4)
        if tithi in targets:
            yield tithi, start, _find_change(_tithi_index, start + 1e-3)
        t = start + 0.5  # the shortest tithi is longer than this


def _kaal_end(sky: _DaySky) -> float:
    return sky.jd_set + (sky.jd_next_rise - sky.jd_set) / 5


def _pradosh_day(skies: dict[date, _DaySky], start: float, end: float) -> tuple[date, float]:
    """The evening whose Pradosh Kaal holds most of ``start..end``, and that overlap in days."""

    def overlap(d: date) -> float:
        return max(0.0, min(end, _kaal_end(skies[d])) - max(start, skies[d].jd_set))

    best = max(skies, key=overlap)
    if overlap(best) == 0.0:  # tithi fell wholly between two evenings
        best = next((d for d in skies if skies[d].jd_set >= end), best)
    return best, overlap(best)


def _purnima_day(skies: dict[date, _DaySky], start: float, end: float) -> date | None:
    for d, sky in skies.items():
        if start <= sky.jd_rise + _APARAHNA_PART * (sky.jd_set - sky.jd_rise) < end:
            return d
    return next((d for d, sky in skies.items() if sky.jd_next_rise > start), None)


def _make_fast(kind: str, day: date, paksha: str, **kwargs) -> FastDay:
    en, hi = FAST_NAMES[kind][paksha]
    return FastDay(kind=kind, date=day, paksha=paksha, name_en=en, name_hi=hi, **kwargs)


def upcoming_fasts(
    first: date,
    last: date,
    lat: float,
    lon: float,
    tz_name: str,
    kinds: set[str] | list[str] | tuple[str, ...] | None = None,
) -> list[FastDay]:
    """All fasts of ``kinds`` (default: all four) falling on ``first..last`` (inclusive) at ``lat, lon``."""
    selected = set(normalize_fast_kinds(kinds) if kinds is not None else FAST_KINDS)
    if not selected or last < first:
        return []
    tz = ZoneInfo(tz_name)
    scan_start = first - timedelta(days=2)
    scan_end = last + timedelta(days=2)
    days = [scan_start + timedelta(days=n) for n in range((scan_end - scan_start).days + 1)]
    skies = {d: _day_sky(d, lat, lon, tz) for d in days}

    out: list[FastDay] = []

    if "ekadashi" in selected:
        for i in range(1, len(days) - 1):
            prev_d, d, next_d = days[i - 1], days[i], days[i + 1]
            t_r, t_r_next = skies[d].t_rise, skies[next_d].t_rise
            for target in (10, 25):
                if t_r == target:
                    if t_r_next == target:
                        continue  # covers two sunrises: the second day is taken
                    second = skies[prev_d].t_rise == target
                    dwadashi_at_sunrise = t_r_next == target + 1
                    day = d if second or dwadashi_at_sunrise else prev_d
                else:
                    span = (t_r_next - t_r) % 30
                    if t_r_next == target or not 0 < (target - t_r) % 30 < span:
                        continue
                    day = d  # no sunrise falls in Ekadashi
                if first <= day <= last:
                    paksha = "shukla" if target == 10 else "krishna"
                    parana = _ekadashi_parana(skies[day], skies[day + timedelta(days=1)], target, tz)
                    out.append(_make_fast("ekadashi", day, paksha, parana=parana))

    jd_from, jd_to = skies[scan_start].jd_rise, skies[scan_end].jd_rise

    if "pradosh" in selected:
        for target, start, end in _tithi_spans(jd_from, jd_to, (12, 27)):
            d, shared = _pradosh_day(skies, start, end)
            if first <= d <= last:
                sky = skies[d]
                window = (max(start, sky.jd_set), min(end, _kaal_end(sky))) if shared else (sky.jd_set, _kaal_end(sky))
                paksha = "shukla" if target == 12 else "krishna"
                kaal = FastWindow(*(ephem.jd_to_datetime(jd, tz) for jd in window))
                out.append(_make_fast("pradosh", d, paksha, pradosh_kaal=kaal if sky.real else None))

    if "sankashti" in selected:
        sk_primary = {d for d in days[1:-1] if skies[d].t_moonrise == 18}
        for i in range(1, len(days) - 1):
            d, prev_d = days[i], days[i - 1]
            if d in sk_primary:
                picked = prev_d not in sk_primary
            else:
                has_t = skies[d].t_set == 18 or skies[d].t_rise == 18
                prev_t = skies[prev_d].t_set == 18 or skies[prev_d].t_rise == 18
                picked = has_t and not prev_t and prev_d not in sk_primary and (d + timedelta(days=1)) not in sk_primary
            if picked and first <= d <= last:
                mr_jd = skies[d].jd_moonrise
                mr_dt = ephem.jd_to_datetime(mr_jd, tz) if mr_jd is not None else None
                out.append(_make_fast("sankashti", d, "krishna", moonrise=mr_dt))

    if "purnima" in selected:
        for _, start, end in _tithi_spans(jd_from, jd_to, (14,)):
            d = _purnima_day(skies, start, end)
            if d is not None and first <= d <= last:
                mr_jd = skies[d].jd_moonrise
                mr_dt = ephem.jd_to_datetime(mr_jd, tz) if mr_jd is not None else None
                out.append(_make_fast("purnima", d, "shukla", moonrise=mr_dt))

    out.sort(key=lambda f: (f.date, FAST_KINDS.index(f.kind)))
    return out
