"""What a chat message asks for, worked out in code: whether the model may see score numbers, and how much of the day's
facts it gets. The model repeats what it is given, so it is given less. English, Hindi and Hindi in Latin letters.
When unsure, keep the facts."""
import re
import unicodedata

_LATIN = re.compile(r"[a-z]+")
_HINDI = re.compile(r"[ऀ-ॿ]+")

_SCORE = re.compile(
    r"\b(?:scor(?:e|es|ed|ing)|rat(?:e|es|ed|ing)|marks?|percent(?:age)?|numbers?|points?|ank)\b|\d\s*%|"
    r"\bout of (?:5|five|10|ten)\b|\b[1-5]\s*/\s*5\b|"
    r"\b[1-5] (?:me|mein) se\b|\b(?:5|paa?nch) (?:me|mein) se\b|"
    r"\b(?:why|kyun?|kyon) (?:is it |only |a )?[1-5]\b|\b[1-5] (?:kyun?|kyon)\b|"
    r"स्कोर|रेटिंग|नंबर|पॉइंट|(?<![ऀ-ॿ])अंक(?:ों)?(?![ऀ-ॿ])|(?:5|पाँच|पांच) में से|"
    r"क्यों [1-5]|[1-5] क्यों",
    re.IGNORECASE)
_GAVE_SCORE = re.compile(r"out of 5|\b[1-5]\s*/\s*5\b|5 में से|स्कोर", re.IGNORECASE)
_WHY = re.compile(r"^\W*(?:but |and |पर |लेकिन )?(?:why\b|how (?:do|can) you (?:know|say|tell)|kyun?\b|kyon\b|क्यों(?![ऀ-ॿ]))|"
                  r"ऐसा क्यों(?![ऀ-ॿ])|क्यों कह|aisa (?:kyun?|kyon)\b", re.IGNORECASE)

# The nine planets as an answer names them: (name in the context, Hindi name, spellings). Whole words only, so that
# Sunday and मंगलवार are not planets.
_PLANETS = tuple((en, hi, re.compile(rf"\b{en}\b|(?<![ऀ-ॿ])(?:{forms})(?![ऀ-ॿ])")) for en, hi, forms in (
    ("Sun", "सूर्य", "सूर्य|सूरज"), ("Moon", "चंद्रमा", "चंद्रमा|चन्द्रमा|चाँद|चांद"), ("Mars", "मंगल", "मंगल"),
    ("Mercury", "बुध", "बुध"), ("Jupiter", "गुरु", "गुरु|बृहस्पति"), ("Venus", "शुक्र", "शुक्र"),
    ("Saturn", "शनि", "शनि"), ("Rahu", "राहु", "राहु"), ("Ketu", "केतु", "केतु")))

# Stiff Hindi the model is told not to use; a reply with one is asked for again (never blocked).
_STIFF_HINDI = re.compile(r"(?<![ऀ-ॿ])(?:कारक|मोर्च|अनुकूल|रूपरेखा|दिन-प्रतिदिन|स्थिर प्रगति)")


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
_NOW = re.compile(r"\b(?:lately|currently|these days|at the moment)\b|(?<![ऀ-ॿ])(?:आजकल|फिलहाल|इन दिनों)(?![ऀ-ॿ])",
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
