"""Daily horoscope cards: by Moon sign (public), per saved profile, and the signed-in user's own."""
import uuid
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any, Literal

import swisseph as swe
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user, get_optional_user
from ..billing.service import is_premium
from ..config import get_settings
from ..calc import festivals, zodiac
from ..calc.panchang import daily_panchang
from ..content import catalog as content_catalog
from ..content.apply import localize
from ..db import get_db, get_optional_db
from ..horoscope import service
from ..horoscope.card import DISCLAIMER
from ..horoscope.for_you import for_you
from ..horoscope.report import ENGINE_VERSION
from ..horoscope import rules
from ..horoscope.rules import RULESET_VERSION
from ..models import BirthProfile, HoroscopeFeedback, Place, User, primary_profile
from ..places.countries import in_india
from ..ratelimit import limit
from .birth import check_date, place_label, resolve_location
from .profile_routes import _own_profile, profile_moon, require_consent

Lang = Literal["en", "hi"]


class Named(BaseModel):
    en: str
    hi: str


class LocationOut(BaseModel):
    latitude: float
    longitude: float
    timezone: str
    place_name: str | None
    source: str  # explicit_place, coordinates, home, profile or default


class AreaOut(BaseModel):
    key: str
    name: Named
    score: int


class SignalOut(BaseModel):
    id: str
    kind: str
    scope: str
    reason: str                 # the engine's own English wording, always present
    params: dict[str, Any]
    text: str | None = None     # reviewed library wording, when there is some
    text_lang: Lang | None = None


class WindowOut(BaseModel):
    label: str
    start: datetime
    end: datetime
    reason: str


class WindowsOut(BaseModel):
    best: list[WindowOut]
    avoid: list[WindowOut]


class TimeWindowOut(BaseModel):
    start: datetime
    end: datetime


class ElementOut(Named):
    number: int
    ends_at: datetime
    paksha: str | None = None


class PanchangBriefOut(BaseModel):
    sunrise: datetime | None  # None near the poles on a day without a sunrise or sunset; there are no windows then
    sunset: datetime | None
    vara: Named
    tithi: ElementOut
    nakshatra: ElementOut
    yoga: ElementOut
    karana: ElementOut


class SubjectOut(BaseModel):
    type: Literal["rashi", "profile"]
    rashi: int | None = None
    rashi_name: Named | None = None
    profile_id: uuid.UUID | None = None


class DailyCardOut(BaseModel):
    """One "For today" card: one instruction and a small line. See calc/daily_rules.py."""
    kind: Literal["colour", "good_time", "food", "travel", "hair"]
    title: Named
    note: Named
    value: Named                # the short form, for the widget
    swatch: str | None = None   # the colour card only: a key the app has a colour for
    start: str | None = None    # the good_time cards only: HH:MM at the city
    end: str | None = None


class DailyDayOut(BaseModel):
    date: date_type
    cards: list[DailyCardOut]


class DailyDaysOut(BaseModel):
    days: list[DailyDayOut]


class ForYouReason(BaseModel):
    good: bool
    text: str


class ForYouOut(BaseModel):
    """The person's own line for the day, in the request's language. See horoscope/for_you.py."""
    level: Literal["good", "normal", "finish"]
    headline: str
    reasons: list[ForYouReason]
    names: str                  # the traditional names of the two checks


class TomorrowOut(BaseModel):
    """Tomorrow's times, sent with today's card so the app can move on when today's good times are over."""
    date: date_type
    rahu_kaal: TimeWindowOut
    best: WindowOut | None = None   # tomorrow's first good time, in the request's language; never for a locked account


class HoroscopeOut(BaseModel):
    date: date_type
    subject: SubjectOut
    level: Literal["A", "B"]
    location: LocationOut
    score: int
    areas: list[AreaOut]
    dos: list[SignalOut]
    donts: list[SignalOut]
    theme: SignalOut | None
    coming_up: SignalOut | None
    windows: WindowsOut
    windows_locked: bool = False   # the good and go-easy times are for paying users: the lists above are empty
    rahu_kaal: TimeWindowOut | None = None
    why: list[SignalOut]
    panchang: PanchangBriefOut
    requested_language: Lang
    text_language: Lang      # the language of the wording (en when the library has none in the requested one)
    translated: bool
    disclaimer: Named
    generated_by: str
    engine_version: str
    ruleset_version: str
    scoring_version: str
    daily_cards: list[DailyCardOut] = []   # in the order they are shown
    for_you: ForYouOut | None = None   # the person's own card only, and only when the birth star is known
    times_over: bool = False   # today's card only: today's last good time has ended
    tomorrow: TomorrowOut | None = None   # today's card only


