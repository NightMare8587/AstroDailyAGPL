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

# The Moon's day, by kind.
TITHI_KIND = {
    "Nanda": "a joyful Moon day",
    "Bhadra": "a healthy Moon day",
    "Jaya": "a winning Moon day",
    "Purna": "a full Moon day",
    "Rikta": "an empty Moon day",
}


def hint(planet: str) -> str:
    """"energy and courage" for Mars ("" if unknown)."""
    return PLANET_HINT.get(planet, ("", ""))[0]


def planet_with_hint(planet: str) -> str:
    """"Mars (energy and courage)"."""
    h = hint(planet)
    return f"{planet} ({h})" if h else planet


def area(house: int | None) -> str:
    """"rest, spending and letting go" for house 12 ("" for an unknown house)."""
    return HOUSE_AREA[house][0] if house in HOUSE_AREA else ""


def in_area(house: int | None) -> str:
    """"the part of your life about rest, spending and letting go"."""
    a = area(house)
    return f"the part of your life about {a}" if a else "your chart"


# A few activity tags read oddly once the underscore is a space.
_SUIT_WORDS = {"auspicious_acts": "good deeds", "victory": "winning", "completion": "finishing things",
               "joyful_beginnings": "happy beginnings", "long_term_commitments": "long-term commitments",
               "fresh_starts": "fresh starts", "gentle_work": "gentle work"}


def suits_text(suits) -> str:
    """"trade, learning and fresh starts" from the activity tags."""
    items = [_SUIT_WORDS.get(s, s.replace("_", " ")) for s in suits]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
