"""Rule evaluation: turns DayContext and optional NatalContext into Signal instances."""
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Literal

from astrodaily.calc import zodiac
from astrodaily.calc.transits import GrahaTransit, house_from, next_ingress, sade_sati_state
from astrodaily.content import plain
from . import hindi, rules, weights

SignalKind = Literal["favourable", "unfavourable", "theme", "coming_up", "info"]
SignalScope = Literal["daily", "standing"]


@dataclass(frozen=True)
class Signal:
    id: str
    params: dict[str, Any]
    weights: dict[str, float]
    reason: str
    kind: SignalKind
    scope: SignalScope = "daily"
    reason_hi: str = ""


@dataclass(frozen=True)
class DayContext:
    date: date
    panchang: dict[str, Any]
    transits: dict[str, GrahaTransit]


@dataclass(frozen=True)
class NatalContext:
    moon_sign: int
    moon_nakshatra: int | None = None
    lagna_sign: int | None = None
    running_dasha: dict[str, str] | None = None
    planet_details: dict[str, dict[str, Any]] | None = None


def _weights_for(key: str) -> dict[str, float]:
    row = weights.WEIGHTS[key]
    return {area: float(row[area]) for area in weights.AREAS}


def _find_running_dasha(mahadashas: list[dict[str, Any]], as_of: datetime) -> dict[str, str] | None:
    for maha in mahadashas:
        if maha["start"] <= as_of < maha["end"]:
            for antar in maha.get("antardashas", ()):
                if antar["start"] <= as_of < antar["end"]:
                    return {"mahadasha": maha["lord"], "antardasha": antar["lord"]}
            return {"mahadasha": maha["lord"], "antardasha": maha["lord"]}
    return None


def natal_from_chart(chart: dict[str, Any], as_of: datetime | None = None) -> NatalContext:
    """Build a Level B NatalContext from a ``compute_chart`` dictionary."""
    planets = chart["planets"]
    moon = next(p for p in planets if p["key"] == "Moon")
    planet_details = {
        p["key"]: {"house": p["house"], "dignity": p["dignity"], "sign": p["sign"]}
        for p in planets
    }

    dasha_info = chart.get("dasha") or {}
    running_dasha: dict[str, str] | None = None
    if as_of is not None:
        mahadashas = dasha_info.get("mahadashas") or []
        if as_of.tzinfo is None and mahadashas:
            as_of = as_of.replace(tzinfo=mahadashas[0]["start"].tzinfo)
        running_dasha = _find_running_dasha(mahadashas, as_of)
    else:
        current = dasha_info.get("current")
        if current and "mahadasha" in current and "antardasha" in current:
            running_dasha = {
                "mahadasha": current["mahadasha"]["lord"],
                "antardasha": current["antardasha"]["lord"],
            }

    return NatalContext(
        moon_sign=int(moon["sign"]),
        moon_nakshatra=int(moon["nakshatra"]),
        lagna_sign=int(chart["lagna"]["sign"]),
        running_dasha=running_dasha,
        planet_details=planet_details,
    )


def _chandra_bala_signals(day: DayContext, natal: NatalContext) -> list[Signal]:
    moon_sign = day.transits["Moon"].sign
    house = house_from(moon_sign, natal.moon_sign)
    if house in rules.CHANDRA_BALA_GOOD_HOUSES:
        return [Signal(
            id="chandra_bala_good",
            params={"house": house, "moon_sign": moon_sign},
            weights=_weights_for("chandra_bala_good"),
            reason=f"The Moon is in {plain.in_area(house)} today. A good day to get things done calmly.",
            kind="favourable",
        )]
    return [Signal(
        id="chandra_bala_poor",
        params={"house": house, "moon_sign": moon_sign},
        weights=_weights_for("chandra_bala_poor"),
        reason=f"The Moon is in {plain.in_area(house)} today. Take it slowly and stick to everyday tasks.",
        kind="unfavourable",
    )]


