"""The one personal line on the day's card: Tara Bala (today's star against the birth star) and Chandra Bala (today's
Moon against the Moon sign). It only reads the signals the card already has, so no score, signal or sentence changes.
It is one person's own: never put it in a shared or cached card.
"""
from typing import Any

from . import rules

# Signals whose sentence or suits list advises against new starts: the line must not then promise good new starts. The
# Moon and Tara signals that do so are the weak ones, which never go with a good line. The poor planet signals ask for a
# slower pace, not against starting (and one is there every day).
AGAINST_NEW_STARTS = frozenset({
    "amavasya", "rikta_tithi", "inauspicious_yoga", "vishti_karana",
    "nakshatra_ugra", "nakshatra_tikshna", "nakshatra_mishra",  # mishra: "Keep a steady routine"
})
# The app heads a day with this score or less "Keep to routine" or "Take it easy".
SLOW_DAY_SCORE = 2

_HEADLINES = {
    "good": {"en": "Today suits you well for new starts", "hi": "आज नई शुरुआत आपके लिए अच्छी है"},
    "good_ongoing": {"en": "Today suits you well for work already going on", "hi": "आज चल रहे काम आपके लिए अच्छे रहेंगे"},
    "normal": {"en": "A normal day for you", "hi": "आज का दिन आपके लिए सामान्य है"},
    "finish": {"en": "Better for finishing things than starting", "hi": "आज नया शुरू करने से अच्छा, पुराना पूरा करें"},
}
_STAR = {
    "good": {"en": "Today's star gets on well with your birth star.",
             "hi": "आज का तारा आपके जन्म तारे से अच्छा मेल खाता है।"},
    "weak": {"en": "Today's star does not get on well with your birth star.",
             "hi": "आज का तारा आपके जन्म तारे से अच्छा मेल नहीं खाता।"},
    "own": {"en": "Today's star is your own birth star.", "hi": "आज का तारा आपका अपना जन्म तारा है।"},
}
_MOON = {
    "good": {"en": "The Moon is in a helpful place for your Moon sign.",
             "hi": "चंद्रमा आपकी राशि के लिए अच्छी जगह पर है।"},
    "weak": {"en": "The Moon is not in a helpful place for your Moon sign today.",
             "hi": "आज चंद्रमा आपकी राशि के लिए अच्छी जगह पर नहीं है।"},
}
_NAMES = {"en": "Tara Bala and Chandra Bala", "hi": "तारा बल और चंद्र बल"}


def for_you(card: dict[str, Any], lang: str) -> dict[str, Any] | None:
    """The line for one person's card, or None when it has no Tara Bala (the birth star is not known) or is a card by
    Moon sign alone."""
    signals = {s["id"]: s for s in card["why"]}
    tara = next((s["params"]["tara"] for i, s in signals.items() if i.startswith("tara_")), None)
    if tara is None:
        return None
    star_good = rules.TARA_TABLE[tara][2] == "favourable"  # the birth star's own day (1) is not
    moon_good = "chandra_bala_good" in signals
    level = "good" if star_good and moon_good else "normal" if star_good or moon_good else "finish"
    against = AGAINST_NEW_STARTS & signals.keys() or card["score"] <= SLOW_DAY_SCORE
    headline = "good_ongoing" if level == "good" and against else level
    star = "good" if star_good else "own" if tara == 1 else "weak"
    return {
        "level": level,
        "headline": _HEADLINES[headline][lang],
        "reasons": [{"good": star_good, "text": _STAR[star][lang]},
                    {"good": moon_good, "text": _MOON["good" if moon_good else "weak"][lang]}],
        "names": _NAMES[lang],
    }
