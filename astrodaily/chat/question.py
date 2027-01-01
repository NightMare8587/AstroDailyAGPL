"""What a chat message asks for, worked out in code: whether the model may see score numbers, and how much of the day's
facts it gets. The model repeats what it is given, so it is given less. English, Hindi and Hindi in Latin letters.
When unsure, keep the facts."""
import re
import unicodedata
from collections.abc import Sequence

# Hindi ranges below leave out U+0964 and U+0965: the danda ends a sentence and is no part of the word before it.
_LATIN = re.compile(r"[a-z]+")
_HINDI = re.compile(r"[ऀ-ॣ०-ॿ]+")

_SCORE = re.compile(
    r"\b(?:scor(?:e|es|ed|ing)|rat(?:e|es|ed|ing)|marks?|percent(?:age)?|numbers?|points?|ank)\b|\d\s*%|"
    r"\bout of (?:5|five|10|ten)\b|\b[1-5]\s*/\s*5\b|"
    r"\b[1-5] (?:me|mein) se\b|\b(?:5|paa?nch) (?:me|mein) se\b|"
    r"\b(?:why|kyun?|kyon) (?:is it |only |a )?[1-5]\b|\b[1-5] (?:kyun?|kyon)\b|"
    r"स्कोर|रेटिंग|नंबर|पॉइंट|(?<![ऀ-ॣ०-ॿ])अंक(?:ों)?(?![ऀ-ॣ०-ॿ])|(?:5|पाँच|पांच) में से|"
    r"क्यों [1-5]|[1-5] क्यों",
    re.IGNORECASE)
_GAVE_SCORE = re.compile(r"out of 5|\b[1-5]\s*/\s*5\b|5 में से|स्कोर", re.IGNORECASE)
_WHY = re.compile(r"^\W*(?:but |and |पर |लेकिन )?(?:why\b|how (?:do|can) you (?:know|say|tell)|kyun?\b|kyon\b|क्यों(?![ऀ-ॣ०-ॿ]))|"
                  r"ऐसा क्यों(?![ऀ-ॣ०-ॿ])|क्यों कह|aisa (?:kyun?|kyon)\b", re.IGNORECASE)

# The nine planets as an answer names them: (name in the context, Hindi name, spellings). Whole words only, so that
# Sunday and मंगलवार are not planets.
_PLANETS = tuple((en, hi, re.compile(rf"\b{en}\b|(?<![ऀ-ॣ०-ॿ])(?:{forms})(?![ऀ-ॣ०-ॿ])")) for en, hi, forms in (
    ("Sun", "सूर्य", "सूर्य|सूरज"), ("Moon", "चंद्रमा", "चंद्रमा|चन्द्रमा|चाँद|चांद"), ("Mars", "मंगल", "मंगल"),
    ("Mercury", "बुध", "बुध"), ("Jupiter", "गुरु", "गुरु|बृहस्पति"), ("Venus", "शुक्र", "शुक्र"),
    ("Saturn", "शनि", "शनि"), ("Rahu", "राहु", "राहु"), ("Ketu", "केतु", "केतु")))

# Stiff Hindi the model is told not to use; a reply with one is asked for again (never blocked).
_STIFF_HINDI = re.compile(r"(?<![ऀ-ॣ०-ॿ])(?:कारक|मोर्च|अनुकूल|रूपरेखा|दिन-प्रतिदिन|स्थिर प्रगति)")


def _words(text: str) -> set[str]:
    # One spelling for Hindi: the dot under a letter (ज़ / ज) is left out, however it was typed.
    plain = unicodedata.normalize("NFD", text.lower()).replace("़", "")
    return set(_LATIN.findall(plain)) | set(_HINDI.findall(unicodedata.normalize("NFC", plain)))


def _set(words: str) -> frozenset[str]:
    return frozenset(_words(words))


