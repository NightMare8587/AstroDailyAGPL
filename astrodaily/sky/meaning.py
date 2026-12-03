"""Words for a sky event: a title for everyone, and "what it means for you" once the person's Moon sign is known.
The meaning is put together from the planet and house phrases in ``content/chart_meanings.json`` (the same phrases the
Chart tab uses, so a reviewer checks them once), plus the few sentence shapes below. It is reflection, not prediction."""
from ..calc import zodiac
from ..calc.transits import house_from
from ..content import chart_meanings, plain
from .events import SkyEvent

Text = dict[str, str]  # {"en": ..., "hi": ...}

_TITLE = {
    "ingress": ("{planet} enters {sign}", "{planet} {sign} में प्रवेश करता है"),
    "retrograde": ("{planet} turns retrograde in {sign}", "{planet} {sign} में वक्री होता है"),
    "direct": ("{planet} turns direct in {sign}", "{planet} {sign} में मार्गी होता है"),
    "new_moon": ("New Moon in {sign}", "{sign} में अमावस्या"),
    "full_moon": ("Full Moon in {sign}", "{sign} में पूर्णिमा"),
}

# With a house: the event, then what it turns toward. {role} is the planet's themes, {where} the part of life the house covers
# ("the part of your life about partnerships and marriage"), {area} just the area.
_MEANING_HOUSE = {
    "ingress": ("{planet} moves into {sign}. For a while, {role} turn toward {where}.",
                "{planet} {sign} में जाता है। कुछ समय के लिए {role} आपके जीवन के उस हिस्से की ओर मुड़ते हैं जो {area} से जुड़ा है।"),
    "retrograde": ("{planet} seems to move backwards in {sign} (retrograde). {Role} slow down and ask for a second look in {where}.",
                   "{planet} {sign} में पीछे चलता दिखता है (वक्री)। {role} धीमे पड़ते हैं और आपके जीवन के उस हिस्से में, जो {area} से जुड़ा है, दोबारा नज़र डालने को कहते हैं।"),
    "direct": ("{planet} moves forward again in {sign}. {Role} pick up pace again in {where}.",
               "{planet} {sign} में फिर आगे चलने लगता है (मार्गी)। {role} आपके जीवन के उस हिस्से में, जो {area} से जुड़ा है, फिर रफ़्तार पकड़ते हैं।"),
    "new_moon": ("A New Moon in {sign}: a quiet moment to set an intention about {area}.",
                 "{sign} में अमावस्या: {area} जैसी बातों के बारे में कोई इरादा तय करने का शांत क्षण।"),
    "full_moon": ("A Full Moon in {sign}: things about {area} can feel brighter and easier to see clearly.",
                  "{sign} में पूर्णिमा: {area} जैसी बातें ज़्यादा साफ़ और उजली लग सकती हैं।"),
}
# Without a house (no birth profile yet): the event and its themes only.
_MEANING_PLAIN = {
    "ingress": ("{planet} moves into {sign}. For a while, {role} are in focus.",
                "{planet} {sign} में जाता है। कुछ समय के लिए {role} केंद्र में रहते हैं।"),
    "retrograde": ("{planet} seems to move backwards in {sign} (retrograde). {Role} slow down and ask for a second look.",
                   "{planet} {sign} में पीछे चलता दिखता है (वक्री)। {role} धीमे पड़ते हैं और दोबारा नज़र डालने को कहते हैं।"),
    "direct": ("{planet} moves forward again in {sign}. {Role} pick up pace again.",
               "{planet} {sign} में फिर आगे चलने लगता है (मार्गी)। {role} फिर रफ़्तार पकड़ते हैं।"),
    "new_moon": ("A New Moon in {sign}: a quiet moment to set an intention.",
                 "{sign} में अमावस्या: कोई इरादा तय करने का शांत क्षण।"),
    "full_moon": ("A Full Moon in {sign}: things can feel brighter and easier to see clearly.",
                  "{sign} में पूर्णिमा: बातें ज़्यादा साफ़ और उजली लग सकती हैं।"),
}


def sign_name(sign: int) -> Text:
    en, hi = zodiac.SIGNS[sign - 1]
    return {"en": en, "hi": hi}


def title(event: SkyEvent) -> Text:
    s = sign_name(event.sign)
    planet = zodiac.PLANET_NAMES.get(event.planet or "", ("", ""))
    t = _TITLE[event.kind]
    return {"en": t[0].format(planet=planet[0], sign=s["en"]), "hi": t[1].format(planet=planet[1], sign=s["hi"])}


def house_of(event: SkyEvent, moon_sign: int | None) -> int | None:
    return house_from(event.sign, moon_sign) if moon_sign else None


def meaning(event: SkyEvent, moon_sign: int | None) -> Text | None:
    """None while the planet and house phrases are not allowed yet (see ``chart_meanings_allow_draft``)."""
    if not chart_meanings._allowed(chart_meanings._status("planet_role", "house_area")):
        return None
    d = chart_meanings._data()
    s = sign_name(event.sign)
    planet_key = event.planet or "Moon"
    planet = zodiac.PLANET_NAMES[planet_key]
    role = d["planet_role"][planet_key]
    house = house_of(event, moon_sign)
    cap = lambda t: t[:1].upper() + t[1:]
    fill = dict(planet=planet[0], sign=s["en"], role=role["en"], Role=cap(role["en"]))
    fill_hi = dict(planet=planet[1], sign=s["hi"], role=role["hi"], Role=role["hi"])
    if house is None:
        en, hi = _MEANING_PLAIN[event.kind]
        return {"en": en.format(**fill), "hi": hi.format(**fill_hi)}
    area_en, area_hi = plain.HOUSE_AREA[house]
    en, hi = _MEANING_HOUSE[event.kind]
    return {"en": en.format(area=area_en, where=plain.in_area(house), **fill),
            "hi": hi.format(area=area_hi, **fill_hi)}
