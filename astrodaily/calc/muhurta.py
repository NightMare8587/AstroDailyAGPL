"""Good days and times (muhurta) for a task, from the panchang of a place.

For each 15-minute step between sunrise and sunset the Sun, Moon and weekday are checked against a short rule set
for the task. A step is **ruled out** by a ban (a day or tithi the sources agree to avoid, or a bad part of the day:
Rahu Kaal, Yamaganda, Gulika, a bad choghadiya). The steps that are left are scored one point
each for a favourable weekday, tithi, nakshatra and choghadiya. A day's rating is its best step; its windows are the
stretches of steps with that score.

Draft: the rule sets below keep only what at least two sources agreed on (see docs/muhurta.md for the sources, the
conflicts and what was left out). A Jyotish reviewer has to approve them. Nothing here uses the person's own chart.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from . import ephem, names, zodiac
from .festivals import _Months
from .panchang import _nakshatra_index, _tithi_index, compute_panchang, tithi_name

STEP = timedelta(minutes=15)
MIN_WINDOW = timedelta(minutes=30)
MAX_WINDOWS = 3
RIKTA = frozenset({4, 9, 14, 19, 24, 29})  # tithi numbers 1..30: the 4th, 9th and 14th of each paksha
GOOD_TITHIS = frozenset({2, 3, 5, 7, 10})  # Shukla Dwitiya, Tritiya, Panchami, Saptami, Dashami
GOOD_CHOGHADIYA = frozenset({"Amrit", "Shubh", "Labh"})
BAD_CHOGHADIYA = frozenset({"Udveg", "Kaal", "Rog"})
WED_THU_FRI = frozenset({3, 4, 5})  # weekdays counted from Sunday = 0
TUE_SAT = frozenset({2, 6})

# Nakshatra numbers 0..26 (Ashwini = 0)
ASHWINI, ROHINI, MRIGASHIRA, PUNARVASU, PUSHYA = 0, 3, 4, 6, 7
UTTARA_PHALGUNI, HASTA, CHITRA, SWATI, ANURADHA = 11, 12, 13, 14, 16
UTTARA_ASHADHA, SHRAVANA, DHANISHTA, UTTARA_BHADRAPADA, REVATI = 20, 21, 22, 25, 26

Rating = Literal["best", "good", "okay", "avoid"]


@dataclass(frozen=True)
class Task:
    id: str
    good_weekdays: frozenset[int]
    poor_weekdays: frozenset[int]
    good_nakshatras: frozenset[int]
    nakshatra_required: bool = False  # only a favourable nakshatra will do (Drik Panchang's rule for these tasks)
    rikta: bool = False      # the 4th, 9th and 14th tithis are avoided
    adhika: bool = False     # the extra lunar month is avoided
    pitru: bool = False      # Pitru Paksha is avoided
    chaturmas: bool = False  # Devshayani to Prabodhini Ekadashi is avoided
    kharmas: bool = False    # Sun in Sagittarius or Pisces is avoided
    asta: bool = False       # Venus or Jupiter set (combust) is avoided


TASKS: dict[str, Task] = {t.id: t for t in (
    Task("travel", WED_THU_FRI, TUE_SAT,
         frozenset({ASHWINI, MRIGASHIRA, PUNARVASU, HASTA, ANURADHA, REVATI}), rikta=True, pitru=True),
    Task("business", WED_THU_FRI,
         frozenset(), frozenset({ROHINI, PUSHYA, HASTA, CHITRA, SWATI, MRIGASHIRA, ANURADHA, REVATI}), pitru=True),
    Task("vehicle", WED_THU_FRI, TUE_SAT,
         frozenset({ASHWINI, MRIGASHIRA, PUNARVASU, PUSHYA, HASTA, CHITRA, ANURADHA, SHRAVANA, DHANISHTA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, pitru=True),
    Task("housewarming", WED_THU_FRI, frozenset({2}),
         frozenset({ROHINI, MRIGASHIRA, UTTARA_PHALGUNI, CHITRA, ANURADHA, UTTARA_ASHADHA, UTTARA_BHADRAPADA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, chaturmas=True, kharmas=True, asta=True),
    Task("property", WED_THU_FRI, TUE_SAT,
         frozenset({ROHINI, UTTARA_PHALGUNI, UTTARA_ASHADHA, UTTARA_BHADRAPADA, MRIGASHIRA, ANURADHA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, pitru=True),
)}

# Why a day is avoided, in English and Hindi.
AVOID_TEXT: dict[str, tuple[str, str]] = {
    "amavasya": ("Amavasya (new moon) is avoided", "अमावस्या वर्जित है"),
    "rikta": ("A Rikta tithi (4th, 9th or 14th) is avoided", "रिक्ता तिथि (चतुर्थी, नवमी, चतुर्दशी) वर्जित है"),
    "nakshatra": ("No favourable nakshatra during the day", "दिन में कोई शुभ नक्षत्र नहीं है"),
    "weekday": ("This weekday is avoided for it", "इस काम के लिए यह वार वर्जित है"),
    "adhika": ("The extra (adhika) month is avoided", "अधिक मास वर्जित है"),
    "pitru": ("Pitru Paksha is avoided", "पितृ पक्ष वर्जित है"),
    "chaturmas": ("Chaturmas (Devshayani to Prabodhini Ekadashi) is avoided", "चातुर्मास (देवशयनी से प्रबोधिनी एकादशी) वर्जित है"),
    "kharmas": ("Kharmas (Sun in Sagittarius or Pisces) is avoided", "खरमास (सूर्य धनु या मीन में) वर्जित है"),
    "asta": ("Venus or Jupiter is set (asta)", "शुक्र या गुरु अस्त है"),
    "times": ("No clean time is left in the day", "दिन में कोई शुद्ध समय नहीं बचता"),
}


@dataclass(frozen=True)
class Reason:
    en: str
    hi: str


@dataclass(frozen=True)
class MuhurtaWindow:
    start: datetime
    end: datetime
    score: int
    reasons: list[Reason]


@dataclass
class MuhurtaDay:
    date: date
    rating: Rating
    windows: list[MuhurtaWindow] = field(default_factory=list)
    avoid: list[Reason] = field(default_factory=list)


def _good_reasons(vara: int, tithi: int, nak: int, choghadiya: str | None, task: Task) -> list[Reason]:
    out: list[Reason] = []
    if vara in task.good_weekdays:
        en, hi = names.VARA[vara]
        out.append(Reason(f"{en} is a favourable day", f"{hi} शुभ दिन है"))
    if tithi in GOOD_TITHIS:
        t_en, t_hi, _ = tithi_name(tithi - 1)
        out.append(Reason(f"Shukla {t_en} is favourable", f"शुक्ल {t_hi} शुभ है"))
    if nak in task.good_nakshatras:
        n_en, n_hi = names.NAKSHATRA[nak]
        out.append(Reason(f"{n_en} nakshatra is favourable", f"{n_hi} नक्षत्र शुभ है"))
    if choghadiya in GOOD_CHOGHADIYA:
        c = next(x for x in names.CHOGHADIYA_CYCLE if x[0] == choghadiya)
        out.append(Reason(f"{c[0]} choghadiya", f"{c[1]} चौघड़िया"))
    return out


def _combust(sun: float, planet: float, limit: float) -> bool:
    d = abs(sun - planet) % 360.0
    return min(d, 360.0 - d) <= limit


def _in_chaturmas(month: int, tithi: int) -> bool:
    """From Ashadha Shukla Ekadashi up to (not including) Kartika Shukla Ekadashi, counted in amanta months."""
    return (4, 10) <= (month, tithi - 1) < (8, 10)


def evaluate_day(task: Task, day: date, lat: float, lon: float, tz_name: str, months: _Months | None = None) -> MuhurtaDay:
    months = months or _Months()
    pan = compute_panchang(day, lat, lon, tz_name)
    sunrise, sunset = pan["sunrise"], pan["sunset"]
    vara = (day.weekday() + 1) % 7
    kaals = [(pan[k].start, pan[k].end, k) for k in ("rahu_kaal", "yamaganda", "gulika_kaal")]
    slots = [s for s in pan["choghadiya"] if s.start < sunset and s.end > sunrise]

    jd_rise = ephem.datetime_to_jd(sunrise)
    sun_lon = ephem.sidereal_longitude(jd_rise, ephem.SUN)
    asta = task.asta and (_combust(sun_lon, ephem.sidereal_longitude(jd_rise, ephem.VENUS), 10.0)
                          or _combust(sun_lon, ephem.sidereal_longitude(jd_rise, ephem.JUPITER), 11.0))

    hard: set[str] = set()      # reasons a step is ruled out for the day's sake
    usable: list[tuple[datetime, datetime, int, list[Reason]]] = []  # (start, end, score, reasons)
    t = sunrise
    while t + STEP <= sunset:
        mid = t + STEP / 2
        jd = ephem.datetime_to_jd(mid)
        tithi = _tithi_index(jd) + 1
        nak = _nakshatra_index(jd)
        month = months.at(jd)
        bans: set[str] = set()
        if tithi == 30:
            bans.add("amavasya")
        if task.rikta and tithi in RIKTA:
            bans.add("rikta")
        if task.nakshatra_required and nak not in task.good_nakshatras:
            bans.add("nakshatra")
        if vara in task.poor_weekdays:
            bans.add("weekday")
        if task.adhika and month.adhika:
            bans.add("adhika")
        if task.pitru and month.number == 6 and not month.adhika and tithi > 15:
            bans.add("pitru")  # the dark half of Bhadrapada (amanta), which follows Bhadrapada Purnima
        if task.chaturmas and _in_chaturmas(month.number, tithi):
            bans.add("chaturmas")
        if task.kharmas and zodiac.sign_of(ephem.sidereal_longitude(jd, ephem.SUN)) in (9, 12):
            bans.add("kharmas")
        if asta:
            bans.add("asta")
        hard |= bans
        if not bans:
            chog = next((s.en for s in slots if s.start <= mid < s.end), None)
            blocked = (chog in BAD_CHOGHADIYA) or any(a < t + STEP and b > t for a, b, _ in kaals)
            if not blocked:
                reasons = _good_reasons(vara, tithi, nak, chog, task)
                usable.append((t, t + STEP, len(reasons), reasons))
        t += STEP

    if not usable:
        if hard:
            return MuhurtaDay(day, "avoid", avoid=[Reason(*AVOID_TEXT[k]) for k in sorted(hard)])
        return MuhurtaDay(day, "okay")

    best = max(s for _, _, s, _ in usable)
    windows: list[MuhurtaWindow] = []
    for start, end, score, reasons in usable:
        if score != best:
            continue
        if windows and windows[-1].end == start and windows[-1].score == score:
            windows[-1] = MuhurtaWindow(windows[-1].start, end, score, windows[-1].reasons)
        else:
            windows.append(MuhurtaWindow(start, end, score, reasons))
    windows = [w for w in windows if w.end - w.start >= MIN_WINDOW]
    windows = sorted(sorted(windows, key=lambda w: w.start - w.end)[:MAX_WINDOWS], key=lambda w: w.start)
    rating: Rating = "best" if best >= 3 else "good" if best == 2 else "okay"
    return MuhurtaDay(day, rating, windows)


def evaluate_range(task_id: str, first: date, days: int, lat: float, lon: float, tz_name: str) -> list[MuhurtaDay]:
    task = TASKS[task_id]
    ZoneInfo(tz_name)  # fail early on a bad zone
    months = _Months()
    return [evaluate_day(task, first + timedelta(days=n), lat, lon, tz_name, months) for n in range(days)]
