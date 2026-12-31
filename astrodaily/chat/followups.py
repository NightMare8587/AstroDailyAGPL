"""Follow-ups: an upcoming event the person mentions, which Dhruv may ask about if they say yes.

The model notices the event while it writes the normal reply: it ends the reply with one marker line, which is cut out
here before anyone sees it. Everything in the marker is checked by code (date, kind, length, excluded topics); anything
wrong is dropped without a trace in the reply.
"""
import json
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ChatMessage, DhruvFollowup, utcnow
from .safety import breaks_tone_rules, is_crisis

log = logging.getLogger("astrodaily.chat")

KINDS = ("interview", "exam", "travel", "meeting", "move", "purchase", "family_event", "relationship_talk", "result", "other")
OFFERED, ACCEPTED = "offered", "accepted"
MAX_LABEL, MIN_DAYS, MAX_DAYS = 60, 1, 60
MAX_ACCEPTED = 10
OFFER_LIFE = timedelta(days=7)
KEEP_AFTER_EVENT = timedelta(days=30)
LUCK, ASK = "fl:", "fa:"  # the notification_log kinds, followed by the start of the follow-up's id
LUCK_AT, ASK_AT, ASK_NEXT_DAY_AT = time(8), time(19), time(11)


def enabled() -> bool:
    return get_settings().dhruv_followups_enabled


# ---------------------------------------------------------------- what the model is told

_NOTE = """

UPCOMING EVENTS (a silent note for the app, never part of the reply): only when the person's LATEST message says that \
they themselves have an upcoming event on a day you can work out, between tomorrow and 60 days from today, add one last \
line after your complete reply, exactly in this form:
<<FOLLOWUP_EVENT {{"kind": "interview", "label": "job interview", "date": "YYYY-MM-DD"}}>>
- kind: one of {kinds}.
- label: at most 50 characters, a short name for the event in the person's language, without a date, a person's name \
or a phone number.
- date: work it out from the CALENDAR below. If it takes several days, add "end_date": "YYYY-MM-DD".
- Add nothing when there is no event, the day is unclear, it is already over, it was only mentioned earlier, or it comes \
from the CONTEXT and not from the person.
- NEVER add it for anything about health, a doctor or treatment, pregnancy, death or a funeral, courts, police or other \
legal trouble, self-harm or a crisis, abuse or violence, or about a child.
- Never mention this line, and do not offer or promise to remind them or to ask later: the app does that itself.
CALENDAR (the person's own time zone): today is {today}. {days}."""


def prompt_note(today: date) -> str:
    days = "; ".join(f"{d:%A} {d.isoformat()}" for d in (today + timedelta(days=n) for n in range(1, 15)))
    return _NOTE.format(kinds=", ".join(KINDS), today=f"{today:%A} {today.isoformat()}", days=days)


# ---------------------------------------------------------------- cutting the marker out of the reply

_WORD = "FOLLOWUP_EVENT"
_JUNK = r"[\s`*<\[({]*"
_OPEN = re.compile(rf"{_JUNK}(?:<<|{_WORD})", re.IGNORECASE)
_CLOSE = re.compile(r"\}\s*>>[\s`*]*")
# What could still turn into a marker when more text arrives: loose brackets or spaces, and a started keyword.
_MAYBE = re.compile(_JUNK + "(?:" + "|".join(_WORD[:n] for n in range(len(_WORD) - 1, 0, -1)) + r")?\Z", re.IGNORECASE)


def split_marker(raw: str, final: bool = True) -> tuple[str, list[str]]:
    """(what the person may see, the marker texts). An unclosed marker hides everything after it. While the reply is
    still arriving (``final=False``) the end is also held back when it could be the start of a marker."""
    shown, notes, at = [], [], 0
    while (m := _OPEN.search(raw, at)) is not None:
        shown.append(raw[at:m.start()])
        end = _CLOSE.search(raw, m.end())
        notes.append(raw[m.end():end.start() + 1 if end else len(raw)])
        if end is None:
            return "".join(shown), notes
        at = end.end()
        if at < len(raw):
            shown.append("\n")
    rest = raw[at:]
    if not final:
        rest = rest[:_MAYBE.search(rest).start()]
        if not rest and shown and shown[-1] == "\n":
            shown.pop()
    shown.append(rest)
    return "".join(shown), notes


