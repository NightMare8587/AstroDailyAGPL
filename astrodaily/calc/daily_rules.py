"""The "For today" cards: colour, good time, food to skip, travel direction, hair and nails. The good times are not worked
out here: the caller passes the app's own (horoscope/report.py day_best_windows).

A day runs from sunrise to sunrise at the person's city: the weekday and the tithi at sunrise hold for the whole day.
Sources: food from the Brahma Vaivarta Purana, Brahma Khanda 27.29-38, and the Tithitattva; haircut days from the Brihat
Samhita ch. 98 (Tuesday, Saturday, Sunday and the Rikta tithis avoided) and the Dharma Sindhu, plus common practice for
Thursday, Ekadashi, Purnima and Amavasya. Pure: no database, no network.
"""
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import ephem, names, zodiac
from .muhurta import DIRECTIONS, DISHA_SHOOL
from .panchang import NOMINAL_SUNRISE, _tithi_index

COLOURS: dict[str, tuple[str, str]] = {
    "orange": ("orange", "नारंगी"), "red": ("red", "लाल"), "maroon": ("maroon", "मैरून"), "white": ("white", "सफ़ेद"),
    "cream": ("cream", "क्रीम"), "silver": ("silver", "सिल्वर"), "green": ("green", "हरा"), "yellow": ("yellow", "पीला"),
    "gold": ("gold", "सुनहरा"), "light_pink": ("light pink", "हल्का गुलाबी"), "dark_blue": ("dark blue", "गहरा नीला"),
    "blue": ("blue", "नीला"), "black": ("black", "काला"),
}
# By weekday: the colour to wear, the others that suit the day, and the small line naming them.
DAY_COLOURS: tuple[tuple[str, frozenset[str], str, str], ...] = (
    ("orange", frozenset({"orange", "red"}), "Red works too", "लाल भी चलेगा"),
    ("white", frozenset({"white", "cream", "silver"}), "Cream or silver works too", "क्रीम या सिल्वर भी चलेगा"),
    ("red", frozenset({"red", "maroon"}), "Maroon works too", "मैरून भी चलेगा"),
    ("green", frozenset({"green"}), "Any shade of green works", "हरे का कोई भी रंग चलेगा"),
    ("yellow", frozenset({"yellow", "gold"}), "Gold works too", "सुनहरा भी चलेगा"),
    ("white", frozenset({"white", "light_pink"}), "Light pink works too", "हल्का गुलाबी भी चलेगा"),
    ("dark_blue", frozenset({"dark_blue", "black", "blue"}), "Black works too", "काला भी चलेगा"),
)
# By Moon sign, 1 = Aries. The first one is named on the card.
SIGN_COLOURS: tuple[tuple[str, ...], ...] = (
    ("red",), ("white", "light_pink"), ("green",), ("white", "silver"), ("orange", "gold"), ("green",),
    ("white", "light_pink"), ("red", "maroon"), ("yellow",), ("dark_blue", "black"), ("blue",), ("yellow",),
)
# By tithi within its half (1..14), both halves alike; the last is for Amavasya and Purnima. (short, full) in each language.
FOODS: tuple[tuple[str, str, str, str], ...] = (
    ("Pumpkin", "pumpkin or petha", "कद्दू", "कद्दू या पेठा"),
    ("Small brinjal", "small brinjal", "छोटा बैंगन", "छोटा बैंगन"),
    ("Parwal", "parwal", "परवल", "परवल"),
    ("Radish", "radish", "मूली", "मूली"),
    ("Bael", "bael", "बेल", "बेल"),
    ("Neem", "neem", "नीम", "नीम"),
    ("Palm fruit", "palm fruit", "ताड़ का फल", "ताड़ का फल"),
    ("Coconut", "coconut", "नारियल", "नारियल"),
    ("Lauki", "bottle gourd (lauki)", "लौकी", "लौकी"),
    ("Kalmi saag", "water spinach (kalmi)", "कलमी साग", "कलमी साग"),
    ("Sem beans", "sem beans", "सेम", "सेम"),
    ("Poi saag", "Malabar spinach (poi)", "पोई साग", "पोई साग"),
    ("Brinjal", "brinjal", "बैंगन", "बैंगन"),
    ("Urad dal", "urad dal", "उड़द दाल", "उड़द दाल"),
    ("Sesame oil", "sesame oil", "तिल का तेल", "तिल का तेल"),
)
DIRECTION_HI = {"east": "पूर्व", "south": "दक्षिण", "west": "पश्चिम", "north": "उत्तर"}
# The small line by weekday, for someone who has to travel anyway.
TRAVEL_NOTES: tuple[tuple[str, str], ...] = (
    ("If you must, have a little ghee or paan first", "जाना हो तो थोड़ा घी या पान खाकर जाएँ"),
    ("If you must, look in a mirror or have milk first", "जाना हो तो दर्पण देखकर या दूध पीकर जाएँ"),
    ("If you must, eat a little jaggery first", "जाना हो तो थोड़ा गुड़ खाकर जाएँ"),
    ("If you must, have coriander or sesame first", "जाना हो तो धनिया या तिल खाकर जाएँ"),
    ("If you must, eat curd first", "जाना हो तो दही खाकर जाएँ"),
    ("If you must, have barley or curd first", "जाना हो तो जौ या दही खाकर जाएँ"),
    ("If you must, have a little ginger first", "जाना हो तो थोड़ा अदरक खाकर जाएँ"),
)
# Fixed lists: the month names must not follow the server's locale.
MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")
MONTHS_HI = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर")
HAIR_GOOD_DAYS = frozenset({3, 5})      # Wednesday and Friday
HAIR_NO_CARD_DAYS = frozenset({1})      # Monday: sources are split
# Chaturthi, Navami, Ekadashi and Chaturdashi of both halves, Purnima and Amavasya
HAIR_SKIP_TITHIS = frozenset({4, 9, 11, 14, 15, 19, 24, 26, 29, 30})


