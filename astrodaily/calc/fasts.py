"""Upcoming Hindu fast dates and home-city timings (Ekadashi, Pradosh, Sankashti, Purnima).

Rules used here and where traditions differ:
- Ekadashi (tithi 11 Shukla / 26 Krishna, 0-based 10 / 25):
  Follows the Smarta / udaya-tithi rule:
  1. A day is observed when Ekadashi is active at sunrise.
  2. When Ekadashi spans two consecutive sunrises, if the first day still has Dashami at Arunodaya
     (96 minutes / 2 muhurtas before sunrise, "Dashami-viddha"), both Smarta and Vaishnava
     traditions move the fast to the second day; otherwise Smarta keeps the first pure sunrise
     while Vaishnava (Gaudiya / ISKCON) generally keeps the second sunrise.
  3. When Ekadashi starts after sunrise on day D and ends before sunrise on day D+1 (kshaya /
     skipped at sunrise), Smarta observes day D whereas Vaishnava observes day D+1.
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
  Observed on the day Trayodashi prevails during Pradosh Kaal (tested at sunset + 36 min,
  taking the first day if two consecutive evenings match, or the sunset/daytime day if skipped).
  Pradosh Kaal window shown is the first 1/5th of the night (sunset to sunset + night/5,
  approx. 2h 24m at equinox), intersected with the Trayodashi tithi.
- Sankashti Chaturthi (Krishna Chaturthi, 1-based 19 / 0-based 18):
  Observed on the day Krishna Chaturthi prevails at moonrise (Chandrodaya-vyapini), taking
  the first day if two consecutive moonrises match, or falling back to sunset/sunrise if skipped
  at moonrise. Shows local moonrise time.
- Purnima (Shukla 15, 0-based 14):
  Follows Udaya-tithi (active at sunrise, matching the app's calendar full-moon marker; taking
  the first day on a two-sunrise overlap, or the evening/moonrise day if skipped at sunrise).
  Note: Satyanarayana / Purnima Vrat in some regions follows Pradosh/moonrise-vyapini (evening
  before) when Purnima ends before sunset on the Udaya day. Shows local moonrise time.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import ephem
from .panchang import _find_change, _tithi_index

FAST_KINDS: tuple[str, ...] = ("ekadashi", "pradosh", "sankashti", "purnima")
_ARUNODAYA_DAYS = 96.0 / 1440.0
_PRADOSH_PROBE_DAYS = 36.0 / 1440.0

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
    t_arunodaya: int
    t_set: int
    t_pradosh: int
    t_moonrise: int | None


def normalize_fast_kinds(kinds: list[str] | set[str] | tuple[str, ...] | str | None) -> list[str]:
    """Return canonical ordered fast keys from a list or comma-separated string."""
    if kinds is None:
        return []
    raw = kinds.split(",") if isinstance(kinds, str) else kinds
    wanted = {k.strip().lower() for k in raw if k and k.strip()}
    return [k for k in FAST_KINDS if k in wanted]


def _moonrise_on(day: date, lat: float, lon: float, tz: ZoneInfo) -> float | None:
    mid = datetime(day.year, day.month, day.day, tzinfo=tz)
    try:
        jd_mr = ephem.next_moonrise(ephem.datetime_to_jd(mid), lat, lon)
    except ValueError:
        return None
    dt = ephem.jd_to_datetime(jd_mr, tz)
    return jd_mr if dt.date() == day else None


def _day_sky(day: date, lat: float, lon: float, tz: ZoneInfo) -> _DaySky:
    mid = datetime(day.year, day.month, day.day, tzinfo=tz)
    jd_rise = ephem.next_sunrise(ephem.datetime_to_jd(mid), lat, lon)
    jd_set = ephem.next_sunset(jd_rise, lat, lon)
    jd_next_rise = ephem.next_sunrise(jd_set, lat, lon)
    jd_mr = _moonrise_on(day, lat, lon, tz)
    return _DaySky(
        jd_rise=jd_rise,
        jd_set=jd_set,
        jd_next_rise=jd_next_rise,
        jd_moonrise=jd_mr,
        t_rise=_tithi_index(jd_rise),
        t_arunodaya=_tithi_index(jd_rise - _ARUNODAYA_DAYS),
        t_set=_tithi_index(jd_set),
        t_pradosh=_tithi_index(jd_set + _PRADOSH_PROBE_DAYS),
        t_moonrise=_tithi_index(jd_mr) if jd_mr is not None else None,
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


def _ekadashi_parana(sky_day: _DaySky, sky_next: _DaySky, target: int, tz: ZoneInfo) -> FastWindow:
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


def _pradosh_kaal(sky: _DaySky, target: int, tz: ZoneInfo) -> FastWindow:
    sunset = ephem.jd_to_datetime(sky.jd_set, tz)
    next_sunrise = ephem.jd_to_datetime(sky.jd_next_rise, tz)
    kaal_end = sunset + (next_sunrise - sunset) / 5
    if sky.t_pradosh == target:
        tr_start = ephem.jd_to_datetime(_find_start(target, sky.jd_set + _PRADOSH_PROBE_DAYS), tz)
        tr_end = ephem.jd_to_datetime(_find_change(_tithi_index, sky.jd_set + _PRADOSH_PROBE_DAYS), tz)
        start = max(sunset, tr_start)
        end = min(kaal_end, tr_end)
        if end > start:
            return FastWindow(start=start, end=end)
    return FastWindow(start=sunset, end=kaal_end)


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
        candidates: set[tuple[date, int]] = set()
        for i in range(1, len(days) - 1):
            d, d_next = days[i], days[i + 1]
            t_r, t_r_next = skies[d].t_rise, skies[d_next].t_rise
            for target in (10, 25):
                if t_r == target:
                    candidates.add((d, target))
                elif t_r != target and t_r_next != target:
                    span = (t_r_next - t_r) % 30
                    if span >= 2 and 0 < ((target - t_r) % 30) < span:
                        candidates.add((d, target))
        for d, target in sorted(candidates):
            if (d + timedelta(days=1), target) in candidates and skies[d].t_arunodaya != target:
                continue  # Dashami-viddha at Arunodaya when covering two sunrises -> next day
            if (d - timedelta(days=1), target) in candidates and skies[d - timedelta(days=1)].t_arunodaya == target:
                continue  # Previous sunrise was pure at Arunodaya -> Smarta keeps first day
            if first <= d <= last:
                paksha = "shukla" if target == 10 else "krishna"
                parana = _ekadashi_parana(skies[d], skies[d + timedelta(days=1)], target, tz)
                out.append(_make_fast("ekadashi", d, paksha, parana=parana))

    if "pradosh" in selected:
        pr_primary = {(d, skies[d].t_pradosh) for d in days[1:-1] if skies[d].t_pradosh in (12, 27)}
        for i in range(1, len(days) - 1):
            d = days[i]
            for target in (12, 27):
                picked = False
                if (d, target) in pr_primary:
                    picked = (d - timedelta(days=1), target) not in pr_primary
                else:
                    tp, tc = skies[days[i - 1]].t_pradosh, skies[d].t_pradosh
                    span = (tc - tp) % 30
                    picked = span >= 2 and 0 < ((target - tp) % 30) < span
                if picked and first <= d <= last:
                    paksha = "shukla" if target == 12 else "krishna"
                    out.append(_make_fast("pradosh", d, paksha, pradosh_kaal=_pradosh_kaal(skies[d], target, tz)))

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
        pu_primary = {d for d in days[1:-1] if skies[d].t_rise == 14}
        for i in range(1, len(days) - 1):
            d, prev_d = days[i], days[i - 1]
            if d in pu_primary:
                picked = prev_d not in pu_primary
            else:
                has_t = skies[d].t_set == 14 or skies[d].t_moonrise == 14
                prev_t = skies[prev_d].t_set == 14 or skies[prev_d].t_moonrise == 14
                picked = has_t and not prev_t and prev_d not in pu_primary and (d + timedelta(days=1)) not in pu_primary
            if picked and first <= d <= last:
                mr_jd = skies[d].jd_moonrise
                mr_dt = ephem.jd_to_datetime(mr_jd, tz) if mr_jd is not None else None
                out.append(_make_fast("purnima", d, "shukla", moonrise=mr_dt))

    out.sort(key=lambda f: (f.date, FAST_KINDS.index(f.kind)))
    return out