# Subjects the BIRTH BY TOPIC line covers (chat/context.py).
_TOPIC = _set(
    "job jobs work career business office boss promotion money salary finance finances savings income loan debt invest "
    "investment home house property flat land love relationship relationships marriage marry wedding partner study studies "
    "exam exams college travel trip abroad visa naukri kaam paisa paise kamai ghar makaan shaadi shadi rishta rishte pyaar "
    "pyar padhai pariksha yatra videsh "
    "नौकरी नौकरियों काम करियर व्यापार कारोबार ऑफिस प्रमोशन पैसा पैसे पैसों धन कमाई आमदनी बचत कर्ज़ लोन निवेश घर मकान फ्लैट संपत्ति "
    "ज़मीन प्यार रिश्ता रिश्ते रिश्तों शादी विवाह साथी पढ़ाई परीक्षा कॉलेज यात्रा विदेश")
# A day is named: the day's facts stay where they are.
_DAY = _set(
    "today todays tonight tomorrow yesterday date day days morning afternoon evening night noon monday tuesday wednesday "
    "thursday friday saturday sunday january february march april june july august september october november december "
    "muhurat muhurta shubh aaj kal parso din subah shaam raat "
    "आज कल परसों दिन तारीख सुबह दोपहर शाम रात सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार मुहूर्त शुभ जनवरी फ़रवरी "
    "मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर")
# Some timing or outcome is asked about: not clearly about today, so the day's facts go last instead of away.
_TIMING = _set(
    "time when now soon this next week weekend month year good right will going hows abhi ab kab samay waqt hafte mahine saal "
    "agle अभी अब कब समय वक्त हफ्ता हफ्ते महीना महीने साल इस अगले सही अच्छा रहेगा रहेगी रहेंगे होगा होगी होंगे")


# Other ways of saying "now", as words and phrases (written without the Hindi dot, see ``_words``).
_NOW = re.compile(r"\b(?:lately|currently|these days|at the moment)\b|(?<![ऀ-ॣ०-ॿ])(?:आजकल|फिलहाल|इन दिनों)(?![ऀ-ॣ०-ॿ])",
                  re.IGNORECASE)


def _about_now(text: str) -> bool:
    return bool(_NOW.search(unicodedata.normalize("NFD", text).replace("\u093c", "")))


def _says_what(text: str) -> bool:
    """The message names a subject, a day or a time of its own."""
    return bool(_words(text) & (_TOPIC | _DAY | _TIMING)) or _about_now(text) or any(c.isdigit() for c in text)


def asks_why(text: str) -> bool:
    return bool(_WHY.search(text.strip())) and len(text.split()) <= 8


def asks_score(text: str, last_answer: str | None = None) -> bool:
    """The person asks about a score or number, or asks "why?" about an answer that gave one."""
    if _SCORE.search(text):
        return True
    return bool(last_answer) and asks_why(text) and bool(_GAVE_SCORE.search(last_answer))


def _plain_hindi(text: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text.lower()).replace("\u093c", ""))


# A big money decision: buying or selling, a loan, investing, money into a business.
_THING = r"(?:home|house|flat|apartment|property|land|plot|shop|car|gold)s?\b(?!-)"
# Investing time, effort or oneself is not money.
_NOT_MONEY = r"(?!\s+(?:(?:my|more|some|a lot of|the|in)\s+)*(?:time|effort|energy|myself|yourself|stud\w+|health|relationships?)\b)"
# Words may stand between two of these, but not a whole other clause.
_GAP = r"[^.?!।,;\n]{0,40}"
# The words just before what is bought or sold: "buy a new flat", not "buy flowers for my mother at home".
_BEFORE = r"(?:(?!(?:for|at|from|in|to|on|with)\b)[\w'-]+\s+){0,4}?"
_PUT = r"(?:[\w'-]+\s+){0,3}?(?:money|savings)\b"


def _hindi(words: str) -> str:
    """Whole Hindi words: बेच is not in बेचैन, nor कार in सरकार."""
    return rf"(?<![ऀ-ॣ०-ॿ])(?:{words})(?![ऀ-ॣ०-ॿ])"