class WidgetOut(BaseModel):
    """A few hundred bytes for a home-screen widget or a notification."""
    date: date_type
    score: int
    level: Literal["A", "B"]
    headline: str | None          # the first suggestion, in the card's wording
    caution: str | None
    best_window: WindowOut | None
    best_windows: list[WindowOut] = []   # all of the day's good times: the app picks the one to show by the clock
    avoid_window: WindowOut | None
    timezone: str
    text_language: Lang


def _explicit_location(db: Session | None, place_id: int | None, lat: float | None, lon: float | None,
                       tz: str | None) -> service.DayLocation | None:
    if place_id is None and lat is None and lon is None:
        return None
    loc = resolve_location(db, place_id, lat, lon, tz, what="the location")
    return service.DayLocation(loc.latitude, loc.longitude, loc.timezone,
                               place_label(loc.place), "explicit_place" if loc.place else "coordinates")


def _home_location(user: User | None) -> service.DayLocation | None:
    p = user.home_place if user is not None else None
    if p is None:
        return None
    return service.DayLocation(p.latitude, p.longitude, p.timezone, place_label(p), "home")


def _profile_location(p: BirthProfile) -> service.DayLocation:
    return service.DayLocation(p.latitude, p.longitude, p.timezone, p.place_name, "profile")


def _birth_location_abroad(db: Session | None, user: User | None) -> service.DayLocation | None:
    """The person's own birth place when it is outside India: closer to their day than New Delhi."""
    p = primary_profile(user) if user is not None else None
    if p is None:
        return None
    place = db.get(Place, p.place_id) if db is not None and p.place_id is not None else None
    return None if in_india(place.country_code if place else None, p.timezone) else _profile_location(p)


def _day(requested: date_type | None, loc: service.DayLocation) -> date_type:
    day = requested or service.today_in(loc.timezone)
    check_date("date", day)
    return day


def _response(core: dict[str, Any], loc: service.DayLocation, subject: SubjectOut, lang: Lang,
              db: Session | None, seed: str) -> HoroscopeOut:
    rahu = next((w for w in core["windows"]["avoid"] if w["label"] == "Rahu Kaal"), None)
    card, in_lang = localize(service.with_location(core, loc), content_catalog.get_catalog(db), lang,
                             f"{seed}:{core['date']}")
    extra = service.next_day_times(core["date"], loc.latitude, loc.longitude, loc.timezone)
    return HoroscopeOut(
        **card, times_over=bool(extra and extra["over"]), tomorrow=_tomorrow(extra, lang),
        daily_cards=service.daily_cards(core["date"], loc.latitude, loc.longitude, loc.timezone, subject.rashi), subject=subject, requested_language=lang, text_language=lang if in_lang else "en",
        translated=in_lang, disclaimer=Named(**DISCLAIMER_NAMED),
        rahu_kaal=TimeWindowOut(start=rahu["start"], end=rahu["end"]) if rahu else None,
    )


def _tomorrow(extra: dict[str, Any] | None, lang: Lang) -> TomorrowOut | None:
    if extra is None:
        return None
    best = None
    if (w := extra["first"]) is not None:
        hi = lang == "hi"
        best = WindowOut(label=w.label_hi if hi and w.label_hi else w.label, start=w.start, end=w.end,
                         reason=w.reason_hi if hi and w.reason_hi else w.reason)
    return TomorrowOut(date=extra["date"], best=best,
                       rahu_kaal=TimeWindowOut(start=extra["rahu"][0], end=extra["rahu"][1]))


DISCLAIMER_NAMED = {"en": DISCLAIMER["en"], "hi": DISCLAIMER["hi"]}


def _compute(call, *args) -> dict[str, Any]:
    try:
        return call(*args)
    except (ValueError, OverflowError, swe.Error) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _rashi_subject(rashi: int) -> SubjectOut:
    en, hi = zodiac.SIGNS[rashi - 1]
    return SubjectOut(type="rashi", rashi=rashi, rashi_name=Named(en=en, hi=hi))