class MarkerFilter:
    """Feeds streamed pieces through ``split_marker``: gives back only text that is certainly part of the reply."""

    def __init__(self) -> None:
        self._raw, self._sent = "", 0

    def feed(self, piece: str) -> str:
        self._raw += piece
        return self._new(split_marker(self._raw, final=False)[0])

    def finish(self) -> str:
        return self._new(split_marker(self._raw)[0].rstrip())

    def _new(self, text: str) -> str:
        out, self._sent = text[self._sent:], max(self._sent, len(text))
        return out


# ---------------------------------------------------------------- checking it

def _plain(text: str) -> str:
    """One spelling for Hindi: the dot under a letter (ज़ / ज) is left out, however it was typed."""
    return unicodedata.normalize("NFC", text).replace("\u093c", "")


def _any_case(pattern: str) -> re.Pattern[str]:
    return re.compile(_plain(pattern), re.IGNORECASE)


def _words(*english: str) -> str:
    return r"\b(?:" + "|".join(english) + r")\b"


# Topics that never become a follow-up, in English, Hindi and Hindi typed in Latin letters. On purpose too wide: a
# missed offer costs nothing.
_EXCLUDED = _any_case("|".join((
    # health
    _words(r"doctors?", r"dr", r"hospitals?", r"clinic", r"surger(?:y|ies)", r"surgical", r"operations?", r"biops(?:y|ies)", r"scans?",
           r"mri", r"x-?ray", r"ultrasound", r"sonography", r"medical", r"medicines?", r"medication", r"treatments?", r"therap(?:y|ist)",
           r"psychiatr\w*", r"counsell?ing", r"check-?up", r"dentist", r"dental", r"blood tests?", r"health", r"cancer", r"chemo\w*",
           r"dialysis", r"disease", r"illness", r"diagnos\w*", r"vaccin\w*", r"injections?", r"transplant", r"rehab",
           r"tumou?rs?", r"bypass", r"angioplasty", r"angiography", r"kidneys?", r"lasik", r"heart(?![- ]to[- ]heart)(?<!to-heart)(?<!to heart)",
           r"daktar", r"aspatal", r"haspatal", r"ilaa?j", r"dawai?", r"bimaa?ri?", r"sehat", r"tabiyat"),
    r"डॉक्टर|डाक्टर|अस्पताल|हॉस्पिटल|क्लिनिक|सर्जरी|ऑपरेशन|आपरेशन|बायोप्सी|स्कैन|एमआरआई|एक्स-?रे|इलाज|दवा|थेरेपी|थैरेपी|बीमार|सेहत|स्वास्थ्य|"
    r"तबीयत|कैंसर|कीमो|डायलिसिस|चेक-?अप|दाँत|दांत|खून की जाँच|खून की जांच|टीका|मेडिकल|"
    r"ट्यूमर|बाईपास|बायपास|एंजियोप्लास्टी|एंजियोग्राफी|किडनी|गुर्दे|लेसिक|लेज़िक|हार्ट|दिल का दौरा|दिल की जाँच|दिल की जांच",
    # pregnancy
    _words(r"pregnan\w*", r"due date", r"deliver(?:y|ies)", r"ivf", r"iui", r"miscarriage", r"abortion", r"fertility", r"labou?r pain",
           r"c-?section", r"baby shower", r"garbh\w*", r"god ?bharai",
           # "I'm due on the 5th", "we are expecting in May", but not "I'm due to travel" or "expecting a call"
           r"(?:i['’]?m|i am|she['’]?s|she is|we['’]?re|we are|(?:wife|sister)(?:['’]?s| is)) (?:due|expecting)"
           r"(?=\s*(?:$|[.,!?]|(?:in|on|next|this|tomorrow|soon|any)\b))"),
    r"गर्भ|प्रेग्नेंसी|प्रेगनेंसी|प्रेग्नेंट|डिलीवरी|प्रसव|आईवीएफ|गोद ?भराई",
    # death
    _words(r"funerals?", r"death", r"dea?d", r"died", r"dies", r"dying", r"passed away", r"last rites", r"cremation", r"burial", r"memorial",
           r"condolence", r"obituary", r"shraa?ddh?", r"barsi", r"ter(?:a|e)h?vi\w*", r"antim sanskar", r"asthi", r"maut", r"dehant"),
    r"मृत्यु|मौत|देहांत|निधन|अंतिम संस्कार|अंत्येष्टि|श्राद्ध|बरसी|तेरहवीं|अस्थि|गुज़र ग|गुजर ग|श्रद्धांजलि|शोक",
    # legal trouble
    _words(r"courts?", r"lawyers?", r"attorney", r"advocate", r"legal", r"lawsuits?", r"hearing", r"trial", r"bail", r"police", r"fir",
           r"arrest\w*", r"jail", r"prison", r"divorce\w*", r"custody", r"alimony", r"judge", r"case", r"summons", r"probation",
           r"inherit\w*", r"probate", r"disputes?", r"(?:last|a|my|his|her|their|the|\w+['’]s) will(?= (?:is|on|reading|tomorrow|next|this)\b|\s*(?:$|[.,!?]))",
           r"will reading", r"wasiyat", r"vasiyat", r"kachehri", r"kacheri", r"vakee?l", r"talaa?q", r"mukadm\w*", r"adaa?lat", r"thaa?na"),
    r"अदालत|कोर्ट|वकील|कचहरी|मुक़दम|मुकदम|मुक़द्दम|मुकद्दम|कानूनी|क़ानूनी|ज़मानत|जमानत|पुलिस|थाने|थाना|गिरफ़्तार|गिरफ्तार|जेल|तलाक|तलाक़|पेशी|सुनवाई|केस|वसीयत|उत्तराधिकार|संपत्ति का बँटवारा|संपत्ति का बंटवारा|विवाद",
    # abuse and violence
    _words(r"abus\w*", r"violen\w*", r"assault\w*", r"harass\w*", r"rap(?:e|ed|ist)", r"molest\w*", r"threat\w*", r"beats? me", r"beating",
           r"hits? me", r"hitting me", r"stalk\w*", r"blackmail\w*", r"domestic", r"maa?r-? ?peet"),
    r"मारपीट|मार-पीट|मारता|मारते|पीटता|पीटते|हिंसा|शोषण|उत्पीड़न|बलात्कार|छेड़छाड़|धमक|ब्लैकमेल",
    # anything about a child
    _words(r"child\w*", r"kids?", r"bab(?:y|ies)", r"infant", r"toddler", r"sons?", r"daughters?", r"grand(?:son|daughter|child|kid)\w*",
           r"nephews?", r"nieces?", r"minor", r"teenage\w*", r"parent-?\s?teacher", r"ptm", r"school admission", r"kindergarten",
           r"nursery", r"mundan", r"naamkaran", r"adoption", r"beta", r"bete", r"beti", r"bitiya", r"bac+h+(?:[aeo]|on)", r"bachch\w*"),
    r"बच्च|बेटा|बेटे|बेटी|बिटिया|शिशु|नवजात|पोता|पोती|नाती|नातिन|भतीज|भांज|भाँज|मुंडन|नामकरण|नर्सरी",
)))