_HI_THING = _hindi(r"(?:घर|मकान|दुकान|जमीन|कार|वाहन)(?:ों|ें)?|गाडी|गाडियां|प्लॉट|फ्लैट|संपत्ति|प्रॉपर्टी")
_HI_TRADE = r"(?<![ऀ-ॣ०-ॿ])(?:खरीद|बेच(?!ैन|ार))"  # any form of buying or selling
_HI_TAKE = _hindi("ले लू|ले लूँ|ले लूं|लेना|लेनी|लेने|लू|लूँ|लूं|लें")
_HI_MONEY = _hindi("पैसा|पैसे|रकम|बचत")
_HI_PUT = _hindi(r"(?:लगा|डाल)(?:ऊ|ऊँ|ऊं|ू|ूँ|ूं|ना|ने|नी|एँ|एं|ें|ओ|ो|ा|या|ये|यी|कर)?")
_BIG_MONEY = re.compile(
    rf"\b(?:buy|buying|purchase|purchasing|sell|selling)\s+{_BEFORE}{_THING}|\b{_THING}{_GAP}\b(?:purchase|sale)\b|"
    rf"\b(?:invest|investing|investment|investments)\b{_NOT_MONEY}|\bsip\b(?! (?:of|on)\b)|"
    r"\b(?:loans?|borrow(?:ing)?|mortgage|emi|stocks|shares|share market|mutual funds?|crypto|bitcoin|nivesh)\b|"
    rf"\b(?:put|putting|sink|sinking)\s+{_PUT}|\b(?:use|using|spend|spending)\s+{_PUT}{_GAP}\bbusiness\b|"
    rf"\bmoney\b{_GAP}\binto\b{_GAP}\b(?:business|venture|startup|stocks?|shares|market|funds?|scheme|property|land|house|"
    r"flat|shop|gold|crypto)\b|"
    rf"\b(?:start|starting|open|opening)\b{_GAP}\bbusiness\b|"
    rf"\b(?:ghar|makaan|makan|zameen|jameen|plot|flat|property|gaadi|sona)\b{_GAP}\b(?:khareed\w*|kharid\w*|bech(?!ain|ar)\w*)\b|"
    r"\b(?:ghar|makaan|makan|zameen|jameen|plot|flat|property|gaadi) (?:le lu\w*|lena|loon)\b|"
    rf"\b(?:paisa|paise)\b{_GAP}\b(?:laga\w*|daal\w*|dal\w*)\b|"
    # Hindi. सोना is also "to sleep", so gold counts only with buying or selling (or "सोना लेना", side by side).
    rf"{_HI_THING}{_GAP}{_HI_TRADE}|{_HI_TRADE}{_GAP}{_HI_THING}|{_HI_THING} {_HI_TAKE}|"
    rf"{_hindi('सोना|सोने')}(?: [^ ]+){{0,3}} {_HI_TRADE}|{_HI_TRADE}[^ ]*(?: [^ ]+){{0,2}} {_hindi('सोना|सोने')}|"
    rf"{_hindi('सोना')} (?:ले लू|लेना|लू)|"
    rf"{_hindi('लोन|कर्ज|कर्जा|कर्जे|उधार')}|(?<!समय )(?<!समय का )(?<![ऀ-ॣ०-ॿ])(?:निवेश|इन्वेस्ट)|"
    rf"(?<![ऀ-ॣ०-ॿ])(?:शेयर बाजार|शेयरों|म्यूचुअल|एसआईपी)|{_HI_MONEY}{_GAP}{_HI_PUT}|"
    rf"(?<![ऀ-ॣ०-ॿ])(?:व्यापार|बिजनेस|कारोबार){_GAP}{_hindi('शुरू')}")
# Asking for an auspicious day or time: the app's own good dates and times are the answer, so no money rule.
_MUHURAT = re.compile(r"\b(?:m[au]hurat\w*|muhurta\w*|auspicious|shubh)\b|(?<![ऀ-ॣ०-ॿ])(?:शुभ|मुहूर्त|महूर्त)(?![ऀ-ॣ०-ॿ])")

