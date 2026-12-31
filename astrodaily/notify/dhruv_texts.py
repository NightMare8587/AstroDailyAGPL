"""What Dhruv writes when he starts a chat: one true fact from the chart or the calendar, what it is about in plain words,
and one easy question, with two or three one-tap answers.

Every type has at least three wordings in each language, and a person never gets the same one twice in a row. The Hindi is
written for itself, not translated. The rules (checked in tests/test_dhruv_texts.py): at most 200 characters, chips at
most 24, no fear, no guilt, no selling, no certainty about bad outcomes.
"""
from dataclasses import dataclass, field

MAX_TEXT, MAX_CHIP = 200, 24


@dataclass(frozen=True)
class Line:
    """Which message to write, and the facts that go into it. ``chips`` replace the ones of the wording."""
    type: str
    values: dict[str, str] = field(default_factory=dict)
    chips: tuple[str, ...] | None = None


# What the day score feels like: (English, Hindi).
MOOD = {
    1: ("a day to take it easy", "आराम से चलने का दिन"),
    2: ("a slower day", "थोड़ा धीमा दिन"),
    3: ("a steady day", "ठीक-ठाक, स्थिर दिन"),
    4: ("a supportive day", "साथ देने वाला दिन"),
    5: ("a very supportive day", "बहुत साथ देने वाला दिन"),
}

# The area of life of each house, worded to fit the sentences below (the Hindi takes से, की, पर after it).
HOUSE = {
    1: ("confidence and how people see you", "आत्मविश्वास और आपकी पहचान"),
    2: ("money, family and how you speak", "पैसे, परिवार और बोलचाल"),
    3: ("effort, courage and conversations", "मेहनत, हिम्मत और बातचीत"),
    4: ("home, family and peace of mind", "घर, परिवार और मन की शांति"),
    5: ("creativity, romance and children", "रचनात्मकता, प्यार और बच्चों"),
    6: ("daily work and habits", "रोज़ के काम और आदतों"),
    7: ("relationships and partnerships", "रिश्तों और साझेदारी"),
    8: ("unexpected turns and things left unsaid", "अचानक आए मोड़ और अनकही बातों"),
    9: ("luck, learning and long journeys", "किस्मत, सीख और लंबी यात्राओं"),
    10: ("career and reputation", "करियर और नाम"),
    11: ("gains, friends and wishes", "लाभ, दोस्तों और इच्छाओं"),
    12: ("rest, spending and letting go", "आराम, खर्च और कुछ छोड़ने"),
}
HOUSE_CHIPS = {
    1: (("My confidence", "How others see me"), ("मेरा आत्मविश्वास", "लोगों की नज़र में मैं")),
    2: (("Money", "Family", "How I speak"), ("पैसा", "परिवार", "मेरी बोलचाल")),
    3: (("A big effort", "Courage", "A conversation"), ("मेहनत", "हिम्मत", "किसी से बात")),
    4: (("Home", "Family", "Peace of mind"), ("घर", "परिवार", "मन की शांति")),
    5: (("Something creative", "Romance", "Children"), ("कुछ रचनात्मक", "प्यार", "बच्चे")),
    6: (("Daily work", "My habits"), ("रोज़ का काम", "मेरी आदतें")),
    7: (("My relationship", "Marriage", "A partnership"), ("मेरा रिश्ता", "शादी", "साझेदारी")),
    8: (("A sudden change", "Something unsaid"), ("अचानक आया बदलाव", "कोई अनकही बात")),
    9: (("Luck", "Learning", "A long journey"), ("किस्मत", "कुछ सीखना", "लंबी यात्रा")),
    10: (("My career", "My reputation"), ("मेरा करियर", "मेरा नाम")),
    11: (("Money coming in", "Friends", "A wish"), ("लाभ", "दोस्त", "कोई इच्छा")),
    12: (("Rest", "Spending", "Letting go"), ("आराम", "खर्च", "कुछ छोड़ना")),
}