def _weekday(day: date) -> int:
    return (day.weekday() + 1) % 7  # Sunday = 0


def _tithi_at_sunrise(day: date, lat: float, lon: float, tz: ZoneInfo) -> int:
    """1..30. Where the Sun does not rise that day, the tithi at 6 in the morning."""
    midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
    try:
        jd = ephem.next_sunrise(ephem.datetime_to_jd(midnight), lat, lon)
    except ephem.NoRiseOrSet:
        jd = ephem.datetime_to_jd(datetime.combine(day, NOMINAL_SUNRISE, tzinfo=tz))
    return _tithi_index(jd) + 1


def _next_hair_day(day: date, lat: float, lon: float, tz: ZoneInfo) -> date | None:
    for n in range(1, 22):
        d = day + timedelta(days=n)
        if _weekday(d) in HAIR_GOOD_DAYS and _tithi_at_sunrise(d, lat, lon, tz) not in HAIR_SKIP_TITHIS:
            return d
    return None


def day_facts(panchang: dict[str, Any], lat: float, lon: float, good: list[tuple[datetime, datetime]]) -> dict[str, Any]:
    """What the cards need from one day's panchang (as daily_panchang gives it), and nothing about the person. ``good``
    is the day's good times."""
    day, tz = panchang["date"], ZoneInfo(panchang["timezone"])
    weekday, tithi, rahu = _weekday(day), panchang["tithi"].number, panchang["rahu_kaal"]
    hair_ok = weekday in HAIR_GOOD_DAYS and tithi not in HAIR_SKIP_TITHIS
    not_today = weekday not in HAIR_GOOD_DAYS | HAIR_NO_CARD_DAYS
    return {
        "day": day, "weekday": weekday, "tithi": tithi, "good": sorted(good),
        "rahu": (rahu.start, rahu.end) if good else None,
        "hair_ok": hair_ok, "next_hair": _next_hair_day(day, lat, lon, tz) if not_today else None,
    }


def _card(kind: str, title: tuple[str, str], note: tuple[str, str], value: tuple[str, str],
          swatch: str | None = None, window: tuple[str, str] | None = None) -> dict[str, Any]:
    pair = lambda t: {"en": t[0], "hi": t[1]}
    start, end = window or (None, None)
    return {"kind": kind, "title": pair(title), "note": pair(note), "value": pair(value), "swatch": swatch,
            "start": start, "end": end}


