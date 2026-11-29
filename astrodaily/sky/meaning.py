"""Words for a sky event: a title for everyone, and "what it means for you" once the person's Moon sign is known.
The meaning is put together from the planet and house phrases in ``content/chart_meanings.json`` (the same phrases the
Chart tab uses, so a reviewer checks them once), plus the few sentence shapes below. It is reflection, not prediction."""
from ..calc import zodiac
from ..calc.transits import house_from
from ..content import chart_meanings
from .events import SkyEvent

Text = dict[str, str]  # {"en": ..., "hi": ...}

_TITLE = {
    "ingress": ("{planet} enters {sign}", "{planet} {sign} में प्रवेश करता है"),
    "retrograde": ("{planet} turns retrograde in {sign}", "{planet} {sign} में वक्री होता है"),
    "direct": ("{planet} turns direct in {sign}", "{planet} {sign} में मार्गी होता है"),
    "new_moon": ("New Moon in {sign}", "{sign} में अमावस्या"),
    "full_moon": ("Full Moon in {sign}", "{sign} में पूर्णिमा"),
}

# With a house: the event, then what it turns toward. {role} is the planet's themes, {area} what the house covers.
_MEANING_HOUSE = {
    "ingress": ("{planet} moves into {sign}, your {n} house. For a while the themes of {role} turn toward {area}.",
                "{planet} {sign} में जाता है, आपके {o} भाव में। कुछ समय के लिए {role} के विषय {area} की ओर मुड़ते हैं।"),
    "retrograde": ("{planet} turns retrograde in {sign}, your {n} house. The themes of {role} slow down and ask for a second look around {area}.",
                   "{planet} {sign} में वक्री होता है, आपके {o} भाव में। {role} के विषय धीमे पड़ते हैं और {area} पर दोबारा नज़र डालने को कहते हैं।"),
    "direct": ("{planet} turns direct in {sign}, your {n} house. The themes of {role} pick up pace again around {area}.",
               "{planet} {sign} में मार्गी होता है, आपके {o} भाव में। {role} के विषय {area} के आसपास फिर रफ़्तार पकड़ते हैं।"),
    "new_moon": ("A New Moon in {sign}, your {n} house: a quiet moment to set an intention around {area}.",
                 "{sign} में अमावस्या, आपके {o} भाव में: {area} के आसपास कोई इरादा तय करने का शांत क्षण।"),
    "full_moon": ("A Full Moon in {sign}, your {n} house: things around {area} can feel brighter and easier to see clearly.",
                  "{sign} में पूर्णिमा, आपके {o} भाव में: {area} के आसपास की बातें ज़्यादा साफ़ और उजली लग सकती हैं।"),
}
# Without a house (no birth profile yet): the event and its themes only.
_MEANING_PLAIN = {
    "ingress": ("{planet} moves into {sign}. For a while the themes of {role} are in focus.",
                "{planet} {sign} में जाता है। कुछ समय के लिए {role} के विषय केंद्र में रहते हैं।"),
    "retrograde": ("{planet} turns retrograde in {sign}. The themes of {role} slow down and ask for a second look.",
                   "{planet} {sign} में वक्री होता है। {role} के विषय धीमे पड़ते हैं और दोबारा नज़र डालने को कहते हैं।"),
    "direct": ("{planet} turns direct in {sign}. The themes of {role} pick up pace again.",
               "{planet} {sign} में मार्गी होता है। {role} के विषय फिर रफ़्तार पकड़ते हैं।"),
    "new_moon": ("A New Moon in {sign}: a quiet moment to set an intention.",
                 "{sign} में अमावस्या: कोई इरादा तय करने का शांत क्षण।"),
    "full_moon": ("A Full Moon in {sign}: things can feel brighter and easier to see clearly.",
                  "{sign} में पूर्णिमा: बातें ज़्यादा साफ़ और उजली लग सकती हैं।"),
}
_ORD_EN = {1: "1st", 2: "2nd", 3: "3rd"}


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
    fill = dict(planet=planet[0], sign=s["en"], role=role["en"])
    fill_hi = dict(planet=planet[1], sign=s["hi"], role=role["hi"])
    if house is None:
        en, hi = _MEANING_PLAIN[event.kind]
        return {"en": en.format(**fill), "hi": hi.format(**fill_hi)}
    area = d["house_area"][house - 1]
    en, hi = _MEANING_HOUSE[event.kind]
    return {"en": en.format(n=_ORD_EN.get(house, f"{house}th"), area=area["en"], **fill),
            "hi": hi.format(o=area["ordinal_hi"], area=area["hi"], **fill_hi)}