# ---------------------------------------------------------------- public: by Moon sign

router = APIRouter(prefix="/v1/horoscope", tags=["horoscope"])


@router.get("/rashi/{rashi}", response_model=HoroscopeOut,
            dependencies=[Depends(limit("horoscope_public", "rate_limit_panchang_per_minute"))])
def rashi_horoscope(
    rashi: int = Path(ge=1, le=12, description="Moon sign, 1 = Aries (Mesha) ... 12 = Pisces (Meena)"),
    date: date_type | None = Query(None, description="Local date; default today at the location"),
    place_id: int | None = Query(None), lat: float | None = Query(None, ge=-66.0, le=66.0),
    lon: float | None = Query(None, ge=-180.0, le=180.0), tz: str | None = Query(None),
    lang: Lang = "en",
    db: Session | None = Depends(get_optional_db),
    user: User | None = Depends(get_optional_user),
) -> HoroscopeOut:
    """Level A card from the Moon sign alone. Location: the one given, else a signed-in user's home city,
    else their birth place when it is outside India, else New Delhi."""
    loc = (_explicit_location(db, place_id, lat, lon, tz) or _home_location(user) or _birth_location_abroad(db, user)
           or service.DEFAULT_LOCATION)
    day = _day(date, loc)
    core = _compute(service.rashi_card_core, rashi, day, loc.latitude, loc.longitude, loc.timezone)
    return _response(core, loc, _rashi_subject(rashi), lang, db, f"rashi:{rashi}")


# ---------------------------------------------------------------- personal (consent required)

profile_router = APIRouter(prefix="/v1/profiles", tags=["horoscope"],
                           dependencies=[Depends(limit("horoscope", "rate_limit_default_per_minute"))])
me_router = APIRouter(prefix="/v1/me", tags=["horoscope"],
                      dependencies=[Depends(limit("horoscope", "rate_limit_default_per_minute"))])


def _profile_card(p: BirthProfile, day: date_type, loc: service.DayLocation) -> dict[str, Any]:
    return _compute(service.personal_card_core, p, day, loc.latitude, loc.longitude, loc.timezone)


def _personal(p: BirthProfile, user: User, db: Session, date: date_type | None, place_id: int | None,
              lat: float | None, lon: float | None, tz: str | None, lang: Lang) -> HoroscopeOut:
    # Where is the person today? An explicit place, else their home city, else where they were born.
    loc = _explicit_location(db, place_id, lat, lon, tz) or _home_location(user) or _profile_location(p)
    day = _day(date, loc)
    premium = is_premium(user)
    if not premium and day > service.today_in(loc.timezone) + timedelta(days=get_settings().free_calendar_days_ahead):
        raise HTTPException(status_code=402, detail="premium_required")
    sign, _, _ = profile_moon(p)  # the person's Moon sign, so the app can show its name
    subject = SubjectOut(type="profile", profile_id=p.id, rashi=sign,
                         rashi_name=_rashi_subject(sign).rashi_name if sign else None)
    core = _profile_card(p, day, loc)
    card = _response(core, loc, subject, lang, db, f"profile:{p.id}")
    line = for_you(core, lang)
    card.for_you = ForYouOut(**line) if line else None
    if not premium and get_settings().daily_horoscope_requires_premium:
        card.windows, card.windows_locked = WindowsOut(best=[], avoid=[]), True
        if card.tomorrow is not None:
            card.tomorrow.best = None  # Rahu Kaal is free; the good time is not
        card.daily_cards = [c for c in card.daily_cards if c.kind != "good_time"]  # it is one of the times
    return card