def _colour_card(weekday: int, sign: int | None) -> dict[str, Any]:
    main, day_set, note_en, note_hi = DAY_COLOURS[weekday]
    en, hi = COLOURS[main]
    if sign is not None and not day_set.intersection(SIGN_COLOURS[sign - 1]):
        c_en, c_hi = COLOURS[SIGN_COLOURS[sign - 1][0]]
        sign_en, sign_hi = zodiac.SIGNS[sign - 1]
        note_en = f"{c_en.capitalize()} suits your {sign_en} Moon too"
        note_hi = f"आपकी {sign_hi} चंद्र राशि पर {c_hi} भी अच्छा है"
    return _card("colour", (f"Wear {en}", f"{hi} पहनें"), (note_en, note_hi), (en.capitalize(), hi), swatch=main)


def _good_day_note(today: date, nxt: date) -> tuple[str, str]:
    """Names the next good day so that it cannot be taken for an earlier one."""
    en, hi = names.VARA[_weekday(nxt)]
    if (nxt - today).days < 7:
        return f"{en} is a good day for it", f"{hi} इसके लिए अच्छा दिन है"
    weeks = ((nxt - timedelta(days=nxt.weekday())) - (today - timedelta(days=today.weekday()))).days // 7
    if weeks == 1:
        return f"{en} next week is a good day for it", f"अगले हफ़्ते का {hi} इसके लिए अच्छा है"
    return (f"{en}, {nxt.day} {MONTHS_EN[nxt.month - 1]} is a good day for it",
            f"{hi}, {nxt.day} {MONTHS_HI[nxt.month - 1]} इसके लिए अच्छा दिन है")


def cards(facts: dict[str, Any], sign: int | None = None) -> list[dict[str, Any]]:
    """The day's cards in the order they are shown; one with nothing to say is left out. ``sign`` is the Moon sign.

    There is one good_time card for each of the day's good times, in time order, with its ``start`` and ``end``. The app
    shows only one of them: the same one its "Best time today" card shows at that moment."""
    weekday, tithi = facts["weekday"], facts["tithi"]
    out = [_colour_card(weekday, sign)]

    for good in facts["good"]:
        start, end = (f"{t:%H:%M}" for t in good)
        a, b = (f"{t:%H:%M}" for t in facts["rahu"])
        span = f"{start}–{end}"
        out.append(_card("good_time", (f"Good time {span}", f"शुभ समय {span}"),
                         (f"Go easy from {a} to {b}", f"{a} से {b} तक संभलकर"), (span, span), window=(start, end)))

    in_half = 15 if tithi in (15, 30) else (tithi - 1) % 15 + 1
    short_en, full_en, short_hi, full_hi = FOODS[in_half - 1]
    if in_half == 15:
        t_en, t_hi = names.PURNIMA if tithi == 15 else names.AMAVASYA
    else:
        t_en, t_hi = names.TITHI[in_half - 1]
    out.append(_card("food", (f"Skip {full_en}", f"{full_hi} न खाएँ"), (f"Today is {t_en}", f"आज {t_hi} है"),
                     (short_en, short_hi)))

    direction = next(d for d in DIRECTIONS if weekday in DISHA_SHOOL[d])
    out.append(_card("travel", (f"Avoid going {direction}", f"{DIRECTION_HI[direction]} की यात्रा से बचें"),
                     TRAVEL_NOTES[weekday], (f"Avoid {direction}", f"{DIRECTION_HI[direction]} से बचें")))

    if facts["hair_ok"]:
        out.append(_card("hair", ("Good day for a haircut", "बाल कटवाने का अच्छा दिन"),
                         ("Nails too", "नाखून काटना भी ठीक है"), ("Good day", "अच्छा दिन")))
    elif facts["next_hair"] is not None:
        nxt = facts["next_hair"]
        out.append(_card("hair", ("No haircut today", "आज बाल न कटवाएँ"), _good_day_note(facts["day"], nxt),
                         ("Not today", "आज नहीं")))
    return out