def _tara_bala_signals(day: DayContext, natal: NatalContext) -> list[Signal]:
    if natal.moon_nakshatra is None:
        return []
    today_nak = int(day.panchang["nakshatra"].number)
    count = (today_nak - natal.moon_nakshatra) % 27 + 1
    tara = (count - 1) % 9 + 1
    slug, label, kind = rules.TARA_TABLE[tara]
    sig_id = f"tara_{slug}"
    if kind == "favourable":
        reason = "Today's star goes well with your birth star. A good day to work on something and stick with it."
    elif tara == 1:
        reason = "Today's star is your own birth star. Take it easy and look after yourself."
    else:
        reason = "Today's star does not go well with your birth star. Keep to your usual routine and hold off on big new steps."
    return [Signal(
        id=sig_id,
        params={"tara": tara, "tara_name": label, "count": count, "nakshatra": today_nak},
        weights=_weights_for(sig_id),
        reason=reason,
        kind=kind,  # type: ignore[arg-type]
    )]


def _gochara_signals(day: DayContext, natal: NatalContext) -> list[Signal]:
    out: list[Signal] = []
    for planet, favourable_houses in rules.GOCHARA_FAVOURABLE_HOUSES.items():
        if planet == "Moon":
            continue  # Covered by Chandra Bala.
        transit = day.transits[planet]
        house = house_from(transit.sign, natal.moon_sign)
        good = house in favourable_houses
        suffix = "good" if good else "poor"
        sig_id = f"gochara_{planet.lower()}_{suffix}"
        if good:
            reason = f"{plain.planet_with_hint(planet)} is in {plain.in_area(house)}. Things here tend to go more easily now."
        else:
            reason = f"{plain.planet_with_hint(planet)} is in {plain.in_area(house)}. Things here may be slow now, so plan before you act."
        out.append(Signal(
            id=sig_id,
            params={"planet": planet, "house": house, "sign": transit.sign, "retrograde": transit.retrograde},
            weights=_weights_for(sig_id),
            reason=reason,
            kind="favourable" if good else "unfavourable",
            scope="standing" if planet in rules.SLOW_GRAHAS else "daily",
        ))
    return out


def _saturn_cycle_signals(day: DayContext, natal: NatalContext) -> list[Signal]:
    saturn_sign = day.transits["Saturn"].sign
    state = sade_sati_state(natal.moon_sign, saturn_sign)
    if state is None:
        return []
    house = house_from(saturn_sign, natal.moon_sign)
    id_map = {
        "rising": ("sade_sati_rising", "Saturn (patience and hard work) is in the rest-and-spending part of your life. This starts Sade Sati, a long phase that asks for patience. Take it slowly and give yourself time to think."),
        "peak": ("sade_sati_peak", "Saturn (patience and hard work) is in your Moon sign: this is the middle of Sade Sati, a long phase that asks for patience. Regular effort works better than rushing."),
        "setting": ("sade_sati_setting", "Saturn (patience and hard work) is in the money-and-family part of your life, the last part of Sade Sati, a long phase that asks for patience. A good time to sort out your promises and duties."),
        "ashtama": ("ashtama_shani", "Saturn (patience and hard work) is in the sudden-change part of your life. This is called Ashtama Shani, a slower phase. Be patient and get ready carefully."),
        "ardhashtama": ("ardhashtama_shani", "Saturn (patience and hard work) is in the home part of your life. This is often called Dhaiya, a slower phase. Share your time fairly between home and work."),
    }
    sig_id, reason = id_map[state]
    return [Signal(
        id=sig_id,
        params={"phase": state, "saturn_sign": saturn_sign, "house": house},
        weights=_weights_for(sig_id),
        reason=reason,
        kind="theme",
        scope="standing",
    )]


def _lord_tone(lord: str, natal: NatalContext) -> tuple[float, dict[str, Any]]:
    details = (natal.planet_details or {}).get(lord)
    if not details:
        return 0.0, {"dignity": None, "house": None}
    dignity = details.get("dignity")
    house = details.get("house")
    tone = rules.DASHA_DIGNITY_TONE.get(dignity, 0.0) + rules.DASHA_HOUSE_TONE.get(house, 0.0)
    return tone, {"dignity": dignity, "house": house}