# A day or date in the message itself, so an event talked about earlier is not offered again and again.
_A_DAY = _any_case(
    r"[0-9०-९]|" + _words(
        r"tomorrow", r"tmrw?", r"tmw", r"day after", r"next", r"coming", r"upcoming", r"weekend", r"weeks?", r"fortnight", r"months?", r"days",
        r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?", r"mon", r"tues?", r"wed", r"thu(?:rs?)?", r"fri", r"sat", r"sun",
        r"jan(?:uary)?", r"feb(?:ruary)?", r"mar(?:ch)?", r"apr(?:il)?", r"may", r"june?", r"july?", r"aug(?:ust)?", r"sept?(?:ember)?",
        r"oct(?:ober)?", r"nov(?:ember)?", r"dec(?:ember)?",
        r"kal", r"parson?", r"agl[aei]", r"hafte", r"mahine", r"ta?a?ree?kh", r"somvaa?r", r"mangalvaa?r", r"budh?vaa?r", r"guruvaa?r",
        r"shukr[av]*vaa?r", r"shanivaa?r", r"ravivaa?r", r"itvaa?r")
    + r"|कल|परसों|अगले|अगली|हफ़्ते|हफ्ते|सप्ताह|महीने|दिन बाद|दिनों में|तारीख|तारीख़|सोमवार|मंगलवार|बुधवार|गुरुवार|बृहस्पतिवार|शुक्रवार|शनिवार|रविवार|"
      r"इतवार|जनवरी|फ़रवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर")


@dataclass(frozen=True)
class Event:
    kind: str
    label: str
    day: date
    end: date | None = None


def is_excluded(text: str) -> bool:
    return bool(_EXCLUDED.search(_plain(text))) or is_crisis(text)


