"""Good days and times for a task (muhurta), with a fixed free preview."""
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user
from ..billing.service import is_premium
from ..calc import muhurta
from ..db import get_db
from ..horoscope import service
from ..models import User
from ..ratelimit import limit
from .birth import check_date
from .horoscope_routes import _compute, _explicit_location, _first_profile, _home_location, _profile_location
from .profile_routes import profile_moon, require_consent

router = APIRouter(prefix="/v1", tags=["muhurta"], dependencies=[Depends(limit("kundli", "rate_limit_panchang_per_minute"))])

TaskId = Literal["travel", "business", "vehicle", "housewarming", "property", "marriage", "celebration", "job", "study"]
Direction = Literal["east", "south", "west", "north"]
MAX_DAYS = 62
PREVIEW_DAYS = 30


class ReasonOut(BaseModel):
    en: str
    hi: str


class WindowOut(BaseModel):
    start: datetime
    end: datetime
    score: int           # 1..4: how many of weekday, tithi, nakshatra and choghadiya favour it
    reasons: list[ReasonOut]


class DayOut(BaseModel):
    date: date_type
    rating: Literal["best", "good", "okay", "avoid"]
    windows: list[WindowOut]
    avoid: list[ReasonOut]   # why the day is avoided, when it is


class SlotOut(BaseModel):
    name: ReasonOut
    start: datetime
    end: datetime
    nature: Literal["good", "neutral", "bad"]
    meaning: ReasonOut
    night: bool


class SpanOut(BaseModel):
    key: Literal["rahu_kaal", "yamaganda", "gulika_kaal", "abhijit"]
    name: ReasonOut
    start: datetime
    end: datetime


class DayMuhurtaOut(BaseModel):
    number: int
    name: ReasonOut
    start: datetime
    end: datetime
    nature: Literal["good", "bad"]


class DayDetailOut(BaseModel):
    date: date_type
    timezone: str
    sunrise: datetime | None  # null near the poles on a day without one
    sunset: datetime | None
    tithi: ReasonOut
    paksha: Literal["shukla", "krishna"]
    nakshatra: ReasonOut
    choghadiya: list[SlotOut]
    spans: list[SpanOut]
    muhurtas: list[DayMuhurtaOut]   # the 15 muhurtas of the daytime, from sunrise
    tara_applied: bool              # the person's birth star was checked (travel, when the birth time is known)
    task: DayOut


class MuhurtaOut(BaseModel):
    task: str
    timezone: str
    tara_applied: bool
    days: list[DayOut]


class PreviewDateOut(BaseModel):
    date: date_type
    rating: Literal["good"]


class MuhurtaPreviewOut(BaseModel):
    first: DayOut | None
    second: PreviewDateOut | None
    best_ahead: bool
    more_count: int
    timezone: str
    tara_applied: bool


def _day_out(d: muhurta.MuhurtaDay) -> DayOut:
    return DayOut(date=d.date, rating=d.rating, avoid=[ReasonOut(en=r.en, hi=r.hi) for r in d.avoid],
                  windows=[WindowOut(start=w.start, end=w.end, score=w.score,
                                     reasons=[ReasonOut(en=r.en, hi=r.hi) for r in w.reasons]) for w in d.windows])


def _where(db: Session, user: User, place_id: int | None):
    """The place of the event when one is given, else the home city, else the birth place."""
    explicit = _explicit_location(db, place_id, None, None, None)
    if explicit is not None:
        return explicit
    return _home_location(user) or _profile_location(_first_profile(user))


def _birth_nakshatra(user: User, task: str) -> int | None:
    """The person's birth star (0..26), for the tasks that check it and only when the birth time is known."""
    if not muhurta.TASKS[task].tara:
        return None
    nak = profile_moon(_first_profile(user))[1]
    return nak - 1 if nak else None