def _dasha_signals(natal: NatalContext) -> list[Signal]:
    if not natal.running_dasha:
        return []
    maha = natal.running_dasha["mahadasha"]
    antar = natal.running_dasha["antardasha"]
    maha_tone, maha_meta = _lord_tone(maha, natal)
    antar_tone, antar_meta = _lord_tone(antar, natal)
    combined_tone = 0.6 * maha_tone + 0.4 * antar_tone

    base = _weights_for("dasha_base")
    dasha_weights: dict[str, float] = {}
    for area, val in base.items():
        # Shift gently by combined_tone and keep bounded within [-0.5, 0.5] (inside [-2, 2]).
        adjusted = val + combined_tone
        dasha_weights[area] = round(max(-0.5, min(0.5, adjusted)), 4)

    sig_id = f"dasha_{maha.lower()}_{antar.lower()}"
    return [Signal(
        id=sig_id,
        params={
            "mahadasha": maha,
            "antardasha": antar,
            "maha_dignity": maha_meta["dignity"],
            "maha_house": maha_meta["house"],
            "antar_dignity": antar_meta["dignity"],
            "antar_house": antar_meta["house"],
        },
        weights=dasha_weights,
        reason=f"You are in a long {plain.planet_with_hint(maha)} period, with a shorter {plain.planet_with_hint(antar)} period inside it. Together they shape this part of your life.",
        kind="theme",
        scope="standing",
    )]


def _panchang_signals(day: DayContext) -> list[Signal]:
    out: list[Signal] = []
    panchang = day.panchang
    tithi = panchang["tithi"]
    tithi_num = int(tithi.number)
    paksha = tithi.extra.get("paksha", "shukla")

    # Tithi category (complete partition of 1..30)
    if tithi_num == rules.AMAVASYA_TITHI_NUMBER:
        out.append(Signal(
            id="amavasya",
            params={"tithi_number": tithi_num, "tithi_name": tithi.en, "suits": ["quiet_review", "closure"]},
            weights=_weights_for("amavasya"),
            reason="Today is the new moon (Amavasya). Good for looking back quietly and finishing things, not for big new starts.",
            kind="unfavourable",
        ))
    else:
        paksha_num = (tithi_num - 1) % 15 + 1
        tithi_sig_id = rules.TITHI_SIGNAL_BY_PAKSHA_NUM[paksha_num]
        cat_name, cat_kind, _, suits = rules.TITHI_CATEGORIES[tithi_sig_id]
        if tithi_sig_id == "rikta_tithi":
            reason = f"Today is {tithi.en}, called an empty Moon day. Better to finish old work than to start new plans."
        else:
            reason = f"It is {plain.TITHI_KIND.get(cat_name, 'a Moon day')} ({tithi.en}), good for {plain.suits_text(suits)}."
        out.append(Signal(
            id=tithi_sig_id,
            params={
                "tithi_number": tithi_num,
                "tithi_name": tithi.en,
                "paksha": paksha,
                "category": cat_name,
                "suits": list(suits),
            },
            weights=_weights_for(tithi_sig_id),
            reason=reason,
            kind=cat_kind,  # type: ignore[arg-type]
        ))

    # Special lunar days (info, zero weight)
    if tithi_num in rules.SPECIAL_TITHI_DAYS:
        sp_id, sp_label, sp_reason = rules.SPECIAL_TITHI_DAYS[tithi_num]
        out.append(Signal(
            id=sp_id,
            params={"tithi_number": tithi_num, "label": sp_label},
            weights=_weights_for("neutral"),
            reason=sp_reason,
            kind="info",
        ))

    # Nakshatra category (complete partition of 1..27)
    nak = panchang["nakshatra"]
    nak_num = int(nak.number)
    nak_slug = rules.NAKSHATRA_CATEGORY_BY_NUM[nak_num]
    nak_label, nak_kind, _, nak_suits = rules.NAKSHATRA_CATEGORIES[nak_slug]
    nak_sig_id = f"nakshatra_{nak_slug}"
    if nak_kind == "info":
        nak_reason = f"The Moon's star today is {nak.en}, a mixed star. Keep to your routine and do not overdo it."
    elif nak_kind == "favourable":
        nak_reason = f"The Moon's star today is {nak.en}, {plain.NAKSHATRA_KIND.get(nak_label, 'a star')}. Good for {plain.suits_text(nak_suits)}."
    else:
        nak_reason = f"The Moon's star today is {nak.en}, {plain.NAKSHATRA_KIND.get(nak_label, 'a star')}. Better for practical work that needs attention than for starting something new."
    out.append(Signal(
        id=nak_sig_id,
        params={"category": nak_label, "nakshatra": nak_num, "suits": list(nak_suits)},
        weights=_weights_for(nak_sig_id) if nak_kind != "info" else _weights_for("neutral"),
        reason=nak_reason,
        kind=nak_kind,  # type: ignore[arg-type]
    ))

    karana = panchang["karana"]
    if karana.en == rules.VISHTI_KARANA_EN:
        out.append(Signal(
            id="vishti_karana",
            params={"karana": karana.en},
            weights=_weights_for("vishti_karana"),
            reason="The day starts with an uncertain spell called Vishti, or Bhadra. Carry on with what you have started and avoid new promises.",
            kind="unfavourable",
        ))

    yoga = panchang["yoga"]
    if yoga.en in rules.INAUSPICIOUS_YOGAS:
        out.append(Signal(
            id="inauspicious_yoga",
            params={"yoga": yoga.en, "yoga_number": int(yoga.number)},
            weights=_weights_for("inauspicious_yoga"),
            reason=f"Today's sun and moon combination ({yoga.en}) calls for care. Check your timings and the small details.",
            kind="unfavourable",
        ))

    vara_en = panchang["vara"][0]
    lord = rules.VARA_LORDS[vara_en]
    vara_suits = list(rules.VARA_SUITS[vara_en])
    out.append(Signal(
        id=f"vara_{vara_en.lower()}",
        params={"vara": vara_en, "lord": lord, "suits": vara_suits},
        weights=_weights_for("neutral"),
        reason=f"{vara_en} is the day of {plain.planet_with_hint(lord)}.",
        kind="info",
    ))

    mercury = day.transits["Mercury"]
    if mercury.retrograde:
        out.append(Signal(
            id="mercury_retrograde",
            params={"sign": mercury.sign},
            weights=_weights_for("neutral"),
            reason="Mercury (thinking and talking) seems to move backwards right now, which is called retrograde. Double-check messages, travel details and plans.",
            kind="info",
        ))

    return out