def _day(value: object) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip(), re.ASCII):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def parse_event(note: str, today: date) -> Event | None:
    """The marker's content, or None when anything about it is not exactly as asked."""
    start, end = note.find("{"), note.rfind("}")
    try:
        data = json.loads(note[start:end + 1]) if 0 <= start < end else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    kind, label, day = data.get("kind"), data.get("label"), _day(data.get("date"))
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(label, str) or day is None:
        return None
    label = " ".join(re.sub("[\u200c\u200d]", "", label).split()).strip(" .।!\"'")
    if (not label or len(label) > MAX_LABEL or not label.isprintable() or re.search(r"[<>{}\[\]\\]|https?:|www\.|\d{5,}", label)
            or not re.search(r"[^\W\d_]", label) or breaks_tone_rules(label)):
        return None
    if not MIN_DAYS <= (day - today).days <= MAX_DAYS:
        return None
    last = None
    if data.get("end_date") is not None:
        last = _day(data["end_date"])
        if last is None or last < day or (last - today).days > MAX_DAYS:
            return None
    return Event(kind, label, day, last if last != day else None)


def find_event(notes: list[str], message: str, said: list[str], reply: str, today: date) -> Event | None:
    """The event to offer, or None. ``said`` is what the person wrote just before: the topic may be there, not in the
    message that names the day."""
    if not notes or not _A_DAY.search(_plain(message)):
        return None
    event = next((e for e in (parse_event(n, today) for n in notes) if e is not None), None)
    if event is None or any(is_excluded(t) for t in (event.label, message, reply, *said)):
        return None
    return event


# ---------------------------------------------------------------- the stored rows

def last_day(f: DhruvFollowup) -> date:
    return f.end_date or f.event_date


def is_open_offer(f: DhruvFollowup, today: date, now: datetime | None = None) -> bool:
    created = f.created_at if f.created_at.tzinfo else f.created_at.replace(tzinfo=timezone.utc)
    return f.status == OFFERED and (now or utcnow()) - created < OFFER_LIFE and last_day(f) >= today


def accepted_count(db: Session, user_id: uuid.UUID, today: date) -> int:
    """How many accepted events are still to come."""
    return db.scalar(select(func.count(DhruvFollowup.id)).where(
        DhruvFollowup.user_id == user_id, DhruvFollowup.status == ACCEPTED,
        func.coalesce(DhruvFollowup.end_date, DhruvFollowup.event_date) >= today)) or 0


def offer(db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, event: Event, today: date,
          now: datetime) -> DhruvFollowup | None:
    """Store the event as an offer (the caller commits). None when there is nothing to ask: it is already accepted, or
    ten are. Never raises for a database problem: the reply matters more."""
    try:
        with db.begin_nested():
            same_day = db.scalars(select(DhruvFollowup).where(
                DhruvFollowup.user_id == user_id, DhruvFollowup.event_date == event.day)).all()
            known = next((f for f in same_day if f.kind == event.kind or f.label.casefold() == event.label.casefold()), None)
            if known is not None:
                if known.status == ACCEPTED:
                    return None
                known.created_at = now  # mentioned again: the seven days to answer start again
                return known
            if accepted_count(db, user_id, today) >= MAX_ACCEPTED:
                return None
            row = DhruvFollowup(user_id=user_id, conversation_id=conversation_id, kind=event.kind, label=event.label,
                                event_date=event.day, end_date=event.end, status=OFFERED, created_at=now)
            db.add(row)
            db.flush()
            return row
    except SQLAlchemyError as exc:  # for example the same event from a second message at the same moment
        log.info("follow-up not stored: %s", type(exc).__name__)
        return None


def purge(db: Session, now: datetime) -> None:
    """Remove offers nobody answered in 7 days, and everything 30 days after its event. Runs with every delivery run,
    also while the feature is switched off."""
    db.execute(delete(DhruvFollowup).where(or_(
        (DhruvFollowup.status == OFFERED) & (DhruvFollowup.created_at <= now - OFFER_LIFE),
        func.coalesce(DhruvFollowup.end_date, DhruvFollowup.event_date) < (now - KEEP_AFTER_EVENT).date()))
        .execution_options(synchronize_session=False))
    db.commit()


# ---------------------------------------------------------------- when to send, and when not to

@dataclass(frozen=True)
class Send:
    followup: DhruvFollowup
    kind: str       # the notification_log kind: LUCK or ASK and the start of the follow-up's id
    at: datetime    # local