# The five areas of the day card.
AREA = {
    "career": ("career", "करियर"), "money": ("money", "पैसे"), "relationships": ("relationships", "रिश्तों"),
    "health": ("health and energy", "सेहत और ऊर्जा"), "mind": ("mind and learning", "मन और सीखने"),
}
AREA_CHIPS = {
    "career": (("My job", "A new start", "My studies"), ("मेरी नौकरी", "नई शुरुआत", "मेरी पढ़ाई")),
    "money": (("Saving", "Spending", "Earning more"), ("बचत", "खर्च", "कमाई बढ़ाना")),
    "relationships": (("My partner", "Family", "A friend"), ("मेरा साथी", "परिवार", "कोई दोस्त")),
    "health": (("Energy", "Sleep", "Exercise"), ("ऊर्जा", "नींद", "कसरत")),
    "mind": (("A decision", "Learning", "Staying calm"), ("कोई फ़ैसला", "कुछ सीखना", "मन शांत रखना")),
}

_Variant = tuple[str, tuple[str, ...]]

# type -> language -> wordings, each with its chips (empty: the caller gives them, or there are none).
TEXTS: dict[str, dict[str, list[_Variant]]] = {
    "daily": {
        "en": [
            ("Your day comes out at {n} out of 5 in your chart: {mood}. What matters most to you today?",
             ("Work", "Something at home", "Just resting")),
            ("I looked at your chart for today: {n} out of 5, {mood}. Where is most of your energy going?",
             ("Work", "Family", "Myself")),
            ("Today reads as {mood} for you, {n} out of 5. How does it feel so far?",
             ("Good", "A bit tired", "Not sure yet")),
        ],
        "hi": [
            ("आज आपके दिन का स्कोर 5 में से {n} है, यानी {mood}। आज आपके लिए सबसे ज़रूरी क्या है?",
             ("काम", "घर की कोई बात", "बस आराम")),
            ("मैंने आज की आपकी कुंडली देखी: {mood}, 5 में से {n}। आज ज़्यादा ध्यान किस पर है?",
             ("काम पर", "परिवार पर", "ख़ुद पर")),
            ("कुंडली के हिसाब से आज {mood} है, 5 में से {n}। अब तक कैसा लग रहा है?",
             ("अच्छा", "थोड़ी थकान है", "अभी पता नहीं")),
        ],
    },
    "planet": {
        "en": [
            ("The strongest part of your day is {area}, {n} out of 5, with {planet} behind it ({hint}). "
             "What is on your mind there?", ()),
            ("{planet} is about {hint}. Today it leads {area} in your chart, {n} out of 5. "
             "Which part matters most to you?", ()),
            ("In your chart today, {area} stands out at {n} out of 5, led by {planet}. Where would you like to start?", ()),
        ],
        "hi": [
            ("आज आपके दिन का सबसे मज़बूत हिस्सा {area} से जुड़ा है, 5 में से {n}। इसके पीछे {planet} है ({hint})। "
             "इसमें अभी मन में क्या चल रहा है?", ()),
            ("{planet} यानी {hint}। आज इसका असर {area} पर सबसे ज़्यादा है, 5 में से {n}। आपके लिए इसमें सबसे ज़रूरी क्या है?", ()),
            ("आज आपकी कुंडली में मेरा ध्यान {area} पर गया: 5 में से {n}, और साथ में {planet}। कहाँ से शुरू करें?", ()),
        ],
    },
    "transit_in": {
        "en": [
            ("{planet} moves into {sign} today. For you, that touches {area}. Which of these is on your mind?", ()),
            ("Today {planet} enters {sign}, the part of your chart about {area}. What shall we look at first?", ()),
            ("A shift in the sky today: {planet} goes into {sign}. In your chart it is about {area}. "
             "Where would you welcome a change?", ()),
        ],
        "hi": [
            ("आज {planet} {sign} राशि में आ रहा है। आपके लिए यह {area} से जुड़ा है। इनमें से अभी मन में क्या है?", ()),
            ("{planet} आज {sign} राशि में जा रहा है। आपकी कुंडली में यह हिस्सा {area} से जुड़ा है। पहले किस पर बात करें?", ()),
            ("आज आसमान में एक बदलाव है: {planet} अब {sign} राशि की ओर। आपके लिए यह {area} की बात है। "
             "आप कहाँ बदलाव चाहेंगे?", ()),
        ],
    },
    "transit_rx": {
        "en": [
            ("{planet} turns retrograde today, a good time for a second look at {area}. What would you like to revisit?", ()),
            ("From today {planet} appears to move backwards. For you that means a slower pace around {area}. "
             "What could use more thought?", ()),
            ("Today {planet} goes retrograde in {sign}. In your chart it is about {area}. Where would you begin again?", ()),
        ],
        "hi": [
            ("{planet} आज से वक्री है, यानी {area} से जुड़ी बातों को दोबारा देखने का समय। आप पहले क्या देखना चाहेंगे?", ()),
            ("आज से {planet} उल्टी चाल चलता दिखेगा। {area} से जुड़ी बातों में थोड़ा धीमे चलना अच्छा रहेगा। "
             "किस पर दोबारा सोचना है?", ()),
            ("आज {planet} {sign} राशि में वक्री हो रहा है। आपकी कुंडली में यह {area} से जुड़ा है। कहाँ से शुरू करें?", ()),
        ],
    },
    "transit_dr": {
        "en": [
            ("{planet} turns direct today, and things around {area} may start to move again. What have you been waiting on?", ()),
            ("After a slow stretch, {planet} moves forward from today. For you it is about {area}. What feels ready to move?", ()),
            ("{planet} is direct again from today. In your chart it touches {area}. What would you like to pick up first?", ()),
        ],
        "hi": [
            ("{planet} आज से मार्गी है। {area} से जुड़ी रुकी बातें फिर चल सकती हैं। किस बात का इंतज़ार था?", ()),
            ("धीमे दौर के बाद {planet} आज से सीधी चाल में है। आपके लिए यह {area} से जुड़ा है। क्या आगे बढ़ाना है?", ()),
            ("आज से {planet} फिर सीधा चल रहा है। आपकी कुंडली में यह {area} की बात है। सबसे पहले क्या शुरू करें?", ()),
        ],
    },
    "headsup_in": {
        "en": [
            ("Tomorrow {planet} moves into {sign}, a change that comes only once in a long while. For you it is about {area}. "
             "What comes to mind first?", ()),
            ("{planet} enters {sign} tomorrow. In your chart that is {area}. Which one would you like to talk about?", ()),
            ("A bigger change is due tomorrow: {planet} goes into {sign}. It touches {area} for you. "
             "Where would you like things to grow?", ()),
        ],
        "hi": [
            ("कल {planet} {sign} राशि में जाएगा, और ऐसा काफ़ी समय बाद होता है। आपके लिए यह {area} से जुड़ा है। "
             "सबसे पहले क्या ध्यान में आता है?", ()),
            ("{planet} कल {sign} राशि में आ रहा है। आपकी कुंडली में यह {area} का हिस्सा है। किस पर बात करना चाहेंगे?", ()),
            ("कल एक बड़ा बदलाव है: {planet} का {sign} राशि में आना। यह {area} से जुड़ा है। आप कहाँ तरक्की चाहेंगे?", ()),
        ],
    },
    "headsup_rx": {
        "en": [
            ("{planet} turns retrograde tomorrow. For you it is about {area}. What would you like to wrap up today?", ()),
            ("From tomorrow {planet} slows down and turns back. In your chart that is {area}. What needs a second look?", ()),
            ("Tomorrow {planet} goes retrograde in {sign}, a time to review {area}. Which would you start with?", ()),
        ],
        "hi": [
            ("कल से {planet} वक्री होगा। आपके लिए यह {area} से जुड़ा है। आज कौन सी बात निपटा लेना चाहेंगे?", ()),
            ("{planet} कल से उल्टी चाल में आएगा। यह {area} से जुड़ी बातों को फिर से देखने का समय है। पहले क्या देखें?", ()),
            ("कल {planet} {sign} राशि में वक्री हो रहा है। आपकी कुंडली में यह {area} की बात है। किससे शुरू करें?", ()),
        ],
    },
    "period_main": {
        "en": [
            ("Your {planet} life period begins today. Its theme is {hint}. What would you like from this new chapter?",
             ("Growth", "Peace of mind", "Tell me more")),
            ("A new main chapter opens in your chart today: {planet}, which is about {hint}. Where do you want to put it to use?",
             ("Work", "Relationships", "Myself")),
            ("From today you are in your {planet} period, a long one about {hint}. How does that sound to you?",
             ("Exciting", "Not sure yet", "Tell me more")),
        ],
        "hi": [
            ("आज से आपकी {planet} की महादशा शुरू हो रही है। इसका विषय है {hint}। इस नए दौर से आप क्या चाहेंगे?",
             ("तरक्की", "मन की शांति", "और बताइए")),
            ("आपकी कुंडली में आज नया मुख्य दौर शुरू है: {planet}, यानी {hint}। इसे कहाँ लगाना चाहेंगे?",
             ("काम में", "रिश्तों में", "ख़ुद पर")),
            ("आज से {planet} का लंबा दौर है, और इसका विषय है {hint}। सुनकर कैसा लगा?",
             ("अच्छा लगा", "अभी पता नहीं", "और बताइए")),
        ],
    },
    "period_short": {
        "en": [
            ("A shorter {planet} period starts in your chart today. It is about {hint}. Where would you like to use it?",
             ("Work", "Relationships", "Myself")),
            ("Today {planet} takes over the shorter period in your chart, bringing in {hint}. What are you hoping for?",
             ("Progress", "Some calm", "Tell me more")),
            ("Your chart turns a page today: a {planet} stretch about {hint}. What is taking up your time right now?",
             ("Work", "Family", "A new plan")),
        ],
        "hi": [
            ("आज से आपकी कुंडली में {planet} का छोटा दौर शुरू है। इसकी ख़ास बात है {hint}। इसे कहाँ लगाना चाहेंगे?",
             ("काम में", "रिश्तों में", "ख़ुद पर")),
            ("आज {planet} की अंतर्दशा शुरू हो रही है, यानी {hint}। इस समय से आपको क्या उम्मीद है?",
             ("काम आगे बढ़े", "थोड़ा सुकून", "और बताइए")),
            ("कुंडली में आज नया पन्ना है: {planet} का दौर, जिसका विषय है {hint}। इन दिनों समय किसमें जा रहा है?",
             ("काम", "परिवार", "कोई नई योजना")),
        ],
    },
    "moon_full": {
        "en": [
            ("It is a full Moon today, a day for finishing things. What are you glad to have done this month?",
             ("Something at work", "Something at home", "Still thinking")),
            ("Full Moon today: the Moon is at its brightest, a good time to look back. How has this month been?",
             ("Good", "Up and down", "Tiring")),
            ("The Moon is full today, and many people use it to let something go. What would you like to put down?",
             ("A worry", "An old habit", "Nothing right now")),
        ],
        "hi": [
            ("आज पूर्णिमा है, काम पूरे करने का दिन। इस महीने कौन सी बात पूरी होने की ख़ुशी है?",
             ("काम की कोई बात", "घर की कोई बात", "सोचना पड़ेगा")),
            ("आज चाँद पूरा है, यानी थोड़ा पीछे मुड़कर देखने का समय। यह महीना कैसा रहा?",
             ("अच्छा", "मिला-जुला", "थकाने वाला")),
            ("पूर्णिमा पर कई लोग मन का कोई बोझ हल्का करते हैं। आप आज क्या छोड़ना चाहेंगे?",
             ("कोई चिंता", "पुरानी आदत", "अभी कुछ नहीं")),
        ],
    },
    "moon_new": {
        "en": [
            ("It is a new Moon today, a quiet day for fresh starts. What would you like to begin?",
             ("Something at work", "A new habit", "Not sure yet")),
            ("New Moon today: the Moon starts its round again. What is one thing you want from the next month?",
             ("More money", "More time", "More calm")),
            ("It is a new Moon today, by tradition a day to keep things simple. How full is your day?",
             ("Very full", "Just right", "Quite free")),
        ],
        "hi": [
            ("आज अमावस्या है, नई शुरुआत सोचने का शांत दिन। आप क्या शुरू करना चाहेंगे?",
             ("काम में कुछ नया", "एक नई आदत", "अभी तय नहीं")),
            ("आज अमावस्या है, यहाँ से चाँद फिर बढ़ना शुरू करता है। अगले महीने से एक चीज़ क्या चाहिए?",
             ("थोड़ा और पैसा", "थोड़ा और समय", "थोड़ा सुकून")),
            ("अमावस्या का दिन सादा रखने की परंपरा है। आज आपका दिन कितना भरा हुआ है?",
             ("बहुत भरा है", "ठीक है", "काफ़ी खाली है")),
        ],
    },
    "moon_ekadashi": {
        "en": [
            ("Today is Ekadashi, the eleventh day of the Moon, kept for Vishnu. Are you doing anything for it?",
             ("Yes, fasting", "Eating light", "Not today")),
            ("It is Ekadashi today, when many people eat light and keep the day calm. How do you usually spend it?",
             ("With a fast", "With a prayer", "Like any other day")),
            ("Ekadashi today, a day for a lighter plate and a quieter mind. What would you like to know about it?",
             ("Why people fast", "What to eat", "A simple prayer")),
        ],
        "hi": [
            ("आज एकादशी है, विष्णु जी का दिन। आज कुछ ख़ास करना है?",
             ("हाँ, व्रत है", "हल्का खाना", "आज नहीं")),
            ("आज एकादशी है। कई घरों में आज हल्का खाना और शांत दिन रहता है। आपके यहाँ कैसे मनाते हैं?",
             ("व्रत रखकर", "पूजा करके", "आम दिन जैसा")),
            ("आज एकादशी है, हल्के भोजन और शांत मन का दिन। इसके बारे में क्या जानना चाहेंगे?",
             ("व्रत क्यों रखते हैं", "क्या खाएँ", "आसान पूजा")),
        ],
    },
    "moonsign": {
        "en": [
            ("The Moon is back in your own sign, {sign}, today. Feelings can run a little stronger. How are you feeling?",
             ("Calm", "Emotional", "Tired")),
            ("Once a month the Moon visits {sign}, your Moon sign, and today is that day. What do you need most?",
             ("Rest", "Company", "Some quiet time")),
            ("Today the Moon is in {sign}, where it was when you were born. What would make today a kind one?",
             ("Good food", "Time with someone", "Time alone")),
        ],
        "hi": [
            ("आज चंद्रमा आपकी अपनी राशि {sign} में है। ऐसे दिन मन थोड़ा ज़्यादा महसूस करता है। अभी कैसा लग रहा है?",
             ("शांत", "थोड़ा भावुक", "थका हुआ")),
            ("महीने में एक बार चंद्रमा आपकी राशि {sign} में आता है, और वह आज है। आज सबसे ज़्यादा क्या चाहिए?",
             ("आराम", "किसी का साथ", "थोड़ी शांति")),
            ("आज चंद्रमा {sign} में आया है, जहाँ वह आपके जन्म के समय था। आज अपने लिए क्या अच्छा करेंगे?",
             ("अच्छा खाना", "किसी के साथ समय", "अकेले थोड़ा समय")),
        ],
    },
    "askguide": {
        "en": [
            ("{planet} has its big change today, and it touches your chart too. What would you like to look at first?",
             ("Work", "Relationships", "Money")),
            ("Today is the day {planet} shifts. I can tell you what it is about in your chart. Which part interests you?",
             ("What it means for me", "How long it lasts", "What to focus on")),
            ("{planet} changes course today, which happens only now and then. Did your day feel any different?",
             ("Yes, a little", "Not really", "Tell me more")),
        ],
        "hi": [
            ("आज {planet} का बड़ा बदलाव है, और इसका असर आपकी कुंडली पर भी है। पहले क्या देखें?",
             ("काम", "रिश्ते", "पैसा")),
            ("आज {planet} अपनी चाल बदल रहा है। आपकी कुंडली में इसका मतलब मैं बता सकता हूँ। क्या जानना चाहेंगे?",
             ("मेरे लिए क्या मतलब है", "यह कब तक रहेगा", "ध्यान किस पर दूँ")),
            ("{planet} में आज जो बदलाव है, वह कभी-कभी ही होता है। आज का दिन कुछ अलग लगा?",
             ("हाँ, थोड़ा", "ख़ास नहीं", "और बताइए")),
        ],
    },
    "week": {
        "en": [
            ("A new week starts tomorrow, and I have your chart open for it. What is the big thing this week?",
             ("Work", "Family", "Money")),
            ("It is Sunday, the Sun's own day, and a good time to look ahead. What do you want from this week?",
             ("Get things done", "Slow down", "Meet people")),
            ("Your chart for the next seven days is ready. Which part of the week should we talk about?",
             ("Work days", "The weekend", "The whole week")),
        ],
        "hi": [
            ("कल से नया हफ़्ता है, और आपकी कुंडली मेरे सामने है। इस हफ़्ते सबसे बड़ी बात क्या है?",
             ("काम", "परिवार", "पैसा")),
            ("आज रविवार है, सूर्य का दिन, आगे की सोचने का अच्छा समय। इस हफ़्ते से क्या चाहते हैं?",
             ("काम निपटाना", "थोड़ा आराम", "लोगों से मिलना")),
            ("अगले सात दिनों की आपकी कुंडली तैयार है। हफ़्ते के किस हिस्से पर बात करें?",
             ("काम के दिन", "शनिवार-रविवार", "पूरा हफ़्ता")),
        ],
    },
    "week_days": {
        "en": [
            ("In your chart, {best} is the strongest day of the coming week and {slow} the gentlest. "
             "What would you like to use {best} for?", ("Something at work", "Something personal", "Not sure yet")),
            ("Looking at your week: {best} scores highest, {slow} is one for going slow. What is the big thing this week?",
             ("Work", "Family", "Money")),
            ("Your next seven days peak on {best}, and {slow} is quieter. Do you have plans for either?",
             ("Yes, for {best}", "Yes, for {slow}", "Not yet")),
        ],
        "hi": [
            ("आपकी कुंडली में इस हफ़्ते {best} सबसे मज़बूत दिन है और {slow} सबसे हल्का। {best} को क्या करना चाहेंगे?",
             ("काम की कोई बात", "अपना कोई काम", "अभी तय नहीं")),
            ("आपका हफ़्ता देखा: {best} सबसे आगे है, {slow} को आराम से लें। इस हफ़्ते सबसे बड़ी बात क्या है?",
             ("काम", "परिवार", "पैसा")),
            ("अगले सात दिनों में {best} सबसे अच्छा दिखता है और {slow} थोड़ा शांत। इन दिनों का कुछ सोचा है?",
             ("हाँ, {best} का", "हाँ, {slow} का", "अभी नहीं")),
        ],
    },
    "evening": {
        "en": [
            ("I had a look at tomorrow in your chart: {mood}, {n} out of 5. What have you got planned?",
             ("Work", "Family time", "Nothing much")),
            ("Tomorrow comes out at {n} out of 5 for you, {mood}. What would make it a good one?",
             ("Finishing a task", "Some rest", "Good company")),
            ("Your chart shows {mood} for tomorrow, {n} out of 5. And how was today?",
             ("Good", "So-so", "Long")),
        ],
        "hi": [
            ("मैंने आपकी कुंडली में कल का दिन देखा: {mood}, 5 में से {n}। कल का क्या सोचा है?",
             ("काम", "परिवार के साथ समय", "कुछ ख़ास नहीं")),
            ("कल आपके लिए 5 में से {n} है, यानी {mood}। कल क्या हो जाए तो दिन अच्छा लगेगा?",
             ("कोई काम पूरा हो जाए", "थोड़ा आराम मिले", "अपनों का साथ")),
            ("कुंडली में कल {mood} दिखता है, 5 में से {n}। और आज का दिन कैसा रहा?",
             ("अच्छा", "ठीक-ठाक", "लंबा")),
        ],
    },
    "sleep": {
        "en": [
            ("The Moon is in {sign} tonight, and the day is almost done. What would help you rest?",
             ("Something calming", "My day", "Good night")),
            ("Tonight the Moon sits in {sign}. A few quiet minutes can help the mind settle. How was your day?",
             ("Good", "Busy", "A bit heavy")),
            ("With the Moon in {sign}, tonight is a good one to slow down. What is still on your mind?",
             ("Work", "Someone", "Nothing, I am sleepy")),
        ],
        "hi": [
            ("आज रात चंद्रमा {sign} राशि में है, और दिन लगभग पूरा हुआ। नींद के लिए क्या अच्छा रहेगा?",
             ("मन शांत करने की बात", "आज के दिन की बात", "शुभ रात्रि")),
            ("आज रात चाँद {sign} में है। दो मिनट की शांति से मन हल्का होता है। दिन कैसा गया?",
             ("अच्छा", "भागदौड़ वाला", "थोड़ा भारी")),
            ("चंद्रमा {sign} में है, आज की रात ज़रा धीमे हो जाएँ। मन में अभी क्या चल रहा है?",
             ("काम", "कोई अपना", "कुछ नहीं, नींद आ रही")),
        ],
    },
    "birthday": {
        "en": [
            ("Happy birthday! The Sun is back where it stood when you were born. What do you want more of this year?",
             ("Love", "Success", "Peace")),
            ("Happy birthday! The Sun returns to its birth position today, so a new year of your own begins. "
             "How are you spending it?", ("With family", "With friends", "Quietly")),
            ("Many happy returns! Today the Sun completes one full round since your last birthday. "
             "What was the best part of the year?", ("Work", "People", "Something I learned")),
        ],
        "hi": [
            ("जन्मदिन मुबारक! आज सूर्य फिर वहीं है जहाँ आपके जन्म के समय था। इस साल क्या ज़्यादा चाहिए?",
             ("प्यार", "कामयाबी", "सुकून")),
            ("जन्मदिन की बहुत शुभकामनाएँ! आज से आपका अपना नया साल शुरू है। आज का दिन कैसे मनाना है?",
             ("परिवार के साथ", "दोस्तों के साथ", "शांति से")),
            ("जन्मदिन मुबारक हो! सूर्य ने आपके पिछले जन्मदिन से एक पूरा चक्कर लगा लिया। बीते साल में सबसे अच्छा क्या रहा?",
             ("काम", "अपने लोग", "जो नया सीखा")),
        ],
    },
    "fast_ekadashi": {
        "en": [
            ("Tomorrow is {name}, a fast kept for Vishnu. Are you keeping it this time?",
             ("Yes", "Not this time", "What can I eat?")),
            ("{name} is tomorrow. The time to break the fast the next day is in the Fast Helper. How will you keep it?",
             ("Full fast", "Fruit and milk", "Not decided")),
            ("A reminder you asked for: {name} is tomorrow, the eleventh day of the Moon. Is everything ready?",
             ("Yes, all set", "Not yet", "Help me prepare")),
        ],
        "hi": [
            ("कल {name} है, विष्णु जी का व्रत। इस बार व्रत रखना है?",
             ("हाँ", "इस बार नहीं", "क्या खा सकते हैं?")),
            ("{name} कल है। अगले दिन पारण का समय फ़ास्ट हेल्पर में है। व्रत कैसे रखेंगे?",
             ("पूरा व्रत", "फल और दूध", "अभी तय नहीं")),
            ("आपने याद दिलाने को कहा था: कल {name} है। तैयारी हो गई?",
             ("हाँ, हो गई", "अभी नहीं", "तैयारी में मदद करें")),
        ],
    },
    "fast_pradosh": {
        "en": [
            ("Tomorrow is {name}, kept for Shiva around sunset. Are you keeping it?",
             ("Yes", "Not this time", "What do I do?")),
            ("{name} is tomorrow, and the evening prayer time for your city is in the app. Will you be home by then?",
             ("Yes", "Maybe a bit late", "No")),
            ("A reminder you asked for: {name} is tomorrow, a day for Shiva. How do you like to keep it?",
             ("With a fast", "With a prayer", "Tell me more")),
        ],
        "hi": [
            ("कल {name} है, शाम को शिव जी की पूजा का दिन। इस बार व्रत रखना है?",
             ("हाँ", "इस बार नहीं", "क्या करना होता है?")),
            ("{name} कल है, और आपके शहर का शाम की पूजा का समय ऐप में है। तब तक घर पहुँच जाएँगे?",
             ("हाँ", "थोड़ी देर हो सकती है", "नहीं")),
            ("आपने याद दिलाने को कहा था: कल {name} है, शिव जी का दिन। इसे कैसे रखना पसंद है?",
             ("व्रत रखकर", "पूजा करके", "और बताइए")),
        ],
    },
    "fast_sankashti": {
        "en": [
            ("Tomorrow is Sankashti Chaturthi, a fast for Ganesha that ends when the Moon rises. Are you keeping it?",
             ("Yes", "Not this time", "How is it kept?")),
            ("Sankashti Chaturthi is tomorrow, and your city's moonrise time is in the app. What will you pray for?",
             ("Family", "Work", "Peace of mind")),
            ("A reminder you asked for: tomorrow is Sankashti Chaturthi, Ganesha's day. Is everything ready?",
             ("Yes, all set", "Not yet", "Help me prepare")),
        ],
        "hi": [
            ("कल संकष्टी चतुर्थी है, गणेश जी का व्रत, जो चाँद निकलने पर खुलता है। इस बार व्रत रखना है?",
             ("हाँ", "इस बार नहीं", "कैसे रखते हैं?")),
            ("संकष्टी चतुर्थी कल है, और आपके शहर का चंद्रोदय ऐप में है। गणेश जी से क्या माँगेंगे?",
             ("परिवार के लिए", "काम के लिए", "मन की शांति")),
            ("आपने याद दिलाने को कहा था: कल संकष्टी चतुर्थी है। तैयारी हो गई?",
             ("हाँ, हो गई", "अभी नहीं", "तैयारी में मदद करें")),
        ],
    },
    "fast_purnima": {
        "en": [
            ("Tomorrow is Purnima, the full Moon, a day many keep with a fast. Are you keeping it?",
             ("Yes", "Not this time", "How is it kept?")),
            ("Purnima is tomorrow, and your city's moonrise time is in the app. How will you spend the evening?",
             ("With a prayer", "With family", "Not decided")),
            ("A reminder you asked for: the Moon is full tomorrow. Is everything ready for your fast?",
             ("Yes, all set", "Not yet", "Help me prepare")),
        ],
        "hi": [
            ("कल पूर्णिमा है, कई लोग इस दिन व्रत रखते हैं। इस बार व्रत रखना है?",
             ("हाँ", "इस बार नहीं", "कैसे रखते हैं?")),
            ("पूर्णिमा कल है, और आपके शहर का चंद्रोदय ऐप में है। शाम कैसे बिताएँगे?",
             ("पूजा करके", "परिवार के साथ", "अभी तय नहीं")),
            ("आपने याद दिलाने को कहा था: कल पूरे चाँद की रात है। व्रत की तैयारी हो गई?",
             ("हाँ, हो गई", "अभी नहीं", "तैयारी में मदद करें")),
        ],
    },
    "followup_luck": {
        "en": [
            ("Today is the day: {label}. All the best! How are you feeling?", ("Ready", "A bit nervous", "Excited")),
            ("I remember what is on for today: {label}. Good luck! Do you feel prepared?", ("Yes", "Almost", "Not really")),
            ("Good luck today with this: {label}. What would help you most right now?",
             ("A calm start", "Some courage", "Nothing, I am fine")),
        ],
        "hi": [
            ("आज वह दिन है: {label}। मेरी शुभकामनाएँ! कैसा लग रहा है?", ("तैयार हूँ", "थोड़ी घबराहट है", "बहुत उत्साह है")),
            ("मुझे याद है, आज है: {label}। सब अच्छा हो! तैयारी कैसी है?", ("पूरी है", "लगभग", "थोड़ी कम है")),
            ("आज के लिए शुभकामनाएँ: {label}। अभी सबसे ज़्यादा किससे मदद मिलेगी?",
             ("शांत मन से", "थोड़ी हिम्मत से", "सब ठीक है")),
        ],
    },
    "followup_ask": {
        "en": [
            ("You told me about this: {label}. How did it go?", ("It went well", "So-so", "Not as I hoped")),
            ("I said I would ask: {label}. How was it?", ("Good", "Okay", "Hard")),
            ("I have been curious about this one: {label}. How did it turn out?",
             ("Better than I thought", "As expected", "Not great")),
        ],
        "hi": [
            ("आपने मुझे बताया था: {label}। कैसा रहा?", ("अच्छा रहा", "ठीक-ठाक", "वैसा नहीं जैसा सोचा")),
            ("मैंने कहा था कि पूछूँगा: {label}। कैसा गया?", ("बढ़िया", "ठीक", "मुश्किल था")),
            ("यह जानने का मन था: {label}। आख़िर कैसा रहा?", ("सोच से बेहतर", "जैसा सोचा था", "ख़ास नहीं")),
        ],
    },
    # A reminder the person switched on, in its own words (notify/worship.py): no question, so no chips.
    "worship": {
        "en": [("It’s {day}, traditionally {deity}’s day. I’m here with the worship reminder you asked for.", ())],
        "hi": [("आज {day} है, परंपरा में {deity} का दिन। आपकी पूजा का समय याद दिलाने आया हूँ।", ())],
    },
}


def house_line(kind: str, house: int, i: int, **values: str) -> Line:
    """A line about the area of life of a house (``i``: 0 English, 1 Hindi), with that house's own answers."""
    return Line(kind, {**values, "area": HOUSE[house][i]}, HOUSE_CHIPS[house][i])


def write(line: Line, lang: str, last: str | None, seed: int) -> tuple[str, list[str] | None, str]:
    """(text, chips, template name) in the next wording after ``last``, the template name this person got last time for
    this type. The first wording a person gets depends on ``seed``, so not everyone starts with the same one."""
    variants = TEXTS[line.type]["hi" if lang == "hi" else "en"]
    previous = last.rpartition(":")[2] if last else ""
    n = (int(previous) + 1 if previous.isdigit() else seed) % len(variants)
    text, own = variants[n]
    chips = [c.format(**line.values) for c in (line.chips or own)]
    return text.format(**line.values), chips or None, f"{line.type}:{n}"
