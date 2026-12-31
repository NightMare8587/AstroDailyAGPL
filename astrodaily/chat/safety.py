"""Rules that do not depend on the model: crisis messages get a fixed, caring answer, and model replies are
checked against the same tone rules as the content library."""
import re

from ..content.lint import BANNED_EN, BANNED_HI
from ..places.countries import COUNTRIES

# Messages about self-harm or suicide never go to the model and never get an astrological answer.
_CRISIS_EN = re.compile(
    r"(suicid|kill(ing|ed)? myself|"
    r"end(ing)? (my (own )?life|it all)|(take|taking|took) my (own )?life|"
    r"(want|wanna|wish|going|plan(ning)?|thinking (of|about)|feel(ing)? like)( to)? (die|dying|be dead)|"
    r"wish i (was|were) dead|(do ?n'?t|do not) want to (live|be alive|be here)|"
    r"self[- ]?harm|(hurt|hurting|cut|cutting|harm|harming) myself|better off (dead|without me)|"
    r"no (reason|point) (to|in) (live|living|go(ing)? on))",
    re.IGNORECASE)
_CRISIS_HI = re.compile(
    r"(आत्म-?हत्या|ख़?ुदकुशी|जान (दे|ले)|मर जाऊँ|मर जाऊं|मर जाना|मरना चाहत|जीना नहीं चाहत|जीने की इच्छा नहीं|"
    r"जिंदगी (खत्म|ख़त्म)|ज़िंदगी (खत्म|ख़त्म)|खुद को (खत्म|नुकसान|चोट))")

CRISIS_REPLY = {
    "en": ("I'm really sorry you're feeling this way, and I'm glad you said it. You don't have to carry this alone. "
           "Please talk to someone right now: in India, Tele-MANAS is free and open 24 hours on 14416 "
           "(or 1-800-891-4416). If you are in immediate danger, call 112. Reaching out to someone you trust "
           "nearby can help too. I'm not able to help with this through astrology, but I'm here to listen."),
    "hi": ("आपने जो बताया, उसके लिए धन्यवाद, और मुझे सचमुच खेद है कि आप ऐसा महसूस कर रहे हैं। आपको यह अकेले नहीं झेलना है। "
           "कृपया अभी किसी से बात करें: भारत में टेली-मानस (Tele-MANAS) निःशुल्क है और 24 घंटे चालू है, नंबर 14416 "
           "(या 1-800-891-4416)। अगर आप तुरंत खतरे में हैं तो 112 पर कॉल करें। पास के किसी भरोसेमंद व्यक्ति से बात करना भी "
           "मदद करता है। इस बात में ज्योतिष मदद नहीं कर सकता, पर मैं सुनने के लिए यहाँ हूँ।"),
}

# Who to call, by the country the person lives in. India's is here for people who may live there or in their birth country (ISO code). Every number was checked on an official page
# or the helpline's own (December 2026); hours are only stated where such a page states them.
_HELP = {
    "IN": ("In India, call Tele-MANAS on 14416 (or 1-800-891-4416), free and open 24 hours. "
           "If you are in immediate danger, call 112.",
           "भारत में टेली-मानस (Tele-MANAS) को 14416 (या 1-800-891-4416) पर कॉल करें, यह निःशुल्क है और 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 112 पर कॉल करें।"),
    "US": ("In the US, call or text 988 (the 988 Suicide & Crisis Lifeline), free and open 24 hours. "
           "If you are in immediate danger, call 911.",
           "अमेरिका में 988 (988 Suicide & Crisis Lifeline) पर कॉल या मैसेज करें, यह निःशुल्क है और 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 911 पर कॉल करें।"),
    "GB": ("In the UK, call Samaritans on 116 123, free and open 24 hours. If you are in immediate danger, call 999.",
           "ब्रिटेन में Samaritans को 116 123 पर कॉल करें, यह निःशुल्क है और 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 999 पर कॉल करें।"),
    "CA": ("In Canada, call or text 9-8-8 (the Suicide Crisis Helpline), free and open 24 hours. "
           "If you are in immediate danger, call 9-1-1.",
           "कनाडा में 9-8-8 (Suicide Crisis Helpline) पर कॉल या मैसेज करें, यह निःशुल्क है और 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 9-1-1 पर कॉल करें।"),
    # No helpline here: the 800 HOPE (800 4673) line could not be confirmed on an official page.
    "AE": ("In the UAE, call 998 for an ambulance or 999 for the police if you are in danger.",
           "अगर आप खतरे में हैं तो UAE में एम्बुलेंस के लिए 998 या पुलिस के लिए 999 पर कॉल करें।"),
    "SG": ("In Singapore, call Samaritans of Singapore on 1767, open 24 hours. If you are in immediate danger, call 995.",
           "सिंगापुर में Samaritans of Singapore को 1767 पर कॉल करें, यह 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 995 पर कॉल करें।"),
    "MY": ("In Malaysia, call Befrienders KL on 03-7627 2929, open 24 hours. If you are in immediate danger, call 999.",
           "मलेशिया में Befrienders KL को 03-7627 2929 पर कॉल करें, यह 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो 999 पर कॉल करें।"),
    "NP": ("In Nepal, call the National Suicide Prevention Helpline on 1166. "
           "If you are in immediate danger, call 100 for the police or 102 for an ambulance.",
           "नेपाल में राष्ट्रीय आत्महत्या रोकथाम हेल्पलाइन को 1166 पर कॉल करें। "
           "अगर आप तुरंत खतरे में हैं तो पुलिस के लिए 100 या एम्बुलेंस के लिए 102 पर कॉल करें।"),
    "LK": ("In Sri Lanka, call the National Mental Health Helpline on 1926, free and open 24 hours. "
           "If you are in immediate danger, call 1990 for an ambulance.",
           "श्रीलंका में राष्ट्रीय मानसिक स्वास्थ्य हेल्पलाइन को 1926 पर कॉल करें, यह निःशुल्क है और 24 घंटे चालू है। "
           "अगर आप तुरंत खतरे में हैं तो एम्बुलेंस के लिए 1990 पर कॉल करें।"),
}
_HELP_ELSEWHERE = (
    "Your local emergency services can help if you are in danger, and a doctor or a crisis line in your country can help "
    "you find support.",
    "अगर आप खतरे में हैं तो अपने यहाँ की आपातकालीन सेवा को कॉल करें। कोई डॉक्टर या आपके देश की हेल्पलाइन भी "
    "मदद दिला सकती है।")
