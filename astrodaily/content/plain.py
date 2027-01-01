"""Plain-language words for the lines people read (see ``docs/plain-wording-glossary.md``).

The rule: say what it means for the person; keep astrology terms out of the main sentence, or explain them in
the same line. Every phrase here is English first; the Hindi is a draft that a native reader must approve."""

# What each planet is about, in a few everyday words ("Mars (energy and courage)").
PLANET_HINT: dict[str, tuple[str, str]] = {
    "Sun": ("confidence and purpose", "आत्मविश्वास और उद्देश्य"),
    "Moon": ("mood and feelings", "मन और भावनाएँ"),
    "Mars": ("energy and courage", "ऊर्जा और साहस"),
    "Mercury": ("thinking and talking", "सोच और बातचीत"),
    "Jupiter": ("growth and good advice", "तरक्की और सही सलाह"),
    "Venus": ("love and comfort", "प्यार और सुख"),
    "Saturn": ("patience and hard work", "धैर्य और मेहनत"),
    "Rahu": ("ambition and new things", "बड़ी चाह और नई चीज़ें"),
    "Ketu": ("letting go and looking within", "छोड़ना और भीतर देखना"),
}

# The area of life each house covers, as a phrase that fits "the part of your life about ...".
HOUSE_AREA: dict[int, tuple[str, str]] = {
    1: ("you and your first impression", "आप और आपका पहला प्रभाव"),
    2: ("money, family and speech", "पैसा, परिवार और बोलचाल"),
    3: ("effort, courage and talking to others", "मेहनत, हिम्मत और लोगों से बात"),
    4: ("home, family and peace of mind", "घर, परिवार और मन की शांति"),
    5: ("creativity, romance and children", "रचनात्मकता, प्यार और बच्चे"),
    6: ("daily work, health habits and obstacles", "रोज़ का काम, सेहत की आदतें और रुकावटें"),
    7: ("partnerships and marriage", "साझेदारी और शादी"),
    8: ("sudden change and the hidden side of things", "अचानक बदलाव और छिपी बातें"),
    9: ("luck, teachers and long journeys", "किस्मत, गुरु और लंबी यात्राएँ"),
    10: ("career and your name in the world", "करियर और समाज में आपका नाम"),
    11: ("gains, friends and wishes coming true", "लाभ, दोस्त और इच्छाएँ पूरी होना"),
    12: ("rest, spending and letting go", "आराम, खर्च और छोड़ना"),
}

# The Moon's star today, by kind (the Sanskrit kind stays out of the sentence).
NAKSHATRA_KIND = {
    "Dhruva": "a steady star",
    "Chara": "a moving star",
    "Kshipra": "a quick star",
    "Mridu": "a gentle star",
    "Ugra": "a strong star",
    "Tikshna": "a sharp star",
    "Mishra": "a mixed star",
}
NAKSHATRA_KIND_HI = {
    "Dhruva": "एक स्थिर नक्षत्र",
    "Chara": "एक चलता नक्षत्र",
    "Kshipra": "एक तेज़ नक्षत्र",
    "Mridu": "एक कोमल नक्षत्र",
    "Ugra": "एक प्रबल नक्षत्र",
    "Tikshna": "एक तीखा नक्षत्र",
    "Mishra": "एक मिश्रित नक्षत्र",
}

# The Moon's day, by kind.
TITHI_KIND = {
    "Nanda": "a joyful Moon day",
    "Bhadra": "a healthy Moon day",
    "Jaya": "a winning Moon day",
    "Purna": "a day of completion",
    "Rikta": "an empty Moon day",
}
TITHI_KIND_HI = {
    "Nanda": "एक आनंददायक चंद्र दिन",
    "Bhadra": "एक सेहतमंद चंद्र दिन",
    "Jaya": "एक विजयी चंद्र दिन",
    "Purna": "पूर्णता का दिन",
    "Rikta": "एक खाली चंद्र दिन",
}