def _coming_up_signals(day: DayContext, natal: NatalContext | None) -> list[Signal]:
    sunrise = day.panchang["sunrise"] or day.panchang["moment"]
    earliest = None
    for key in rules.COMING_UP_GRAHAS:
        ing = next_ingress(key, after=sunrise, within_days=rules.COMING_UP_WINDOW_DAYS)
        if ing is not None and (earliest is None or ing.when < earliest.when):
            earliest = ing
    if earliest is None:
        return []

    to_sign_name = zodiac.SIGNS[earliest.to_sign - 1][0]
    new_house = house_from(earliest.to_sign, natal.moon_sign) if natal is not None else None
    house_note = f" ({plain.in_area(new_house)})" if new_house is not None else ""
    return [Signal(
        id=f"coming_up_{earliest.key.lower()}_ingress",
        params={
            "planet": earliest.key,
            "from_sign": earliest.from_sign,
            "to_sign": earliest.to_sign,
            "when": earliest.when.isoformat(),
            "house": new_house,
        },
        weights=_weights_for("neutral"),
        reason=f"Coming up: {plain.planet_with_hint(earliest.key)} moves into {to_sign_name}{house_note} on {earliest.when.date().isoformat()}.",
        kind="coming_up",
    )]


def evaluate_signals(day: DayContext, natal: NatalContext | None) -> list[Signal]:
    """Evaluate all applicable horoscope rule families for ``day`` and optional ``natal``."""
    signals: list[Signal] = []
    if natal is not None:
        signals.extend(_chandra_bala_signals(day, natal))
        signals.extend(_tara_bala_signals(day, natal))
        signals.extend(_gochara_signals(day, natal))
        signals.extend(_saturn_cycle_signals(day, natal))
        signals.extend(_dasha_signals(natal))
    signals.extend(_panchang_signals(day))
    signals.extend(_coming_up_signals(day, natal))
    return [replace(s, reason_hi=hindi.signal_reason_hi(s.id, s.params)) for s in signals]