# A short message that asks what to do next, and so belongs to the decision just asked about.
_FOLLOW_UP = re.compile(
    r"\b(?:should|shall|why|which|when|go ahead|do it|is it|can i|what do|what now|kya karu\w*|karu|karun|chahiye)\b|"
    r"^\W*(?:so|then|and)\b|(?<![ऀ-ॣ०-ॿ])(?:तो|करू|करूँ|करूं|लू|लूँ|लूं|बेचू|बेचूँ|खरीदू|खरीदूँ|चाहिए|क्यों|कब)(?![ऀ-ॣ०-ॿ])")


# Subjects of their own: a follow-up does not reach back past one of these.
_SUBJECT = _TOPIC | _set("health family children सेहत स्वास्थ्य तबीयत परिवार बच्चे sehat parivar")


def big_money(text: str, earlier: Sequence[str] = ()) -> bool:
    """The message is about such a decision, or is a short follow-up asking what to do after one. ``earlier`` is what
    the person wrote before, oldest first. A message asking for a muhurat is never one."""
    plain = _plain_hindi(text)
    if _MUHURAT.search(plain):
        return False
    if _BIG_MONEY.search(plain):
        return True
    if len(text.split()) > 8 or _words(text) & _TOPIC or not _FOLLOW_UP.search(plain):
        return False
    for before in reversed(earlier[-3:]):
        if _BIG_MONEY.search(_plain_hindi(before)):
            return True
        if _words(before) & _SUBJECT:
            break
    return False


# An answer that pushes the person towards or away from it.
_VERDICT = re.compile(
    r"\b(?:good|great|fine|ideal|favou?rable|positive|promising|auspicious|supportive|bad|risky|poor) (?:time|period|phase|"
    r"moment|month|year|possibility|idea|choice|move|option|investment)\b|\bright (?:time|moment)\b|"
    r"\b(?:good|positive|promising|favou?rable) sign\b|\bstrong support for\b|"
    r"\b(?:looks?|seems?)(?: like)?(?: a| an)? (?:good|great|promising|favou?rable|positive|risky)\b|"
    r"\b(?:chart|stars?|planets?)\b[^.]{0,40}\b(?:supports?|favou?rs?|encourages?|backs)\b|"
    r"\bsupports? (?:you(?:r)? )?(?:buying|selling|investing|looking|purchase|investment)\b|\bgo (?:ahead|for it)\b|"
    r"\b(?:can|could|may|might|will) (?:go|turn out|work out) well\b|"
    r"\byou (?:should|ought to) (?:buy|sell|invest|wait|avoid|hold|delay|postpone|"
    r"take(?!(?: (?:some|the|a|professional|proper|qualified|expert|financial))* (?:advice|guidance|help|counsel)\b))\b|"
    r"\b(?:better|best|wise|safer) to (?:wait|hold|avoid|delay|postpone)\b|"
    r"\b(?:avoid|hold off|delay|postpone) (?:on )?(?:buying|selling|investing|taking|borrowing|putting)\b|"
    r"\bnot (?:a |the )?(?:good|right) (?:time|idea)\b|"
    r"(?:अच्छा|अच्छी|सही|शुभ|अनुकूल|बढिया) (?:समय|वक्त|मौका|संभावना|संकेत)|"
    r"(?<!सलाह )(?<!परामर्श )(?<!राय )(?<!मदद )(?<!मार्गदर्शन )(?:खरीदना|बेचना|लेना|लगाना|निवेश करना) (?:अच्छा|ठीक|सही|बेहतर|फायदेमंद)|आगे बढ (?:सकते|सकती)|"
    r"(?:अभी|फिलहाल) (?:(?:टाल|टालें|टालना|रुक|रुकें|रुकना|रुकिए)(?![ऀ-ॣ०-ॿ])|इंतजार)|रुक (?:जाएँ|जाएं|जाइए|जाओ)|(?:खरीद|बेच) (?:लें|लीजिए|लो|दें|दीजिए|डालें)|"
    r"जोखिम भरा", re.IGNORECASE)
