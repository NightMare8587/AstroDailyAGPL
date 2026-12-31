"""The words and dates for the choices added after the first three: love without another person's details, family,
studies, and the topics a person's own question is sorted into ("Something else"). Fixed sentences, like ``decision``.

A *theme* is what the answer is about: the choice itself, or the topic when the choice is "other".
The wording is a draft: a reviewer and a native Hindi reader should check it."""
from typing import Literal

Pair = tuple[str, str]  # (English, Hindi)

Topic = Literal["job", "money", "love", "family", "studies", "travel", "home", "general"]

HOUSE: dict[str, int] = {"single": 7, "trouble": 7, "love": 7, "family": 4, "studies": 5, "travel": 9, "home": 4,
                         "general": 1}
# What the dates are for once unlocked. No rule is about meeting or mending, so love shows days for happy occasions.
DATE_TASKS: dict[str, tuple[str, ...]] = {
    "single": ("celebration",), "trouble": ("celebration",), "love": ("celebration",),
    "family": ("housewarming", "celebration"), "studies": ("study",), "travel": ("travel",),
    "home": ("property", "housewarming"), "general": ("travel", "celebration")}

QUESTION: dict[str, Pair] = {
    "single": ("Will I meet the right person?", "क्या मुझे सही साथी मिलेगा?"),
    "trouble": ("How do we get through this?", "हम इस मुश्किल से कैसे निकलें?"),
    "love": ("What about love for me?", "प्यार के मामले में मेरे लिए क्या है?"),
    "family": ("How can things go well at home?", "घर-परिवार में सब अच्छा कैसे रहे?"),
    "studies": ("How will my studies go?", "मेरी पढ़ाई कैसी रहेगी?"),
    "travel": ("Will a journey or a move go well for me?", "क्या यात्रा या बदलाव मेरे लिए अच्छा रहेगा?"),
    "home": ("What about a home of my own?", "मेरे अपने घर का क्या होगा?"),
    "general": ("What does my chart say right now?", "मेरी कुंडली अभी क्या कहती है?"),
}
WHEN: dict[str, Pair] = {
    "single": ("Good days to get out and meet people", "बाहर निकलने और लोगों से मिलने के अच्छे दिन"),
    "trouble": ("Good days to spend happy time together", "साथ में अच्छा समय बिताने के दिन"),
    "love": ("Good days for a happy plan", "कोई खुशी की योजना बनाने के अच्छे दिन"),
    "family": ("Your dates for a family function or a new home", "पारिवारिक समारोह या नए घर की आपकी तारीखें"),
    "studies": ("Your dates to begin a course or your studies", "कोर्स या पढ़ाई शुरू करने की आपकी तारीखें"),
    "travel": ("Your dates for a journey", "यात्रा के लिए आपकी तारीखें"),
    "home": ("Your dates to buy or move into a home", "घर खरीदने या गृह प्रवेश की आपकी तारीखें"),
    "general": ("Your good days for new plans", "नई योजनाओं के लिए आपके अच्छे दिन"),
}
HOUSE_PLANET: dict[str, Pair] = {
    "single": ("Your partnership planet", "आपके साथी का ग्रह"),
    "trouble": ("Your partnership planet", "आपके साथी का ग्रह"),
    "love": ("Your partnership planet", "आपके साथी का ग्रह"),
    "family": ("Your family planet", "आपके परिवार का ग्रह"),
    "studies": ("Your studies planet", "आपकी पढ़ाई का ग्रह"),
    "travel": ("Your journey planet", "आपकी यात्रा का ग्रह"),
    "home": ("Your home planet", "आपके घर का ग्रह"),
    "general": ("Your chart’s main planet", "आपकी कुंडली का मुख्य ग्रह"),
}
# Fits "... also rules your {topic}" and "आपके {topic} का स्वामी" (so the Hindi words are masculine).
TOPIC_WORD: dict[str, Pair] = {
    "single": ("partnerships", "रिश्ते"), "trouble": ("partnerships", "रिश्ते"), "love": ("partnerships", "रिश्ते"),
    "family": ("home life", "घर-परिवार"), "studies": ("studies", "अध्ययन"), "travel": ("journeys", "सफ़र"),
    "home": ("home", "घर"), "general": ("sense of self", "स्वभाव")}
# One thing to do, so the answer is about what was asked even without a birth time.
TIP: dict[str, Pair] = {
    "single": ("Say yes to simple meetings and introductions, and let people get to know you.",
               "छोटी मुलाक़ातों और जान-पहचान के लिए हाँ कहें, और लोगों को आपको जानने दें।"),
    "trouble": ("Pick a calm moment to talk, and hear them out before you answer.",
                "शांत समय में बात करें, और जवाब देने से पहले उनकी पूरी बात सुनें।"),
    "love": ("Say what you feel in simple words, and listen as much as you speak.",
             "मन की बात सीधे शब्दों में कहें, और जितना बोलें उतना सुनें भी।"),
    "family": ("Start with one unhurried talk at home, and let everyone have a say.",
               "घर पर एक बार आराम से बात करें, और सबको अपनी बात कहने दें।"),
    "studies": ("Short study hours at the same time each day will serve you well.",
                "रोज़ एक तय समय पर थोड़ी देर पढ़ना आपके काम आएगा।"),
    "travel": ("Get your papers and money ready early, so you can move when the chance comes.",
               "कागज़ात और पैसे पहले से तैयार रखें, ताकि मौका आते ही निकल सकें।"),
    "home": ("Set your budget first and see more than one place before you choose.",
             "पहले बजट तय करें और चुनने से पहले एक से ज़्यादा घर देखें।"),
    "general": ("Choose one thing that matters most to you now, and give it steady time.",
                "अभी जो सबसे ज़रूरी लगे, उसे चुनें और उसे नियमित समय दें।"),
}