# The day's score in words, for the model: given a number, it repeats the number the screen already shows.
SCORE_WORDS = {1: "a day to go easy", 2: "a slower day", 3: "an ordinary, even day", 4: "a good day",
               5: "a very good day"}


def hint(planet: str, lang: str = "en") -> str:
    """"energy and courage" for Mars ("" if unknown)."""
    return PLANET_HINT.get(planet, ("", ""))[1 if lang == "hi" else 0]


def planet_with_hint(planet: str, lang: str = "en") -> str:
    """"Mars (energy and courage)"."""
    h = hint(planet, lang)
    if not h:
        return planet
    name = planet
    if lang == "hi":
        from ..calc import zodiac
        name = zodiac.PLANET_NAMES.get(planet, (planet, planet))[1]
    return f"{name} ({h})"


def area(house: int | None, lang: str = "en") -> str:
    """"rest, spending and letting go" for house 12 ("" for an unknown house)."""
    return HOUSE_AREA[house][1 if lang == "hi" else 0] if house in HOUSE_AREA else ""


def in_area(house: int | None, lang: str = "en") -> str:
    """"the part of your life about rest, spending and letting go"."""
    a = area(house, lang)
    if lang == "hi":
        return f"आपके जीवन का वह हिस्सा जो {a} से जुड़ा है" if a else "आपकी कुंडली"
    return f"the part of your life about {a}" if a else "your chart"


# A few activity tags read oddly once the underscore is a space.
_SUIT_WORDS = {"auspicious_acts": "good deeds", "victory": "winning", "completion": "finishing things",
               "joyful_beginnings": "happy beginnings", "long_term_commitments": "long-term commitments",
               "fresh_starts": "fresh starts", "gentle_work": "gentle work"}
_SUIT_WORDS_HI = {
    "auspicious_acts": "शुभ काम", "victory": "जीत", "completion": "काम पूरा करना",
    "joyful_beginnings": "खुशनुमा शुरुआत", "long_term_commitments": "लंबे समय के वादे",
    "fresh_starts": "नई शुरुआत", "gentle_work": "हल्का-फुल्का काम", "celebrations": "उत्सव",
    "health": "सेहत", "competition": "मुकाबला", "completing_pending_work": "अधूरा काम पूरा करना",
    "avoid_launches": "नई शुरुआत से बचना", "journeys": "यात्राएँ",
    "foundations": "नींव रखना", "planting": "पौधे लगाना", "travel": "यात्रा", "vehicles": "वाहन",
    "movement": "आवागमन", "trade": "व्यापार", "learning": "पढ़ाई", "arts": "कला", "friendships": "दोस्ती",
    "decisive_tasks": "निर्णायक काम", "avoid_auspicious_starts": "शुभ शुरुआत से बचना",
    "investigation": "जाँच", "repair": "मरम्मत", "avoid_new_ventures": "नए काम शुरू करने से बचना",
    "mixed_routine": "मिला-जुला रोज़ का काम", "discipline": "अनुशासन", "authority": "अधिकार वाले काम",
    "government_matters": "सरकारी काम", "creativity": "रचनात्मकता", "caring_for_others": "दूसरों की देखभाल",
    "courage": "हिम्मत", "property": "संपत्ति", "avoid_conflict": "टकराव से बचना",
    "communication": "बातचीत", "teaching": "पढ़ाना", "finance": "पैसा", "auspicious_starts": "शुभ शुरुआत",
    "relationships": "रिश्ते", "comfort": "सुख-सुविधा", "service": "सेवा", "long_term_work": "लंबे समय का काम",
    "quiet_review": "शांत समीक्षा", "closure": "काम समेटना",
}


def suits_text(suits, lang: str = "en") -> str:
    """"trade, learning and fresh starts" from the activity tags."""
    words = _SUIT_WORDS_HI if lang == "hi" else _SUIT_WORDS
    items = [words.get(s, s.replace("_", " ")) for s in suits]
    if len(items) <= 1:
        return "".join(items)
    if lang == "hi":
        return ", ".join(items[:-1]) + " और " + items[-1]
    return ", ".join(items[:-1]) + " and " + items[-1]
