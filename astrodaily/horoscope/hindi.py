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
    "Amrit": "महत्वपूर्ण और ध्यान लगाने वाले कामों के लिए अच्छा समय है।",
    "Abhijit Muhurat": "दोपहर के आसपास: निर्णायक और सार्थक कामों में मदद करता है।",
    "Shubh": "स्थिर प्रगति, योजना बनाने और लोगों के साथ काम करने के लिए अच्छा समय है।",
    "Labh": "व्यावहारिक लाभ, लेन-देन और काम पूरा करने के लिए अच्छा समय है।",
    "Char": "छोटे-मोटे कामों, रोज़ की आवाजाही और लचीले कामों के लिए अच्छा समय है।",
    "Rahu Kaal": "अस्थिर समय है (राहु काल)। बड़ी नई शुरुआत के बजाय रोज़ के कामों पर टिके रहें।",
    "Kaal": "दिन का धीमा समय है: नई प्रतिबद्धताओं से ज़्यादा रखरखाव के लिए बेहतर है।",
    "Rog": "दिन का कम ऊर्जा वाला समय है: गति संभालें और काम हल्के रखें।",
    "Udveg": "दिन का बेचैन समय है: बड़े फैसलों से ज़्यादा शांत रोज़ की दिनचर्या चुनें।",
}
_SATURN_HI = {
    "rising": ("12", "यह शनि की साढ़े साती नाम की लंबी अवधि की शुरुआत है: गति धीमी रखें और सोचने के लिए समय लें।"),
    "peak": ("1", "यह साढ़े साती नाम की लंबी अवधि का मध्य है। जल्दबाज़ी से ज़्यादा स्थिर अनुशासन काम करता है।"),
    "setting": ("2", "यह साढ़े साती का आख़िरी दौर है। अपनी प्रतिबद्धताएँ तय करने का अच्छा समय है।"),
    "ashtama": ("8", "इसे अष्टम शनि कहते हैं। धैर्य रखें और ध्यान से तैयारी करें।"),
    "ardhashtama": ("4", "अक्सर इसे ढैया कहते हैं। घर और काम की ज़िम्मेदारियों में संतुलन रखें।"),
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
        return f"आज चंद्रमा {_area_part(params.get('house'))}। स्थिर प्रगति और शांत एकाग्रता के लिए अच्छा दिन है।"
    if signal_id == "chandra_bala_poor":
        return f"आज चंद्रमा {_area_part(params.get('house'))}। संयमित गति और रोज़ के कामों के लिए दिन है।"
    if signal_id.startswith("tara_"):
        if signal_id == "tara_janma":
            return "आज का नक्षत्र आपका अपना जन्म नक्षत्र है। हल्के से चलने और अपना ख्याल रखने का दिन है।"
        kind = next((k for slug, _, k in rules.TARA_TABLE.values() if signal_id == f"tara_{slug}"), None)
        if kind == "favourable":
            return "आज का नक्षत्र आपके जन्म नक्षत्र से अच्छी तरह मेल खाता है। स्थिर और रचनात्मक मेहनत के लिए अच्छा दिन है।"
        return "आज का नक्षत्र आपके जन्म नक्षत्र से अच्छी तरह मेल नहीं खाता। अपनी रोज़ की दिनचर्या पर टिके रहें और बड़े नए कदम टालें।"
    if signal_id.startswith("gochara_"):
        planet = params.get("planet") or signal_id.split("_")[1].title()
        head = f"{plain.planet_with_hint(planet, 'hi')} {_area_part(params.get('house'))}।"
        if signal_id.endswith("_good"):
            return head + " अब स्थिर प्रगति आसानी से आती है।"
        return head + " धीमे चलें और कदम उठाने से पहले योजना बनाएँ।"
    if signal_id.startswith("sade_sati_") or signal_id in ("ashtama_shani", "ardhashtama_shani"):
        phase = params.get("phase") or ({ "sade_sati_rising": "rising", "sade_sati_peak": "peak",
                                           "sade_sati_setting": "setting", "ashtama_shani": "ashtama" }.get(signal_id)
                                         or "ardhashtama")
        house, tail = _SATURN_HI.get(phase, ("", ""))
        return f"शनि (धैर्य और मेहनत) {_area_part(int(house) if house else params.get('house'))}। {tail}"
    if signal_id.startswith("dasha_"):
        maha = plain.planet_with_hint(params.get("mahadasha", ""), "hi")
        antar = plain.planet_with_hint(params.get("antardasha", ""), "hi")
        return f"आपका मुख्य जीवन काल {maha} के अधीन है, और उसके भीतर {antar} की उप-अवधि है। मिलकर ये इस दौर की बड़ी दिशा तय करते हैं।"
    if signal_id == "amavasya":
        return "आज अमावस्या (नया चाँद) है। शांत समीक्षा और काम समेटने के लिए अच्छा है, बड़ी नई शुरुआत के लिए नहीं।"
    if signal_id == "rikta_tithi":
        return f"आज खाली चंद्र दिन ({_tithi_hi(params)}) है। नए काम शुरू करने से ज़्यादा पुराना काम पूरा करना बेहतर है।"
    if signal_id in ("tithi_nanda", "tithi_bhadra", "tithi_jaya", "tithi_purna"):
        cat_name = params.get("category") or rules.TITHI_CATEGORIES.get(signal_id, ("",))[0]
        kind = plain.TITHI_KIND_HI.get(cat_name, "एक चंद्र दिन")
        suits = plain.suits_text(params.get("suits", []), "hi")
        if signal_id == "tithi_purna":
            return f"आज {kind} ({_tithi_hi(params)}) है।" + (
                f" {suits} इस दिन के लिए उपयुक्त हैं।" if suits else ""
            )
        return f"आज {kind} ({_tithi_hi(params)}) है, और यह {suits} के लिए अच्छा है।"
    if signal_id == "special_ekadashi":
        which = "कृष्ण" if params.get("tithi_number") == 26 else "शुक्ल"
        return f"{which} एकादशी पारंपरिक रूप से सजग सादगी के लिए मानी जाती है।"
    if signal_id == "special_pradosh":
        which = "कृष्ण" if params.get("tithi_number") == 28 else "शुक्ल"
        return f"{which} प्रदोष (त्रयोदशी) शांत शाम के चिंतन के लिए अच्छा है।"
    if signal_id == "special_sankashti":
        return "संकष्टी चतुर्थी पारंपरिक रूप से स्थिर संकल्प के लिए रखी जाती है।"
    if signal_id == "special_purnima":
        return "पूर्णिमा पूर्ण चंद्रमा और साझा करने का समय है।"
    if signal_id.startswith("nakshatra_"):
        slug = signal_id[len("nakshatra_"):]
        info = rules.NAKSHATRA_CATEGORIES.get(slug)
        kind = info[1] if info else "info"
        label = info[0] if info else "Mishra"
        nak_num = params.get("nakshatra")
        nak = names.NAKSHATRA[nak_num - 1][1] if isinstance(nak_num, int) and 1 <= nak_num <= 27 else str(params.get("nakshatra", ""))
        if kind == "info":
            return f"आज चंद्रमा का नक्षत्र {nak} है, जो एक मिश्रित नक्षत्र है। रोज़ की दिनचर्या स्थिर रखें और गति संभालकर चलें।"
        desc = plain.NAKSHATRA_KIND_HI.get(label, "एक नक्षत्र")
        if kind == "favourable":
            return f"आज चंद्रमा का नक्षत्र {nak} है, {desc}। {plain.suits_text(params.get('suits', []), 'hi')} के लिए अच्छा है।"
        return f"आज चंद्रमा का नक्षत्र {nak} है, {desc}। नई शुरुआत से ज़्यादा ध्यान लगाकर करने वाले व्यावहारिक कामों के लिए बेहतर है।"
    if signal_id == "vishti_karana":
        return "दिन की शुरुआत बेचैन आधे दिन (विष्टि, जिसे भद्रा भी कहते हैं) से होती है। नई प्रतिबद्धताएँ लेने से ज़्यादा पहले से चल रहे कामों को आगे बढ़ाएँ।"
    if signal_id == "inauspicious_yoga":
        n = params.get("yoga_number")
        yoga = names.YOGA[n - 1][1] if isinstance(n, int) and 1 <= n <= 27 else str(params.get("yoga", ""))
        return f"आज का दिन-संयोग ({yoga}) काम की योजना और बारीकियों में ज़्यादा ध्यान माँगता है।"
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