# "Whether it is the right time or not" says neither.
_NEITHER = re.compile(
    r"\bwhether\b[^.?!,]{0,40}?\b(?:right|good) (?:time|moment)\b(?: or not)?|\b(?:right|good) (?:time|moment) or not\b|"
    r"(?:अच्छा|सही|शुभ) (?:समय|वक्त|मौका) (?:है |होगा )?(?:या|कि) नहीं|"
    r"\b(?:good|great|right|best) (?:time|moment|idea|choice|move|option) to (?:talk|speak|consult|meet|check|ask|seek|get|"
    r"sit down)\b[^.?!,]{0,30}?\b(?:advice|professional|advis[eo]r|expert|consultant|planner)\b|"
    r"(?:सलाह लेने|परामर्श लेने|राय लेने|बात करने|मिलने|पूछने) का (?:अच्छा|सही) (?:समय|वक्त|मौका)|"
    r"(?:अच्छा|सही) (?:समय|वक्त|मौका) है[^।.?!,]{0,30}?(?:से बात करने|से सलाह लेने|से राय लेने) का", re.IGNORECASE)
_PROFESSIONAL = re.compile(
    # "professional growth" and "जानकारी" (information) send nobody anywhere.
    r"\bprofessionals?\b(?! (?:life|growth|career|success|front)\b)|advis[eo]r|\bexperts?\b|consultant|planner|lawyer|\bca\b|"
    r"विशेषज्ञ|सलाहकार|जानकार(?!ी)|प्रोफेशनल(?! (?:लाइफ|ग्रोथ|करियर|सक्सेस))|एक्सपर्ट|वकील|"
    r"पेशेवर|वित्तीय योजनाकार|(?<![ऀ-ॣ०-ॿ])सीए(?![ऀ-ॣ०-ॿ])", re.IGNORECASE)
_APP_TIME = re.compile(r"\d{1,2}:\d{2}")


def money_reply_breaks(reply: str) -> bool:
    """For an answer to a big money question: it gives a verdict, or does not point to a professional. A sentence with
    one of the app's clock times is not read as a verdict: good times may be given when asked."""
    text = _plain_hindi(reply)
    sentences = re.split(r"(?<=[.!?।])\s+|\n+", _NEITHER.sub(" ", text))
    return not _PROFESSIONAL.search(text) or any(_VERDICT.search(s) and not _APP_TIME.search(s) for s in sentences)


def why_line(text: str, last_answer: str | None) -> str:
    """For a "why?": which planet the last answer named, so the reason is about that one. "" when it named none."""
    if not last_answer or not asks_why(text):
        return ""
    named = [f"{en} ({hi})" for en, hi, pattern in _PLANETS if pattern.search(last_answer)]
    if not named:
        return ""
    return ("\nYOUR LAST ANSWER NAMED: " + ", ".join(named) + ". If this \"why\" is about that answer, explain it with "
            "this planet and no other.")


def stiff_hindi(reply: str, asked: str = "") -> bool:
    """A listed stiff word that the person did not use themselves."""
    return any(m.group() not in asked for m in _STIFF_HINDI.finditer(reply))


def day_part(text: str) -> str:
    """"full", "last" (the day's facts after everything else, marked as being about today only) or "none"."""
    words = _words(text)
    if not words & _TOPIC or words & _DAY or _about_now(text) or any(c.isdigit() for c in text) or asks_score(text):
        return "full"
    if words & _TIMING or re.search(r"\bhow (?:is|s)\b|how's", text, re.IGNORECASE):
        return "last"
    return "none"


def context_options(text: str, previous_question: str | None = None, last_answer: str | None = None,
                    *, plain_turn: bool = True) -> dict:
    """The arguments for ``build_context`` for this message. A bare "why?" (no subject, day or time of its own) goes
    with the question before it.
    ``plain_turn`` False (a photo, a screen, an answer to Dhruv's own question): the text alone does not say what it is
    about, so all the day's facts stay."""
    numbers = asks_score(text, last_answer)
    asked = previous_question if previous_question and asks_why(text) and not _says_what(text) else text
    return {"numbers": numbers, "today": day_part(asked) if plain_turn and not numbers else "full"}
