"""Good days and times (muhurta) for a task, from the panchang of a place.

The day from sunrise to sunset is cut wherever something changes (the tithi, the nakshatra, the Sun's sign, a choghadiya,
Rahu Kaal, Yamaganda, Gulika) and each stretch is checked against a short rule set for the task. A stretch is **ruled
out** by a ban (a day or tithi the sources agree to avoid, or a bad part of the day: Rahu Kaal, Yamaganda, Gulika, a bad
choghadiya). The stretches that are left are scored one point each for a favourable weekday, tithi, nakshatra and
choghadiya. A day's rating is its best stretch; its windows are the neighbouring stretches with that score, to the
minute.

Draft: the rule sets below keep only what at least two sources agreed on (see docs/muhurta.md for the sources, the
conflicts and what was left out). A Jyotish reviewer has to approve them. Travel can also use the direction of the
journey and the person's own birth star (Tara Bala); nothing else here uses the person's chart.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from . import ephem, names, zodiac
from .festivals import _Months
from .panchang import _find_change, _nakshatra_index, _tithi_index, daily_panchang, tithi_name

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
MULA, PURVA_ASHADHA, PURVA_BHADRAPADA = 18, 19, 24
MAGHA = 9

# Disha Shool: the directions a weekday is avoided for a journey (Sunday = 0). Sources: astromedha and vedicbirth give the
# whole table, dekhopanchang the East-Saturday, South-Thursday and West-Sunday examples, Muhurta Cintamani 11.10 the same.
DIRECTIONS = ("east", "south", "west", "north")
DISHA_SHOOL: dict[str, frozenset[int]] = {
    "east": frozenset({1, 6}), "south": frozenset({4}), "west": frozenset({0, 5}), "north": frozenset({2, 3}),
}
# Tara Bala: the Moon's nakshatra counted from the birth star, in nines (1 Janma .. 9 Parama Mitra). For a journey the
# 1st, 3rd, 5th and 7th are unfavourable (Muhurta Cintamani 11.8 and dekhopanchang's travel module).
BAD_TARA = frozenset({1, 3, 5, 7})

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
    disha: bool = False      # the direction of the journey matters (Disha Shool)
    tara: bool = False       # the person's birth star is checked (Tara Bala), when it is known


TASKS: dict[str, Task] = {t.id: t for t in (
    Task("travel", WED_THU_FRI, TUE_SAT,
         frozenset({ASHWINI, MRIGASHIRA, PUNARVASU, PUSHYA, HASTA, ANURADHA, SHRAVANA, DHANISHTA, REVATI}),
         rikta=True, pitru=True, disha=True, tara=True),
    Task("business", WED_THU_FRI, frozenset({2}),
         frozenset({ROHINI, PUSHYA, HASTA, CHITRA, SWATI, MRIGASHIRA, ANURADHA, REVATI}), rikta=True, pitru=True),
    Task("vehicle", WED_THU_FRI, TUE_SAT,
         frozenset({ASHWINI, MRIGASHIRA, PUNARVASU, PUSHYA, HASTA, CHITRA, ANURADHA, SHRAVANA, DHANISHTA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, pitru=True),
    Task("housewarming", WED_THU_FRI, frozenset({0, 2}),
         frozenset({ROHINI, MRIGASHIRA, UTTARA_PHALGUNI, CHITRA, ANURADHA, UTTARA_ASHADHA, UTTARA_BHADRAPADA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, chaturmas=True, kharmas=True, asta=True),
    Task("property", WED_THU_FRI, TUE_SAT,
         frozenset({ROHINI, UTTARA_PHALGUNI, UTTARA_ASHADHA, UTTARA_BHADRAPADA, MRIGASHIRA, ANURADHA, REVATI,
                    PUNARVASU, MULA, PURVA_ASHADHA, PURVA_BHADRAPADA}),
         nakshatra_required=True, rikta=True, adhika=True, pitru=True),
    # The four below were added for "pick a date" (2026-12). Draft: marriage uses the nakshatras the Vivaha texts agree on
    # (Muhurta Chintamani) and the general bans; it does not match the two charts, which a real wedding date needs.
    Task("marriage", frozenset({1, 3, 4, 5}), TUE_SAT,
         frozenset({ROHINI, MRIGASHIRA, MAGHA, UTTARA_PHALGUNI, HASTA, SWATI, ANURADHA, MULA, UTTARA_ASHADHA,
                    UTTARA_BHADRAPADA, REVATI}),
         nakshatra_required=True, rikta=True, adhika=True, pitru=True, chaturmas=True, kharmas=True, asta=True),
    Task("celebration", frozenset({1, 3, 4, 5}), frozenset({2}),
         frozenset({ROHINI, MRIGASHIRA, PUNARVASU, PUSHYA, UTTARA_PHALGUNI, HASTA, CHITRA, ANURADHA, SHRAVANA, REVATI}),
         rikta=True, pitru=True),
    Task("job", frozenset({1, 3, 4, 5}), frozenset({2}),
         frozenset({ASHWINI, MRIGASHIRA, PUSHYA, HASTA, CHITRA, ANURADHA, SHRAVANA, DHANISHTA, REVATI}),
         rikta=True, pitru=True),
    Task("study", WED_THU_FRI, TUE_SAT,
         frozenset({ASHWINI, MRIGASHIRA, PUNARVASU, PUSHYA, HASTA, CHITRA, SWATI, SHRAVANA, DHANISHTA, REVATI}),
         rikta=True),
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
    "direction": ("The journey's direction is avoided on this weekday (Disha Shool)", "इस वार को इस दिशा की यात्रा वर्जित है (दिशाशूल)"),
    "tara": ("Your birth star is unfavourable on this day (Tara Bala)", "आपके जन्म नक्षत्र से तारा प्रतिकूल है (तारा बल)"),
    "times": ("No clean time is left in the day", "दिन में कोई शुद्ध समय नहीं बचता"),
}


@dataclass(frozen=True)
class Reason:
    en: str
    hi: str


# What each choghadiya is traditionally said to suit. Draft wording of the common convention (it varies by region).
CHOGHADIYA_MEANING: dict[str, Reason] = {
    "Amrit": Reason("Best time: good for almost any worthwhile work", "सर्वोत्तम समय: लगभग हर शुभ कार्य के लिए"),
    "Shubh": Reason("Blessed time: good for puja, family events and new beginnings", "शुभ समय: पूजा, पारिवारिक कार्य और नई शुरुआत के लिए"),
    "Labh": Reason("Good for business, trade and gain", "व्यापार, लेन-देन और लाभ के लिए अच्छा"),
    "Char": Reason("Fair: suits travel and movement", "सामान्य: यात्रा और आवागमन के लिए"),
    "Udveg": Reason("Restless: avoid starting anything important", "अशांत: कोई महत्वपूर्ण काम शुरू न करें"),
    "Kaal": Reason("Avoid: not a time for new starts", "टालें: नई शुरुआत का समय नहीं"),
    "Rog": Reason("Avoid: disputes and illness are linked with it", "टालें: विवाद और रोग से जुड़ा माना जाता है"),
}


@dataclass(frozen=True)
class Slot:
    en: str
    hi: str
    start: datetime
    end: datetime
    nature: str  # good, neutral, bad
    meaning: Reason
    night: bool


# The 15 muhurtas of the day, from sunrise: (English, Devanagari, auspicious). This is Drik Panchang's list, from its
# "Do Ghati Muhurat" page (read 2026-11-29), with its spellings and its auspicious and inauspicious marks. It states no
# weekday exceptions. Other sources differ (Wikipedia and ISKCON have Ahi, Pitru, Varaha, Satamukhi, Puruhuta, Vahini and
# Naktancara, and Vidhi and Aryaman as poor on some weekdays; the Atharvaveda-Jyotisha list is different again).
DAY_MUHURTAS: tuple[tuple[str, str, bool], ...] = (
    ("Rudra", "रुद्र", False), ("Uraga", "उरग", False), ("Mitra", "मित्र", True),
    ("Pitara", "पितर", False), ("Vasu", "वसु", True), ("Ambu", "अम्बु", True),
    ("Vishwedeva", "विश्वेदेव", True), ("Vidhi", "विधि", True), ("Brahma", "ब्रह्मा", True),
    ("Indra", "इन्द्र", True), ("Indragni", "इन्द्राग्नी", False), ("Daitya", "दैत्य", False),
    ("Varuna", "वरुण", True), ("Aryama", "अर्यमा", True), ("Bhaga", "भग", False),
)


@dataclass(frozen=True)
class DayMuhurta:
    number: int  # 1..15
    en: str
    hi: str
    start: datetime
    end: datetime
    nature: str  # good or bad


@dataclass(frozen=True)
class Span:
    key: str   # rahu_kaal, yamaganda, gulika_kaal, abhijit
    en: str
    hi: str
    start: datetime
    end: datetime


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


def _changes(index_fn, jd_from: float, jd_to: float) -> list[float]:
    """The Julian days between ``jd_from`` and ``jd_to`` at which ``index_fn`` changes value."""
    out: list[float] = []
    jd = jd_from
    while jd < jd_to:
        try:
            nxt = _find_change(index_fn, jd, max_days=max(jd_to - jd, 1 / 24))
        except ValueError:
            break
        if nxt >= jd_to:
            break
        out.append(nxt)
        jd = nxt + 1e-6
    return out


def _ceil_minute(dt: datetime) -> datetime:
    floor = dt.replace(second=0, microsecond=0)
    return floor + timedelta(minutes=1) if dt > floor else floor


def evaluate_day(task: Task, day: date, lat: float, lon: float, tz_name: str, months: _Months | None = None,
                 direction: str | None = None, birth_nak: int | None = None, *,
                 starting_after: datetime | None = None) -> MuhurtaDay:
    """``direction`` (east, south, west, north) applies to travel; ``birth_nak`` (0..26) is the person's birth star."""
    months = months or _Months()
    pan = daily_panchang(day, lat, lon, tz_name)
    sunrise, sunset = pan["sunrise"], pan["sunset"]
    if sunrise is None:  # near the poles: without a daytime there are no times to rate, so the day is never suggested
        return MuhurtaDay(day, "okay")
    vara = (day.weekday() + 1) % 7
    kaals = [(pan[k].start, pan[k].end, k) for k in ("rahu_kaal", "yamaganda", "gulika_kaal")]
    slots = [s for s in pan["choghadiya"] if s.start < sunset and s.end > sunrise]

    jd_rise, jd_set = ephem.datetime_to_jd(sunrise), ephem.datetime_to_jd(sunset)
    sun_lon = ephem.sidereal_longitude(jd_rise, ephem.SUN)
    asta = task.asta and (_combust(sun_lon, ephem.sidereal_longitude(jd_rise, ephem.VENUS), 10.0)
                          or _combust(sun_lon, ephem.sidereal_longitude(jd_rise, ephem.JUPITER), 11.0))

    # Cut the day wherever anything the rules look at can change, so each stretch is one thing throughout.
    cuts = {sunrise, sunset}
    for fn in (_tithi_index, _nakshatra_index, lambda jd: zodiac.sign_of(ephem.sidereal_longitude(jd, ephem.SUN))):
        cuts.update(ephem.jd_to_datetime(jd, sunrise.tzinfo) for jd in _changes(fn, jd_rise, jd_set))
    for s in slots:
        cuts.update((s.start, s.end))
    for a, b, _ in kaals:
        cuts.update((a, b))
    points = sorted(c for c in cuts if sunrise <= c <= sunset)

    hard: set[str] = set()      # reasons a stretch is ruled out for the day's sake
    usable: list[tuple[datetime, datetime, int, list[Reason]]] = []  # (start, end, score, reasons)
    for start, end in zip(points, points[1:]):
        if end - start < timedelta(seconds=1):
            continue
        mid = start + (end - start) / 2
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
        if task.disha and direction in DISHA_SHOOL and vara in DISHA_SHOOL[direction]:
            bans.add("direction")
        if task.tara and birth_nak is not None and ((nak - birth_nak) % 27) % 9 + 1 in BAD_TARA:
            bans.add("tara")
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
            blocked = (chog in BAD_CHOGHADIYA) or any(a <= mid < b for a, b, _ in kaals)
            if not blocked:
                reasons = _good_reasons(vara, tithi, nak, chog, task)
                usable.append((start, end, len(reasons), reasons))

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
    # To the minute, always inside the stretch that was checked: the start rounds up and the end rounds down.
    windows = [MuhurtaWindow(_ceil_minute(w.start), w.end.replace(second=0, microsecond=0), w.score, w.reasons)
               for w in windows]
    windows = [w for w in windows if w.end - w.start >= MIN_WINDOW]
    # The preview needs upcoming windows before the per-day limit trims the list.
    if starting_after is not None:
        windows = [w for w in windows if w.start > starting_after]
    windows = sorted(sorted(windows, key=lambda w: w.start - w.end)[:MAX_WINDOWS], key=lambda w: w.start)
    rating: Rating = "best" if best >= 3 else "good" if best == 2 else "okay"
    return MuhurtaDay(day, rating, windows)


