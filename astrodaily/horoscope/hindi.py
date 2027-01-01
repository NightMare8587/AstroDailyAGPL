"""Plain Hindi wording for the engine's sentences (used when the snippet library has no Hindi line)."""
from typing import Any

from ..calc import names, zodiac
from ..content import plain
from . import rules

_WINDOW_LABELS_HI = {
    "Amrit": "अमृत", "Abhijit Muhurat": "अभिजीत मुहूर्त", "Shubh": "शुभ", "Labh": "लाभ",
    "Char": "चर", "Rahu Kaal": "राहु काल", "Kaal": "काल", "Rog": "रोग", "Udveg": "उद्वेग",
}

_WINDOW_REASONS_HI = {
    "Amrit": "ज़रूरी और पूरा ध्यान माँगने वाले काम के लिए अच्छा समय है।",
    "Abhijit Muhurat": "दोपहर के आसपास: फ़ैसले लेने और ज़रूरी काम निपटाने का अच्छा समय है।",
    "Shubh": "योजना बनाने, लोगों के साथ काम करने और काम आगे बढ़ाने का अच्छा समय है।",
    "Labh": "खरीद-बिक्री, पैसों के काम और शुरू किया काम पूरा करने का अच्छा समय है।",
    "Char": "बाहर के छोटे काम, आना-जाना और बदलते रहने वाले कामों के लिए अच्छा समय है।",
    "Rahu Kaal": "यह राहु काल है, थोड़ा अनिश्चित समय। रोज़ के काम करें, कोई बड़ा नया काम शुरू न करें।",
    "Kaal": "दिन का धीमा समय है: नया वादा करने से अच्छा है पहले के काम देखना।",
    "Rog": "इस समय ऊर्जा कम लग सकती है: धीरे चलें और हल्के काम रखें।",
    "Udveg": "इस समय मन बेचैन रह सकता है: रोज़ के काम करें, बड़े फ़ैसले बाद में लें।",
}
_SATURN_HI = {
    "rising": ("12", "यहाँ से साढ़े साती नाम का लंबा समय शुरू होता है, जिसमें सब्र काम आता है। धीरे चलें और सोचने का समय निकालें।"),
    "peak": ("1", "यह साढ़े साती नाम के लंबे समय का बीच का हिस्सा है, जिसमें सब्र काम आता है। जल्दबाज़ी से अच्छा है नियम से काम करते रहना।"),
    "setting": ("2", "यह साढ़े साती नाम के लंबे समय का आख़िरी हिस्सा है, जिसमें सब्र काम आता है। अपने वादे और ज़िम्मेदारियाँ निपटाने का अच्छा समय है।"),
    "ashtama": ("8", "इसे अष्टम शनि कहते हैं, यह धीमा दौर होता है। सब्र रखें और अच्छे से तैयारी करें।"),
    "ardhashtama": ("4", "इसे अक्सर ढैया कहते हैं, यह धीमा दौर होता है। घर और काम, दोनों को ठीक से समय दें।"),
}


def window_label_hi(label: str) -> str:
    return _WINDOW_LABELS_HI.get(label, label)


def window_reason_hi(label: str) -> str:
    return _WINDOW_REASONS_HI.get(label, "")


def _planet_hi(value: Any) -> str:
    key = str(value).title()
    return zodiac.PLANET_NAMES.get(key, (key, key))[1]


def _sign_hi(value: Any) -> str:
    try:
        n = int(value)
        if 1 <= n <= 12:
            return zodiac.SIGNS[n - 1][1]
    except (TypeError, ValueError):
        pass
    for en, hi in zodiac.SIGNS:
        if en == value:
            return hi
    return str(value)


def _tithi_hi(params: dict[str, Any]) -> str:
    n = params.get("tithi_number")
    if not isinstance(n, int) or not 1 <= n <= 30:
        return str(params.get("tithi_name", ""))
    if n == 15:
        return names.PURNIMA[1]
    if n == 30:
        return names.AMAVASYA[1]
    return names.TITHI[(n - 1) % 15][1]