@router.get("/me/muhurta/day", response_model=DayDetailOut)
def my_muhurta_day(
    task: TaskId, date: date_type | None = None, place_id: int | None = None, direction: Direction | None = None,
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> DayDetailOut:
    """One day in full for a task: choghadiya slots, Rahu Kaal and the other spans, and the task's windows.
    ``place_id`` is where it happens (default: the home city); ``direction`` is for a journey."""
    if not is_premium(user):
        raise HTTPException(status_code=402, detail="premium_required")
    loc = _where(db, user, place_id)
    day = date or service.today_in(loc.timezone)
    check_date("date", day)
    nak = _birth_nakshatra(user, task)
    d = _compute(muhurta.day_detail, task, day, loc.latitude, loc.longitude, loc.timezone, direction, nak)
    return DayDetailOut(
        date=d.date, timezone=d.timezone, sunrise=d.sunrise, sunset=d.sunset,
        tithi=ReasonOut(en=d.tithi.en, hi=d.tithi.hi), paksha=d.paksha,
        nakshatra=ReasonOut(en=d.nakshatra.en, hi=d.nakshatra.hi),
        choghadiya=[SlotOut(name=ReasonOut(en=x.en, hi=x.hi), start=x.start, end=x.end, nature=x.nature,
                            meaning=ReasonOut(en=x.meaning.en, hi=x.meaning.hi), night=x.night) for x in d.choghadiya],
        spans=[SpanOut(key=x.key, name=ReasonOut(en=x.en, hi=x.hi), start=x.start, end=x.end) for x in d.spans],
        muhurtas=[DayMuhurtaOut(number=x.number, name=ReasonOut(en=x.en, hi=x.hi), start=x.start, end=x.end, nature=x.nature)
                  for x in d.muhurtas],
        tara_applied=nak is not None,
        task=_day_out(d.task))


@router.get("/me/muhurta", response_model=MuhurtaOut)
def my_muhurta(
    task: TaskId, start: date_type | None = None, days: int = Query(31, ge=1, le=MAX_DAYS),
    place_id: int | None = None, direction: Direction | None = None,
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> MuhurtaOut:
    """The best days and times for a task at ``place_id`` (default: the signed-in person's home city, else birth
    place). ``direction`` is for a journey; travel also checks the person's birth star when the birth time is known."""
    if not is_premium(user):
        raise HTTPException(status_code=402, detail="premium_required")
    loc = _where(db, user, place_id)
    first = start or service.today_in(loc.timezone)
    check_date("start", first)
    check_date("end", first + timedelta(days=days))
    nak = _birth_nakshatra(user, task)
    result = _compute(muhurta.evaluate_range, task, first, days, loc.latitude, loc.longitude, loc.timezone, direction, nak)
    return MuhurtaOut(task=task, timezone=loc.timezone, tara_applied=nak is not None, days=[_day_out(d) for d in result])


@router.get("/me/muhurta/preview", response_model=MuhurtaPreviewOut)
def my_muhurta_preview(
    task: TaskId, place_id: int | None = None, direction: Direction | None = None,
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> MuhurtaPreviewOut:
    """Show the first favourable day with a window still ahead, and the next ordinary good date."""
    loc = _where(db, user, place_id)
    now = datetime.now(ZoneInfo(loc.timezone))
    today = now.date()
    check_date("start", today)
    check_date("end", today + timedelta(days=PREVIEW_DAYS - 1))
    nak = _birth_nakshatra(user, task)
    days = _compute(muhurta.evaluate_range, task, today, PREVIEW_DAYS,
                    loc.latitude, loc.longitude, loc.timezone, direction, nak, now)
    favourable = [day for day in days if day.rating in ("good", "best") and day.windows]
    first = favourable[0] if favourable else None
    remaining = favourable[1:]
    second = next((day for day in remaining if day.rating == "good"), None)
    return MuhurtaPreviewOut(
        first=_day_out(first) if first is not None else None,
        second=PreviewDateOut(date=second.date, rating="good") if second is not None else None,
        best_ahead=any(day.rating == "best" for day in remaining),
        more_count=len(remaining) - int(second is not None),
        timezone=loc.timezone,
        tara_applied=nak is not None,
    )


# ---------------------------------------------------------------- pick a date: is it a good day for this?

_ORDER = {"avoid": 0, "okay": 1, "good": 2, "best": 3}


class BetterOut(BaseModel):
    date: date_type
    rating: Literal["best", "good", "okay", "avoid"]


class DateCheckOut(BaseModel):
    task: str
    date: date_type
    rating: Literal["best", "good", "okay", "avoid"]
    reason: ReasonOut | None       # the one main reason, for everyone
    full: bool                      # the rest below is Premium: empty for a free account
    reasons: list[ReasonOut] = []   # every reason for or against
    windows: list[WindowOut] = []   # the best times of the day
    better: list[BetterOut] = []    # up to 3 nearby days that rate higher
    tara_applied: bool = False      # your birth star was checked (travel, when the birth time is known)


def free_tasks() -> set[str]:
    from ..config import get_settings
    return {t.strip() for t in get_settings().datecheck_free_tasks.split(",") if t.strip()}


@router.get("/me/datecheck", response_model=DateCheckOut)
def date_check(
    task: TaskId, date: date_type, place_id: int | None = None, direction: Direction | None = None,
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> DateCheckOut:
    """Is this date a good day for this? Every account gets the verdict and its main reason for the few activities in
    ``datecheck_free_tasks``; the other activities, and the full answer (all reasons, the best times, better days nearby),
    are Premium."""
    premium = is_premium(user)
    if not premium and task not in free_tasks():
        raise HTTPException(status_code=402, detail="premium_required")
    loc = _where(db, user, place_id)
    check_date("date", date)
    nak = _birth_nakshatra(user, task)
    days = _compute(muhurta.evaluate_range, task, date, 1, loc.latitude, loc.longitude, loc.timezone, direction, nak)
    d = days[0]
    main = d.avoid[0] if d.avoid else (d.windows[0].reasons[0] if d.windows and d.windows[0].reasons else None)
    out = DateCheckOut(task=task, date=date, rating=d.rating,
                       reason=ReasonOut(en=main.en, hi=main.hi) if main else None, full=premium)
    if not premium:
        return out
    seen: dict[str, ReasonOut] = {}
    for r in (d.avoid or [r for w in d.windows for r in w.reasons]):
        seen.setdefault(r.en, ReasonOut(en=r.en, hi=r.hi))
    out.reasons = list(seen.values())
    out.windows = _day_out(d).windows
    out.tara_applied = nak is not None
    if _ORDER[d.rating] < _ORDER["best"]:
        first = max(date, service.today_in(loc.timezone))
        check_date("end", first + timedelta(days=30))
        ahead = _compute(muhurta.evaluate_range, task, first, 30, loc.latitude, loc.longitude, loc.timezone, direction, nak)
        out.better = [BetterOut(date=x.date, rating=x.rating) for x in ahead
                      if x.date != date and _ORDER[x.rating] > _ORDER[d.rating]][:3]
    return out