def sends_on(f: DhruvFollowup, day: date, tz) -> list[Send]:
    """The messages of an accepted event that belong to this local day: good luck in the morning, the question in the
    evening, or at 11:00 the next day after a trip or something that took several days."""
    tag, out = f.id.hex[:8], []
    if f.event_date == day:
        out.append(Send(f, LUCK + tag, datetime.combine(day, LUCK_AT, tzinfo=tz)))
    later = f.kind == "travel" or f.end_date is not None
    if last_day(f) + timedelta(days=int(later)) == day:
        out.append(Send(f, ASK + tag, datetime.combine(day, ASK_NEXT_DAY_AT if later else ASK_AT, tzinfo=tz)))
    return out


_KIND_WORDS = {
    "interview": r"interviews?|इंटरव्यू|साक्षात्कार", "exam": r"exams?|tests?|papers?|परीक्षा|पेपर|एग्ज़ाम|एग्जाम",
    "travel": r"trips?|travel\w*|flights?|journey|yatra|यात्रा|सफ़र|सफर|फ्लाइट", "meeting": r"meetings?|मीटिंग|मुलाक़ात|मुलाकात",
    "move": r"moved?|moving|shift\w*|शिफ्ट|शिफ़्ट", "purchase": r"buy|bought|purchased?|ख़रीद\w*|खरीद\w*",
    "family_event": r"wedding|party|function|engagement|puja|शादी|सगाई|पूजा|फंक्शन",
    "relationship_talk": r"talk\w*|spoke|told (?:him|her|them)|बात", "result": r"results?|रिज़ल्ट|रिजल्ट|नतीजा|परिणाम", "other": r"(?!)",
}
_CALLED_OFF = _any_case(r"cancel\w*|postpon\w*|resched\w*|called off|pushed to|moved to|रद्द|कैंसल|कैंसिल|टल ग|आगे बढ़|not happening")
_HOW_IT_WENT = _any_case(
    r"\b(?:(?:it|that|everything|all) went\b|went (?:really |very |quite |so |pretty )?(?:well|fine|good|great|ok|okay|bad|badly|smooth\w*|awful\w*|terribl\w*)\b"
    r"|it was (?:really |very |quite |so |pretty )?(?:good|great|ok|okay|fine|bad|terrible|hard|tough|easy|amazing|nice|awful)\b"
    r"|(?:i|we) (?:passed|failed|cleared|got (?:it|in|selected|rejected|the (?:job|offer)))\b"
    r"|(?:accha|acha|achha|theek|thik|badhiya|bura|kharab)\s+(?:raha|rahi|gaya|gayi|hua|hui|tha|thi)\b)"
    r"|(?:अच्छा|अच्छी|ठीक|बढ़िया|बुरा|बुरी|ख़राब|खराब|शानदार|मुश्किल)\s+(?:रहा|रही|गया|गई|गयी|हुआ|हुई|था|थी)")
_PAST = _any_case(
    r"\b(?:went|was|were|did|done|over|finished|passed|failed|cleared|got|talked|spoke|told|bought|reached|arrived|back|"
    r"tha|thi|gaya|gayi|hua|hui)\b|(?<![ऀ-ॿ])(?:था|थी|थे|गया|गई|गयी|गए|हुआ|हुई|चुका|चुकी)(?![ऀ-ॿ])")


def _names_event(f: DhruvFollowup, text: str) -> bool:
    words = [re.escape(w) for w in re.findall(r"[\wऀ-ॿ]+", _plain(f.label)) if len(w) > 3]
    return _any_case(rf"(?<!\w)(?:{'|'.join([_KIND_WORDS[f.kind], *words])})(?!\w)").search(text) is not None


def already_told(db: Session, f: DhruvFollowup, tz) -> bool:
    """A simple look at what the person wrote since: the event was called off or moved, or (from the event's own day on)
    they said how it went. Then there is nothing left to wish or ask."""
    from_day = datetime.combine(f.event_date, time(0), tzinfo=tz).astimezone(timezone.utc)
    rows = db.execute(select(ChatMessage.text, ChatMessage.created_at).where(
        ChatMessage.conversation_id == f.conversation_id, ChatMessage.role == "user",
        ChatMessage.created_at > f.created_at)).all()
    for text, at in rows:
        text = _plain(text)
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        named = _names_event(f, text)
        if named and _CALLED_OFF.search(text):
            return True
        if at >= from_day and (_HOW_IT_WENT.search(text) or (named and _PAST.search(text))):
            return True
    return False