def _vara_hi(params: dict[str, Any]) -> str:
    vara = str(params.get("vara", ""))
    for en, hi in names.VARA:
        if en.lower() == vara.lower():
            return hi
    return vara


def _area_part(house: Any) -> str:
    area = plain.area(house if isinstance(house, int) else None, "hi")
    return f"आपके जीवन के {area} वाले हिस्से में है" if area else "आपके जीवन के एक हिस्से में है"


def signal_reason_hi(signal_id: str, params: dict[str, Any]) -> str:
    params = params or {}
    if signal_id == "chandra_bala_good":
        return f"आज चंद्रमा {_area_part(params.get('house'))}। आराम से, मन लगाकर काम निपटाने के लिए अच्छा दिन है।"
    if signal_id == "chandra_bala_poor":
        return f"आज चंद्रमा {_area_part(params.get('house'))}। आज जल्दी न करें, रोज़ के कामों पर ध्यान दें।"
    if signal_id.startswith("tara_"):
        if signal_id == "tara_janma":
            return "आज का नक्षत्र आपका अपना जन्म नक्षत्र है। आज आराम से चलें और अपना ध्यान रखें।"
        kind = next((k for slug, _, k in rules.TARA_TABLE.values() if signal_id == f"tara_{slug}"), None)
        if kind == "favourable":
            return "आज का नक्षत्र आपके जन्म नक्षत्र से अच्छा मेल खाता है। किसी काम में लगकर मेहनत करने के लिए अच्छा दिन है।"
        return "आज का नक्षत्र आपके जन्म नक्षत्र से कम मेल खाता है। रोज़ के काम करें और कोई बड़ा नया कदम अभी टालें।"
    if signal_id.startswith("gochara_"):
        planet = params.get("planet") or signal_id.split("_")[1].title()
        head = f"{plain.planet_with_hint(planet, 'hi')} {_area_part(params.get('house'))}।"
        if signal_id.endswith("_good"):
            return head + " अभी इस हिस्से के काम आसानी से बन सकते हैं।"
        return head + " अभी यहाँ काम धीरे बन सकते हैं, इसलिए पहले सोचें, फिर कदम उठाएँ।"
    if signal_id.startswith("sade_sati_") or signal_id in ("ashtama_shani", "ardhashtama_shani"):
        phase = params.get("phase") or ({ "sade_sati_rising": "rising", "sade_sati_peak": "peak",
                                           "sade_sati_setting": "setting", "ashtama_shani": "ashtama" }.get(signal_id)
                                         or "ardhashtama")
        house, tail = _SATURN_HI.get(phase, ("", ""))
        return f"शनि (धैर्य और मेहनत) {_area_part(int(house) if house else params.get('house'))}। {tail}"
    if signal_id.startswith("dasha_"):
        maha = plain.planet_with_hint(params.get("mahadasha", ""), "hi")
        antar = plain.planet_with_hint(params.get("antardasha", ""), "hi")
        return f"अभी {maha} का लंबा दौर चल रहा है, और उसके अंदर {antar} का छोटा दौर। इस लंबे दौर की बड़ी बातें इन्हीं दोनों से जुड़ी रह सकती हैं।"
    if signal_id == "amavasya":
        return "आज अमावस्या (नया चाँद) है। पिछले काम देखने और निपटाने के लिए अच्छा है, बड़ी नई शुरुआत के लिए नहीं।"
    if signal_id == "rikta_tithi":
        return f"आज {_tithi_hi(params)} है, जिसे खाली तिथि कहते हैं। नया काम शुरू करने से अच्छा है पुराना पूरा करना।"
    if signal_id in ("tithi_nanda", "tithi_bhadra", "tithi_jaya", "tithi_purna"):
        cat_name = params.get("category") or rules.TITHI_CATEGORIES.get(signal_id, ("",))[0]
        kind = plain.TITHI_KIND_HI.get(cat_name, "एक चंद्र दिन")
        suits = plain.suits_text(params.get("suits", []), "hi")
        if signal_id == "tithi_purna":
            return f"आज {kind} ({_tithi_hi(params)}) है।" + (
                f" आज ये काम अच्छे रहते हैं: {suits}।" if suits else ""
            )
        return f"आज {kind} ({_tithi_hi(params)}) है, और यह {suits} के लिए अच्छा है।"
    if signal_id == "special_ekadashi":
        which = "कृष्ण" if params.get("tithi_number") == 26 else "शुक्ल"
        return f"{which} एकादशी: कई लोग यह दिन सादगी और शांति से बिताते हैं।"
    if signal_id == "special_pradosh":
        which = "कृष्ण" if params.get("tithi_number") == 28 else "शुक्ल"
        return f"{which} प्रदोष (त्रयोदशी): शाम को शांति से बैठकर सोचने के लिए अच्छा है।"
    if signal_id == "special_sankashti":
        return "संकष्टी चतुर्थी: परंपरा में इसे अपने इरादे पर टिके रहने का दिन माना जाता है।"
    if signal_id == "special_purnima":
        return "पूर्णिमा यानी पूरा चाँद: काम पूरे करने और मिल-बाँटने का समय।"
    if signal_id.startswith("nakshatra_"):
        slug = signal_id[len("nakshatra_"):]
        info = rules.NAKSHATRA_CATEGORIES.get(slug)
        kind = info[1] if info else "info"
        label = info[0] if info else "Mishra"
        nak_num = params.get("nakshatra")
        nak = names.NAKSHATRA[nak_num - 1][1] if isinstance(nak_num, int) and 1 <= nak_num <= 27 else str(params.get("nakshatra", ""))
        if kind == "info":
            return f"आज चंद्रमा का नक्षत्र {nak} है, जो एक मिश्रित नक्षत्र है। रोज़ के काम करें और खुद पर ज़्यादा बोझ न डालें।"
        desc = plain.NAKSHATRA_KIND_HI.get(label, "एक नक्षत्र")
        if kind == "favourable":
            return f"आज चंद्रमा का नक्षत्र {nak} है, {desc}। {plain.suits_text(params.get('suits', []), 'hi')} के लिए अच्छा है।"
        return f"आज चंद्रमा का नक्षत्र {nak} है, {desc}। कुछ नया शुरू करने से अच्छा है ध्यान से करने वाले ज़रूरी काम निपटाना।"
    if signal_id == "vishti_karana":
        return "दिन की शुरुआत विष्टि (भद्रा) नाम के अनिश्चित समय से होती है। नए वादे करने के बजाय पहले से चल रहे काम आगे बढ़ाएँ।"
    if signal_id == "inauspicious_yoga":
        n = params.get("yoga_number")
        yoga = names.YOGA[n - 1][1] if isinstance(n, int) and 1 <= n <= 27 else str(params.get("yoga", ""))
        return f"आज के योग (सूरज और चाँद के मेल से बना {yoga}) में थोड़ी सावधानी अच्छी है। समय और छोटी बातें दोबारा देख लें।"
    if signal_id.startswith("vara_"):
        return f"{_vara_hi(params)} {plain.planet_with_hint(params.get('lord', ''), 'hi')} का दिन है।"
    if signal_id == "mercury_retrograde":
        return "बुध (सोच और बातचीत) अभी पीछे चलते दिख रहे हैं, जिसे वक्री कहते हैं। संदेशों, यात्रा की जानकारी और योजनाओं को दोबारा जाँचें।"
    if signal_id.startswith("coming_up_"):
        planet = plain.planet_with_hint(params.get("planet", ""), "hi")
        sign = _sign_hi(params.get("to_sign"))
        when = str(params.get("when", ""))[:10]
        house = params.get("house")
        where = f", यानी आपके जीवन के {plain.area(house, 'hi')} वाले हिस्से में" if isinstance(house, int) else ""
        return f"आगे: {when} को {planet} {sign} में प्रवेश करेगा{where}।"
    return ""
