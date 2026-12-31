"""Dhruv's one free answer for an account behind the hard paywall ("What's on your mind?").

Three short messages put together from fixed sentences and the person's own computed facts: Moon star, the house of the
question and its lord, the running dasha, the match, the date check. No model writes any of it. The dates it points to are
never part of the answer: ``find_dates`` works them out with the ordinary muhurta rules once the account has paid.

The wording is a draft, like the other chart texts: a reviewer and a native Hindi reader should check it."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from ..calc import dasha, ephem, matching, muhurta, names, zodiac
from ..calc.transits import house_from
from ..content import match_text, plain
from ..models import BirthProfile
from . import decision_topics as extra
from . import love_reading, service

# "marriage" needs the other person's birth details; "single" and "trouble" are love without them. "date" is the older
# "is this day good" question, which released apps and the new app both still ask.
Choice = Literal["marriage", "job", "money", "date", "single", "trouble", "family", "studies", "other"]
Pair = tuple[str, str]  # (English, Hindi)

HOUSE: dict[str, int] = {"job": 10, "marriage": 7, "money": 2, **extra.HOUSE}
# What the dates are for once unlocked. There is no classical "invest" rule here, so money shows buying and signing.
DATE_TASKS: dict[str, tuple[str, ...]] = {
    "job": ("job",), "marriage": ("marriage",), "money": ("property", "vehicle", "business"), **extra.DATE_TASKS}
WANTED = 3
_STEP, _HORIZON = 31, 800  # days: marriage can have no date for months (Chaturmas, Kharmas, Venus or Jupiter set)
ORDER = {"avoid": 0, "okay": 1, "good": 2, "best": 3}

_MONTHS = (("January", "जनवरी"), ("February", "फ़रवरी"), ("March", "मार्च"), ("April", "अप्रैल"), ("May", "मई"),
           ("June", "जून"), ("July", "जुलाई"), ("August", "अगस्त"), ("September", "सितंबर"), ("October", "अक्टूबर"),
           ("November", "नवंबर"), ("December", "दिसंबर"))

# Fits "a good day for ..." and "... के लिए अच्छा दिन".
TASK_NAME: dict[str, Pair] = {
    "travel": ("a journey", "यात्रा"), "business": ("starting a business", "व्यापार शुरू करने"),
    "vehicle": ("buying a vehicle", "वाहन खरीदने"), "housewarming": ("a housewarming", "गृह प्रवेश"),
    "property": ("buying property", "संपत्ति खरीदने"), "marriage": ("a wedding", "शादी"),
    "celebration": ("a celebration", "उत्सव"), "job": ("starting a job", "नौकरी शुरू करने"),
    "study": ("starting studies", "पढ़ाई शुरू करने"),
}

_QUESTION: dict[str, Pair] = {
    "marriage": ("Is {name} right for me?", "क्या {name} के साथ शादी मेरे लिए सही है?"),
    "job": ("Should I take this step at work?", "क्या मुझे काम में यह कदम उठाना चाहिए?"),
    "money": ("Should I buy or invest now?", "क्या मुझे अभी खरीदना या निवेश करना चाहिए?"),
    "date": ("Is {day} good for {task}?", "क्या {day} {task} के लिए अच्छा दिन है?"),
    **extra.QUESTION,
}
_WHEN: dict[str, Pair] = {
    "marriage": ("Your dates for the wedding", "शादी के लिए आपकी तारीखें"),
    "job": ("Your dates to say yes and to join", "हाँ कहने और जॉइन करने की आपकी तारीखें"),
    "money": ("Your dates to buy a home or vehicle, or start a business",
              "घर या वाहन खरीदने, या व्यापार शुरू करने की आपकी तारीखें"),
    **extra.WHEN,
}

# One line per Moon sign, shortened from chart_meanings.json (sign_overrides, Moon).
_MOON: tuple[Pair, ...] = (
    ("You feel quickly and want to act on it.", "आप जल्दी महसूस करते हैं और उस पर कुछ करना चाहते हैं।"),
    ("You like calm and are slow to change your mind.", "आपको शांति पसंद है और आप राय बदलने में धीमे हैं।"),
    ("Talking things over settles your mind.", "बात करने से आपका मन शांत होता है।"),
    ("You are sensitive and need to feel you belong.", "आप संवेदनशील हैं और आपको अपनापन चाहिए।"),
    ("You are big-hearted and need appreciation.", "आप बड़े दिल वाले हैं और आपको सराहना चाहिए।"),
    ("You think things through and can worry.", "आप हर बात पर सोचते हैं और चिंता कर सकते हैं।"),
    ("You need harmony and dislike conflict.", "आपको सामंजस्य चाहिए और टकराव पसंद नहीं।"),
    ("You feel deeply, stay guarded and are very loyal.", "आपकी भावनाएँ गहरी और छिपी हैं, और निष्ठा मज़बूत।"),
    ("You are hopeful and need space.", "आप आशावादी हैं और आपको खुली जगह चाहिए।"),
    ("You hold feelings in and stay steady under pressure.", "आप भावनाओं में संयमित हैं और दबाव में स्थिर रहते हैं।"),
    ("You are thoughtful and value your freedom.", "आप विचारशील हैं और आपको अपनी आज़ादी प्यारी है।"),
    ("You feel for others and need quiet time.", "आप दूसरों का दर्द समझते हैं और आपको अकेला समय चाहिए।"),
)

_HOUSE_PLANET: dict[str, Pair] = {
    "job": ("Your career planet", "आपके करियर का ग्रह"),
    "marriage": ("Your marriage planet", "आपके विवाह का ग्रह"),
    "money": ("Your money planet", "आपके धन का ग्रह"),
    **extra.HOUSE_PLANET,
}
_TOPIC: dict[str, Pair] = {"job": ("career", "करियर"), "marriage": ("marriage", "विवाह"), "money": ("money", "धन"),
                            **extra.TOPIC_WORD}

# What the running sub-period favours, shortened from chart_meanings.json (dasha).
_ADVICE: dict[str, Pair] = {
    "Sun": ("It favours confidence, so make this choice yourself.", "यह आत्मविश्वास का समय है, इसलिए फ़ैसला खुद लें।"),
    "Moon": ("Moods shift more now, so sleep on it first.", "मन अभी ज़्यादा बदलता है, इसलिए पहले थोड़ा रुककर सोचें।"),
    "Mars": ("It gives you drive. Act, but don't rush.", "यह जोश देता है। कदम उठाएँ, पर जल्दबाज़ी न करें।"),
    "Mercury": ("It favours clear talk, so get it in writing.", "यह साफ़ बातचीत का समय है, इसलिए सब लिखित में लें।"),
    "Jupiter": ("It favours growth, so ask someone wise first.", "यह विकास का समय है, इसलिए पहले किसी समझदार से सलाह लें।"),
    "Venus": ("It favours comfort and closeness, so keep a balance.", "यह सुख और अपनेपन का समय है, इसलिए संतुलन रखें।"),
    "Saturn": ("It rewards patience, so check everything twice.", "यह धैर्य का फल देता है, इसलिए सब दो बार जाँचें।"),
    "Rahu": ("It pulls you to new things, so check the facts first.", "यह नई चीज़ों की ओर खींचता है, इसलिए पहले तथ्य जाँचें।"),
    "Ketu": ("It turns you inward, so keep only what matters.", "यह भीतर की ओर मोड़ता है, इसलिए वही रखें जो ज़रूरी है।"),
}
_TIMING: Pair = ("So the date you choose matters.", "इसलिए आप कौन सी तारीख चुनते हैं, यह मायने रखता है।")

_VERDICT: dict[str, Pair] = {
    "best": ("{day} is a very good day for {task}.", "{day} {task} के लिए बहुत अच्छा दिन है।"),
    "good": ("{day} is a good day for {task}.", "{day} {task} के लिए अच्छा दिन है।"),
    "okay": ("{day} is an ordinary day for {task}.", "{day} {task} के लिए सामान्य दिन है।"),
    "avoid": ("{day} is not a day I would pick for {task}.", "{day} को मैं {task} के लिए नहीं चुनूँगा।"),
}


class MoonUnknown(Exception):
    """The saved birth details give no Moon sign."""


@dataclass(frozen=True)
class Event:
    """The date the person asked about, already checked by the muhurta rules."""
    task: str
    day: muhurta.MuhurtaDay
    better: bool  # at least one better date exists ahead


def day_text(d: date) -> Pair:
    en, hi = _MONTHS[d.month - 1]
    return f"{d.day} {en} {d.year}", f"{d.day} {hi} {d.year}"


def _join(*parts: Pair | None) -> Pair:
    kept = [p for p in parts if p]
    return " ".join(p[0] for p in kept), " ".join(p[1] for p in kept)


def _fill(template: Pair, **kw: Pair | str) -> Pair:
    def pick(i: int) -> dict[str, str]:
        return {k: v if isinstance(v, str) else v[i] for k, v in kw.items()}
    return template[0].format(**pick(0)), template[1].format(**pick(1))


def _planet(key: str) -> Pair:
    return zodiac.PLANET_NAMES[key]


@dataclass(frozen=True)
class _Person:
    sign: int
    nakshatra: int | None      # 1..27, only with a birth time
    longitude: float | None    # of the Moon, only with a birth time
    chart: dict | None
    lacks: Pair = ("birth time", "जन्म समय")  # why there is no chart

    @property
    def moon(self) -> Pair:
        """"Hasta" with a birth time, else the Moon sign."""
        return names.NAKSHATRA[self.nakshatra - 1] if self.nakshatra else zodiac.SIGNS[self.sign - 1]


def _person(profile: BirthProfile) -> _Person:
    if not profile.exact:
        sign = service.moon_sign_of(profile)
        if sign is None:
            raise MoonUnknown
        return _Person(sign, None, None, None, *([] if profile.birth_time is None else [("birth city", "जन्म का शहर")]))
    chart = love_reading.chart_for(profile)
    moon = next(p for p in chart["planets"] if p["key"] == "Moon")
    return _Person(moon["sign"], moon["nakshatra"], moon["longitude"], chart)


def _periods(chart: dict) -> list[tuple[str, dict]]:
    """Every (main period lord, sub-period), in order."""
    return [(m["lord"], a) for m in chart["dasha"]["mahadashas"] for a in m["antardashas"]]


def _running(chart: dict | None, moment: datetime) -> int | None:
    if chart is None:
        return None
    return next((i for i, (_, a) in enumerate(_periods(chart)) if a["start"] <= moment < a["end"]), None)


def _period_names(main: str, sub: str) -> Pair:
    a, b = _planet(main), _planet(sub)
    return a if main == sub else (f"{a[0]} and {b[0]}", f"{a[1]} और {b[1]}")


def _transit(planet: Literal["Jupiter", "Saturn"], moon_sign: int, moment: datetime) -> int:
    body = ephem.JUPITER if planet == "Jupiter" else ephem.SATURN
    return house_from(zodiac.sign_of(ephem.body_position(ephem.datetime_to_jd(moment), body)[0]), moon_sign)


def _jupiter_line(moon_sign: int, moment: datetime) -> Pair:
    return _fill(("Jupiter brings growth now to one part of your life: {area}.",
                  "गुरु अभी आपके जीवन के इस हिस्से में विकास लाता है: {area}।"),
                 area=plain.HOUSE_AREA[_transit("Jupiter", moon_sign, moment)])


def _saturn_line(moon_sign: int, moment: datetime) -> Pair:
    return _fill(("Saturn asks for patience in this part: {area}.", "शनि इस हिस्से में धैर्य माँगता है: {area}।"),
                 area=plain.HOUSE_AREA[_transit("Saturn", moon_sign, moment)])


def _moon_line(name: str, me: _Person) -> Pair:
    return _fill(("{name}, your Moon is in {moon}. {trait}", "{name}, आपका चंद्रमा {moon} में है। {trait}"),
                 name=name, moon=me.moon, trait=_MOON[me.sign - 1])


def _now_line(me: _Person, moment: datetime, topic: str | None) -> Pair | None:
    """The running period, until when, and what it favours."""
    i = _running(me.chart, moment)
    if i is None:
        return None
    main, sub = _periods(me.chart)[i]
    lord = me.chart["houses"][HOUSE[topic] - 1]["lord"] if topic else None
    until = day_text(sub["end"].date())
    head = _fill(("You are in {period} until {until}.", "आप {until} तक {period} की दशा में हैं।"),
                 period=_period_names(main, sub["lord"]), until=until)
    rules = _fill(("{planet} also rules your {topic}.", "{planet} आपके {topic} का स्वामी भी है।"),
                  planet=_planet(lord), topic=_TOPIC[topic]) if lord in (main, sub["lord"]) else None
    return _join(head, rules, _ADVICE[sub["lord"]])


def _next_line(me: _Person, moment: datetime) -> Pair | None:
    i = _running(me.chart, moment)
    periods = _periods(me.chart) if me.chart else []
    if i is None or i + 1 >= len(periods):
        return None
    (main, _), (next_main, nxt) = periods[i], periods[i + 1]
    if next_main != main:
        head = _fill(("{planet} starts right after, for {years} years.", "उसके ठीक बाद {planet} की दशा शुरू होती है, {years} साल के लिए।"),
                     planet=_planet(next_main), years=str(int(dasha.YEARS[next_main])))
        about = next_main
    else:
        head = _fill(("{planet} comes next, until {until}.", "उसके बाद {planet} आता है, {until} तक।"),
                     planet=_planet(nxt["lord"]), until=day_text(nxt["end"].date()))
        about = nxt["lord"]
    theme = _fill(("It is about {hint}.", "इसके विषय हैं: {hint}।"), hint=plain.PLANET_HINT[about])
    return _join(head, theme, _TIMING)


def _match_line(me: _Person, other: _Person) -> Pair:
    if me.longitude is not None and other.longitude is not None:
        result = matching.match(matching.Moon(me.longitude), matching.Moon(other.longitude))
        _, en, hi = match_text.band(result["total"])
        ranked = sorted(result["parts"], key=lambda p: (p["points"] / p["max"], p["max"]))
        weak, strong = ranked[0], ranked[-1]
        head = _fill(("You match {total} out of {max}: {band}.", "आपका मेल {max} में से {total} है: {band}।"),
                     total=f"{result['total']:g}", max=str(result["max"]), band=(en[0].lower() + en[1:], hi))
        good = _fill(("Your strongest part is {part}.", "आपका सबसे मज़बूत पक्ष है {part}।"),
                     part=_part(strong["key"])) if strong["points"] else None
        talk = _fill(("Talk about {part}.", "{part}: इस पर साथ बैठकर बात करें।"),
                     part=_part(weak["key"])) if weak["points"] < weak["max"] else None
        return _join(head, good, talk)
    mind = matching.graha_maitri_points(zodiac.SIGN_LORDS[me.sign - 1], zodiac.SIGN_LORDS[other.sign - 1])
    bond = matching.bhakoot_points(me.sign, other.sign)
    timeless = _Person.lacks in (p.lacks for p in (me, other) if p.chart is None)
    lacks = ("birth times", "जन्म समय") if timeless else ("birth cities", "जन्म का शहर")
    return _fill(("Without both {lacks} I compare your Moon signs only. Friendship of minds: {mind} of 5. Shared life: {bond} of 7.",
                  "दोनों का {lacks} न होने से मैं केवल चंद्र राशियाँ मिलाता हूँ। मन की मित्रता: 5 में से {mind}। साझा जीवन: 7 में से {bond}।"),
                 mind=f"{mind:g}", bond=f"{bond:g}", lacks=lacks)


_PART: dict[str, Pair] = {
    "varna": ("how you both see life", "जीवन को देखने का नज़रिया"),
    "vashya": ("how easily you move each other", "एक-दूसरे पर असर"),
    "tara": ("how your birth stars get on", "जन्म नक्षत्रों का मेल"),
    "yoni": ("physical ease", "शारीरिक सहजता"),
    "graha_maitri": ("friendship of minds", "मन की मित्रता"),
    "gana": ("how your tempers fit", "स्वभाव का मेल"),
    "bhakoot": ("your shared life", "साझा जीवन"),
    "nadi": ("health and energy", "स्वास्थ्य और ऊर्जा"),
}


def _part(key: str) -> Pair:
    return _PART[key]


def _event_messages(name: str, me: _Person, event: Event) -> list[Pair]:
    d = event.day
    first = _fill(("{name}, {verdict}", "{name}, {verdict}"), name=name,
                  verdict=_fill(_VERDICT[d.rating], day=day_text(d.date), task=TASK_NAME[event.task]))
    if d.avoid:
        why = d.avoid[0]
    else:
        why = d.windows[0].reasons[0] if d.windows and d.windows[0].reasons else None
    second = _join(
        (f"{why.en}.", f"{why.hi}।") if why else ("Little speaks for or against it.", "इसके पक्ष या विपक्ष में कुछ ख़ास नहीं है।"),
        ("The hour matters too: every day has its Rahu Kaal.", "समय भी मायने रखता है: हर दिन राहु काल होता है।"))
    # Noon in the event's own zone would need the place; a period runs for months, so noon UTC names the same one.
    noon = datetime(d.date.year, d.date.month, d.date.day, 12, tzinfo=timezone.utc)
    i = _running(me.chart, noon)
    if i is None:
        third = _join(_moon_line_short(me), _jupiter_line(me.sign, noon))
    else:
        main, sub = _periods(me.chart)[i]
        third = _join(_fill(("On that day you are in {period}.", "उस दिन आप {period} की दशा में होंगे।"),
                            period=_period_names(main, sub["lord"])), _ADVICE[sub["lord"]])
    return [first, second, third]


def _moon_line_short(me: _Person) -> Pair:
    return _fill(("Your Moon is in {moon}.", "आपका चंद्रमा {moon} में है।"), moon=me.moon)


def _event_when(event: Event) -> Pair:
    day = day_text(event.day.date)
    if event.day.windows and event.better:
        return _fill(("Your best time on {day}, and better dates", "{day} को आपका सबसे अच्छा समय, और बेहतर तारीखें"), day=day)
    if event.day.windows:
        return _fill(("Your best time on {day}", "{day} को आपका सबसे अच्छा समय"), day=day)
    return _fill(("Better dates for {task}", "{task} के लिए बेहतर तारीखें"), task=TASK_NAME[event.task])


def compose(choice: Choice, name: str, profile: BirthProfile, moment: datetime, partner: BirthProfile | None = None,
            event: Event | None = None, topic: str | None = None) -> dict:
    """The question, three messages and what the locked card promises, each as {"en", "hi"}."""
    me = _person(profile)
    theme = (topic or "general") if choice == "other" else choice
    if choice == "date":
        assert event is not None
        question = _fill(_QUESTION["date"], day=day_text(event.day.date), task=TASK_NAME[event.task])
        messages, when = _event_messages(name, me, event), _event_when(event)
    else:
        question, when = _QUESTION[theme], _WHEN[theme]
        now_line = _now_line(me, moment, theme)
        if choice == "marriage":
            assert partner is not None
            question = _fill(question, name=partner.label)
            other = _person(partner)
            first = _fill(("{name}, your Moon is in {moon}. {them}'s Moon is in {their}. {trait}",
                           "{name}, आपका चंद्रमा {moon} में है और {them} का {their} में। {trait}"),
                          name=name, moon=me.moon, them=partner.label, their=other.moon, trait=_MOON[me.sign - 1])
            messages = [first, _match_line(me, other),
                        now_line or _join(_jupiter_line(me.sign, moment), _TIMING)]
        elif me.chart is not None:
            lord = me.chart["houses"][HOUSE[theme] - 1]["lord"]
            house = next(p["house"] for p in me.chart["planets"] if p["key"] == lord)
            planet = _fill(("{what} is {planet}, placed in {area}.", "{what} {planet} है। कुंडली में इसका क्षेत्र: {area}।"),
                           what=_HOUSE_PLANET[theme], planet=_planet(lord), area=plain.HOUSE_AREA[house])
            messages = [_join(_moon_line(name, me), planet),
                        now_line or _jupiter_line(me.sign, moment),
                        _join(extra.TIP[theme], _TIMING) if theme in extra.TIP
                        else _next_line(me, moment) or _join(_saturn_line(me.sign, moment), _TIMING)]
        else:
            messages = [_join(_moon_line(name, me), _fill((
                            "Without your {lacks} I read from your Moon sign.",
                            "{lacks} न होने से मैं आपकी चंद्र राशि से देखता हूँ।"), lacks=me.lacks)),
                        _jupiter_line(me.sign, moment),
                        _join(_saturn_line(me.sign, moment), extra.TIP.get(theme, _TIMING))]
    texts = {"question": _out(question), "messages": [_out(m) for m in messages], "when_line": _out(when)}
    if choice == "other":
        texts["topic"] = theme  # which dates to show once paid; the person's own words are not kept
    return texts


def _out(p: Pair) -> dict[str, str]:
    return {"en": p[0], "hi": p[1]}


def find_dates(task: str, first: date, lat: float, lon: float, tz: str, birth_nak: int | None = None,
               above: str = "okay", wanted: int = WANTED, skip: date | None = None) -> list[muhurta.MuhurtaDay]:
    """The next days that the muhurta rules rate higher than ``above``, from ``first`` on. Usually found within a month."""
    out: list[muhurta.MuhurtaDay] = []
    for start in range(0, _HORIZON, _STEP):
        for d in muhurta.evaluate_range(task, first + timedelta(days=start), _STEP, lat, lon, tz, None, birth_nak):
            if d.date != skip and ORDER[d.rating] > ORDER[above]:
                out.append(d)
                if len(out) == wanted:
                    return out
    return out