def evaluate_range(task_id: str, first: date, days: int, lat: float, lon: float, tz_name: str,
                   direction: str | None = None, birth_nak: int | None = None,
                   starting_after: datetime | None = None) -> list[MuhurtaDay]:
    task = TASKS[task_id]
    ZoneInfo(tz_name)  # fail early on a bad zone
    months = _Months()
    return [evaluate_day(task, first + timedelta(days=n), lat, lon, tz_name, months, direction, birth_nak,
                         starting_after=starting_after)
            for n in range(days)]


@dataclass
class DayDetail:
    date: date
    timezone: str
    sunrise: datetime | None  # None near the poles on a day without one; then only the tithi and nakshatra are known
    sunset: datetime | None
    tithi: Reason
    paksha: str
    nakshatra: Reason
    choghadiya: list[Slot]
    spans: list[Span]
    muhurtas: list[DayMuhurta]
    task: MuhurtaDay


def day_detail(task_id: str, day: date, lat: float, lon: float, tz_name: str, direction: str | None = None,
               birth_nak: int | None = None) -> DayDetail:
    """One day in full: the panchang pieces people look up (choghadiya, Rahu Kaal and the rest) and the task's verdict."""
    pan = daily_panchang(day, lat, lon, tz_name)
    sunset = pan["sunset"]
    t = pan["tithi"]
    if sunset is None:
        return DayDetail(date=day, timezone=tz_name, sunrise=None, sunset=None, tithi=Reason(t.en, t.hi),
                         paksha=t.extra["paksha"], nakshatra=Reason(pan["nakshatra"].en, pan["nakshatra"].hi),
                         choghadiya=[], spans=[], muhurtas=[], task=MuhurtaDay(day, "okay"))
    slots = [
        Slot(s.en, s.hi, s.start, s.end, s.nature or "neutral", CHOGHADIYA_MEANING[s.en], s.start >= sunset)
        for s in pan["choghadiya"]
    ]
    vara = (day.weekday() + 1) % 7
    # Abhijit is left out on Wednesday: Drik Panchang calls it malefic that day and many schools do not count it.
    keys = ("rahu_kaal", "yamaganda", "gulika_kaal") + (() if vara == 3 else ("abhijit",))
    spans = [Span(k, pan[k].en, pan[k].hi, pan[k].start, pan[k].end) for k in keys]
    length = (sunset - pan["sunrise"]) / 15
    muhurtas = [
        DayMuhurta(i + 1, en, hi, pan["sunrise"] + length * i, pan["sunrise"] + length * (i + 1),
                   "good" if good else "bad")
        for i, (en, hi, good) in enumerate(DAY_MUHURTAS)
    ]
    return DayDetail(
        date=day, timezone=tz_name, sunrise=pan["sunrise"], sunset=sunset,
        tithi=Reason(t.en, t.hi), paksha=t.extra["paksha"], nakshatra=Reason(pan["nakshatra"].en, pan["nakshatra"].hi),
        choghadiya=slots, spans=spans, muhurtas=muhurtas, task=evaluate_day(TASKS[task_id], day, lat, lon, tz_name, direction=direction, birth_nak=birth_nak),
    )