@profile_router.get("/{profile_id}/horoscope", response_model=HoroscopeOut)
def profile_horoscope(
    profile_id: uuid.UUID, date: date_type | None = None, place_id: int | None = None,
    lat: float | None = Query(None, ge=-66.0, le=66.0), lon: float | None = Query(None, ge=-180.0, le=180.0),
    tz: str | None = None, lang: Lang = "en",
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> HoroscopeOut:
    """Level B card for a saved profile: natal Moon and nakshatra, lagna, running dasha, today's sky."""
    return _personal(_own_profile(db, user, profile_id), user, db, date, place_id, lat, lon, tz, lang)


def _first_profile(user: User) -> BirthProfile:
    profile = primary_profile(user)
    if profile is None:
        raise HTTPException(status_code=404, detail="No birth profile yet. Create one with POST /v1/profiles.")
    return profile  # the one labelled "Me", else the oldest


@me_router.get("/horoscope", response_model=HoroscopeOut)
def my_horoscope(
    date: date_type | None = None, place_id: int | None = None,
    lat: float | None = Query(None, ge=-66.0, le=66.0), lon: float | None = Query(None, ge=-180.0, le=180.0),
    tz: str | None = None, lang: Lang = "en",
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> HoroscopeOut:
    """The signed-in user's own card: their first birth profile."""
    return _personal(_first_profile(user), user, db, date, place_id, lat, lon, tz, lang)


@me_router.get("/horoscope/widget", response_model=WidgetOut)
def my_horoscope_widget(
    date: date_type | None = None, lang: Lang = "en",
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> WidgetOut:
    return widget_for(user, db, date, lang)[0]


DAILY_DAYS_BEFORE, DAILY_DAYS = 1, 8  # from yesterday, so a phone a day behind the city still has its own day


@me_router.get("/horoscope/daily-cards", response_model=DailyDaysOut)
def my_daily_cards(
    place_id: int | None = Query(None),
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> DailyDaysOut:
    """The "For today" cards for the coming days, for the home-screen widget."""
    return daily_days(user, db, _explicit_location(db, place_id, None, None, None))


def daily_days(user: User, db: Session, place: service.DayLocation | None = None) -> DailyDaysOut:
    profile = _first_profile(user)
    loc = place or _home_location(user) or _profile_location(profile)
    sign = profile_moon(profile)[0]
    times_locked = get_settings().daily_horoscope_requires_premium and not is_premium(user)
    first = service.today_in(loc.timezone) - timedelta(days=DAILY_DAYS_BEFORE)
    days = []
    for n in range(DAILY_DAYS):
        day = first + timedelta(days=n)
        cards = service.daily_cards(day, loc.latitude, loc.longitude, loc.timezone, sign, times=not times_locked)
        days.append(DailyDayOut(date=day, cards=cards))
    return DailyDaysOut(days=days)


def widget_for(user: User, db: Session, date: date_type | None, lang: Lang) -> tuple[WidgetOut, HoroscopeOut]:
    """The widget summary and the full card it was made from."""
    card = _personal(_first_profile(user), user, db, date, None, None, None, None, lang)
    out = WidgetOut(
        date=card.date, score=card.score, level=card.level,
        headline=(card.dos[0].text or card.dos[0].reason) if card.dos else None,
        caution=(card.donts[0].text or card.donts[0].reason) if card.donts else None,
        best_window=card.windows.best[0] if card.windows.best else None, best_windows=card.windows.best,
        # The avoid list is in time order; the widget shows Rahu Kaal, the one people know.
        avoid_window=next((w for w in card.windows.avoid if w.label in ("Rahu Kaal", "राहु काल")),
                          card.windows.avoid[0] if card.windows.avoid else None),
        timezone=card.location.timezone, text_language=card.text_language,
    )
    return out, card


# ---------------------------------------------------------------- calendar

class CalendarDayOut(BaseModel):
    date: date_type
    score: int                       # 1..5, the same score as that day's card
    tithi: int                       # 1..30 (15 = Purnima, 30 = Amavasya)
    tithi_name: Named
    paksha: Literal["shukla", "krishna"]
    moon: Literal["full", "new"] | None   # full or new moon day
    special: str | None              # special_ekadashi, special_pradosh, special_sankashti, special_purnima
    festivals: list[Named]           # festivals on this day, English and Hindi names
    locked: bool = False             # after tomorrow for a free account: no personal score (score is 0)


class CalendarOut(BaseModel):
    month: str                       # YYYY-MM
    timezone: str
    days: list[CalendarDayOut]


@me_router.get("/horoscope/month", response_model=CalendarOut)
def my_calendar(
    month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM"),
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> CalendarOut:
    """One short entry per day of the month for the signed-in user's own chart: the day's score, the tithi and the
    special days. Open a day with GET /v1/me/horoscope?date= for the full card."""
    p = _first_profile(user)
    loc = _home_location(user) or _profile_location(p)
    year, mon = int(month[:4]), int(month[5:])
    first = date_type(year, mon, 1)
    last = date_type(year + (mon == 12), mon % 12 + 1, 1)
    check_date("month", first)
    check_date("month", last - timedelta(days=1))
    fest = _compute(festivals.festival_days, first, last - timedelta(days=1), loc.latitude, loc.longitude, loc.timezone)
    premium = is_premium(user)
    free_until = service.today_in(loc.timezone) + timedelta(days=get_settings().free_calendar_days_ahead)
    days = []
    for n in range((last - first).days):
        day = first + timedelta(days=n)
        if not premium and day > free_until:
            # Locked: no personal score, but the tithi, special day and festivals are the same for everyone.
            pan = _compute(daily_panchang, day, loc.latitude, loc.longitude, loc.timezone)
            t = pan["tithi"]
            score, locked = 0, True
            num, tithi_en, tithi_hi, paksha = t.number, t.en, t.hi, t.extra["paksha"]
        else:
            core = _compute(service.personal_card_core, p, day, loc.latitude, loc.longitude, loc.timezone)
            tithi = core["panchang"]["tithi"]
            score, locked = core["score"], False
            num, tithi_en, tithi_hi, paksha = tithi["number"], tithi["en"], tithi["hi"], tithi["paksha"]
        special = rules.SPECIAL_TITHI_DAYS[num][0] if num in rules.SPECIAL_TITHI_DAYS else None
        days.append(CalendarDayOut(
            date=day, score=score, locked=locked, tithi=num, tithi_name=Named(en=tithi_en, hi=tithi_hi),
            paksha=paksha, moon="full" if num == 15 else "new" if num == 30 else None, special=special,
            festivals=[Named(en=f.en, hi=f.hi) for f in fest.get(day, [])]))
    return CalendarOut(month=month, timezone=loc.timezone, days=days)


# ---------------------------------------------------------------- feedback

feedback_router = APIRouter(prefix="/v1/horoscope", tags=["horoscope"],
                            dependencies=[Depends(limit("feedback", "rate_limit_default_per_minute"))])


class FeedbackIn(BaseModel):
    subject: str   # "rashi:5" or "profile:<uuid>"
    date: date_type
    rating: Literal[-1, 1]
    felt_accurate: bool | None = None


class FeedbackOut(BaseModel):
    subject: str
    date: date_type
    rating: int
    felt_accurate: bool | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, f: HoroscopeFeedback) -> "FeedbackOut":
        return cls(subject=f.subject, date=f.local_date, rating=f.rating, felt_accurate=f.felt_accurate,
                   created_at=f.created_at, updated_at=f.updated_at)


def _parse_subject(subject: str) -> tuple[str, int | uuid.UUID]:
    kind, _, rest = subject.partition(":")
    try:
        if kind == "rashi" and 1 <= int(rest) <= 12:
            return "rashi", int(rest)
        if kind == "profile":
            return "profile", uuid.UUID(rest)
    except ValueError:
        pass
    raise HTTPException(status_code=422, detail="subject must be 'rashi:1'..'rashi:12' or 'profile:<id>'")


@feedback_router.post("/feedback", response_model=FeedbackOut)
def give_feedback(body: FeedbackIn, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)) -> FeedbackOut:
    """Rate a card. Rating the same card again replaces the earlier rating."""
    check_date("date", body.date)
    kind, ref = _parse_subject(body.subject)
    profile_id = None
    if kind == "profile":
        profile = _own_profile(db, user, ref)  # type: ignore[arg-type]
        profile_id = profile.id
    subject = f"rashi:{ref}" if kind == "rashi" else f"profile:{profile_id}"
    row = db.scalar(select(HoroscopeFeedback).where(
        HoroscopeFeedback.user_id == user.id, HoroscopeFeedback.subject == subject,
        HoroscopeFeedback.local_date == body.date))
    if row is None:
        row = HoroscopeFeedback(user_id=user.id, profile_id=profile_id, subject=subject, local_date=body.date,
                                rating=body.rating, felt_accurate=body.felt_accurate,
                                engine_version=ENGINE_VERSION, ruleset_version=RULESET_VERSION)
        db.add(row)
    else:
        row.rating, row.felt_accurate = body.rating, body.felt_accurate
        row.engine_version, row.ruleset_version = ENGINE_VERSION, RULESET_VERSION
    db.commit()
    return FeedbackOut.from_row(row)
