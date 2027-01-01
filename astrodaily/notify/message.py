"""Build the daily push text from a card. Kept short and free of birth details: lock screens are public."""
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..calc import zodiac
from ..content import plain
from .dhruv_texts import AREA, AREA_CHIPS, MOOD, Line
from .sender import Push

TITLE = {"en": "Your day ahead", "hi": "आपका आज का दिन"}
BEST = {"en": "Best time", "hi": "शुभ समय"}
MAX_BODY = 140


def _clock(value: datetime, tz: str) -> str:
    return value.astimezone(ZoneInfo(tz)).strftime("%H:%M")


def daily_push(card: dict[str, Any], lang: str, *, now: datetime, with_window: bool = True) -> Push:
    """card: a localized card dict (``dos`` lines carry ``text`` and ``reason``). ``now`` (with its zone) is when the
    message is built: the good time named is the next one that has not ended then, as in the app."""
    tz = card["location"]["timezone"]
    first = card["dos"][0] if card["dos"] else None
    headline = (first.get("text") or first.get("reason")) if first else None
    parts = [headline] if headline else []
    windows = card["windows"]["best"] if with_window else []  # the times are for paying users
    best = min((w for w in windows if w["end"] > now), key=lambda w: w["start"], default=None)
    if best:
        parts.append(f"{BEST[lang]} {_clock(best['start'], tz)}-{_clock(best['end'], tz)}")
    body = " ".join(parts) or TITLE[lang]
    if len(body) > MAX_BODY:
        body = body[: MAX_BODY - 1].rstrip() + "…"
    return Push(title=TITLE[lang], body=body,
                data={"type": "daily", "date": card["date"].isoformat(), "score": str(card["score"])},
                dhruv=score_line("daily", card["score"], lang))


def score_line(kind: str, score: int, lang: str) -> Line:
    return Line(kind, {"n": str(score), "mood": MOOD[score][lang == "hi"]})


# The planet that stands for each area of the day (the same pairing as the Today planet cards).
AREA_PLANET = {"career": "Saturn", "money": "Jupiter", "relationships": "Venus", "health": "Mars", "mind": "Mercury"}
_PLANET_TITLE = {"en": "See how {planet} affects you today", "hi": "देखिए, आज {planet} का आप पर क्या असर है"}
_PLANET_BODY = {
    "en": "Your {area} score today is {n} out of 5, led by {planet} ({hint}). Tap to see why.",
    "hi": "आज आपका {area} स्कोर 5 में से {n} है, जिसे {planet} ({hint}) चला रहा है। कारण देखने के लिए टैप करें।",
}


def planet_push(card: dict[str, Any], lang: str, *, only: str | None = None) -> Push | None:
    """"See how Saturn affects you today": the area of the day with the highest score, the planet behind it, and a tap
    that opens that planet's card. None when the card has no areas (the caller then sends the plain daily message).
    Ties are shared out over the days, so the same planet does not come up every morning. ``only`` names the one area to
    speak of: a free account's message is about the card it can read."""
    scored = {a["key"]: a for a in card.get("areas", []) if a.get("key") in AREA_PLANET and only in (None, a.get("key"))}
    if not scored:
        return None
    order = [k for k in AREA_PLANET if k in scored]
    best = max(scored[k]["score"] for k in order)
    top = [k for k in order if scored[k]["score"] == best]
    key = top[card["date"].toordinal() % len(top)]
    i = 0 if lang == "en" else 1
    planet_key = AREA_PLANET[key]
    planet = zodiac.PLANET_NAMES[planet_key][i]
    area = scored[key]["name"][lang].lower() if lang == "en" else scored[key]["name"][lang]
    body = _PLANET_BODY[lang].format(area=area, n=scored[key]["score"], planet=planet, hint=plain.PLANET_HINT[planet_key][i])
    line = Line("planet", {"area": AREA[key][i], "n": str(scored[key]["score"]), "planet": planet,
                           "hint": plain.PLANET_HINT[planet_key][i]}, AREA_CHIPS[key][i])
    return Push(title=_PLANET_TITLE[lang].format(planet=planet), body=body,
                data={"type": "daily", "date": card["date"].isoformat(), "score": str(card["score"]),
                      "click_action": f"planet:{key}"}, dhruv=line)