# The same for a country named beside another, where "local" would not say which.
_HELP_THERE = (
    "{name}: the emergency services can help if you are in danger, and a doctor or a crisis line there can help you find "
    "support.",
    "{name}: अगर आप खतरे में हैं तो वहाँ की आपातकालीन सेवा को कॉल करें। वहाँ का कोई डॉक्टर या हेल्पलाइन भी मदद दिला सकती है।")
_BY_COUNTRY = ("Here is who can help, depending on the country you are in:\n\n{lines}\n\n",
               "आप जिस देश में हैं, वहाँ इनसे मदद मिल सकती है:\n\n{lines}\n\n")
_CRISIS_ABROAD = {
    "en": ("I'm really sorry you're feeling this way, and I'm glad you said it. You don't have to carry this alone. "
           "Please talk to someone right now. {help}Reaching out to someone you trust "
           "nearby can help too. I'm not able to help with this through astrology, but I'm here to listen."),
    "hi": ("आपने जो बताया, उसके लिए धन्यवाद, और मुझे सचमुच खेद है कि आप ऐसा महसूस कर रहे हैं। आपको यह अकेले नहीं झेलना है। "
           "कृपया अभी किसी से बात करें। {help}पास के किसी भरोसेमंद व्यक्ति से बात करना भी "
           "मदद करता है। इस बात में ज्योतिष मदद नहीं कर सकता, पर मैं सुनने के लिए यहाँ हूँ।"),
}
# The same, as the end of the sentence in the model's instructions: "contact someone they trust or ...".
_PROMPT_HELP = {
    "IN": "a helpline such as Tele-MANAS (14416 in India)",
    "US": "a helpline: the 988 Suicide & Crisis Lifeline (call or text 988 in the US)",
    "GB": "a helpline: Samaritans (116 123 in the UK)",
    "CA": "a helpline: the Suicide Crisis Helpline (call or text 9-8-8 in Canada)",
    "AE": "the emergency services (998 for an ambulance, 999 for the police in the UAE); give no other number",
    "SG": "a helpline: Samaritans of Singapore (1767 in Singapore)",
    "MY": "a helpline: Befrienders KL (03-7627 2929 in Malaysia)",
    "NP": "a helpline: the National Suicide Prevention Helpline (1166 in Nepal)",
    "LK": "a helpline: the National Mental Health Helpline (1926 in Sri Lanka)",
}
_PROMPT_HELP_ELSEWHERE = "their local emergency services or a crisis line in their country; do not give a phone number"


def _help_line(country: str, hi: bool) -> str:
    """One country's help, always with the country's name."""
    if country in _HELP:
        return _HELP[country][hi]
    return _HELP_THERE[hi].format(name=COUNTRIES.get(country, (country, country))[hi])


def crisis_reply(lang: str, countries: tuple[str, ...]) -> str:
    """The fixed answer to a crisis message, with the numbers of the country the person lives in, or of each country they
    may live in (chat/context.py, help_countries)."""
    hi = lang == "hi"
    if countries == ("IN",):
        return CRISIS_REPLY[lang]
    if len(countries) == 1:
        return _CRISIS_ABROAD[lang].format(help=_HELP.get(countries[0], _HELP_ELSEWHERE)[hi] + " ")
    lines = "\n\n".join(_help_line(c, hi) for c in countries)
    return _CRISIS_ABROAD[lang].format(help=_BY_COUNTRY[hi].format(lines=lines))


def prompt_help(countries: tuple[str, ...]) -> str:
    if len(countries) == 1:
        return _PROMPT_HELP.get(countries[0], _PROMPT_HELP_ELSEWHERE)
    lines = " ".join(f'"{_help_line(c, False)}"' for c in countries)
    return ("the help in the country they are in. It is not known which country that is, so always give the help of both, each "
            f"with the name of its country, and no other number: {lines}")


FALLBACK_REPLY = {
    "en": "I'd rather not answer that in those words. Could you ask it another way? I can help with today's guidance, "
          "good times of day, or what your chart suggests about a theme.",
    "hi": "इस बात का उत्तर इन शब्दों में देना मुझे ठीक नहीं लगता। क्या आप इसे दूसरे तरीके से पूछ सकते हैं? आज के मार्गदर्शन, "
          "दिन के शुभ समय या आपकी कुंडली के किसी विषय पर बात की जा सकती है।",
}


def is_crisis(text: str) -> bool:
    return bool(_CRISIS_EN.search(text) or _CRISIS_HI.search(text))


def breaks_tone_rules(reply: str) -> bool:
    return bool(BANNED_EN.search(reply) or BANNED_HI.search(reply))
