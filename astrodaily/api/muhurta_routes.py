"""Good days and times for a task (muhurta). A paying feature."""
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Literal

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
from .horoscope_routes import _compute, _first_profile, _home_location, _profile_location
from .profile_routes import require_consent

router = APIRouter(prefix="/v1", tags=["muhurta"], dependencies=[Depends(limit("kundli", "rate_limit_panchang_per_minute"))])

TaskId = Literal["travel", "business", "vehicle", "housewarming", "property"]
MAX_DAYS = 62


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


class MuhurtaOut(BaseModel):
    task: str
    timezone: str
    days: list[DayOut]


@router.get("/me/muhurta", response_model=MuhurtaOut)
def my_muhurta(
    task: TaskId, start: date_type | None = None, days: int = Query(31, ge=1, le=MAX_DAYS),
    user: User = Depends(require_consent), db: Session = Depends(get_db),
) -> MuhurtaOut:
    """The best days and times for a task at the signed-in person's home city (else birth place)."""
    if not is_premium(user):
        raise HTTPException(status_code=402, detail="premium_required")
    p = _first_profile(user)
    loc = _home_location(user) or _profile_location(p)
    first = start or service.today_in(loc.timezone)
    check_date("start", first)
    check_date("end", first + timedelta(days=days))
    result = _compute(muhurta.evaluate_range, task, first, days, loc.latitude, loc.longitude, loc.timezone)
    return MuhurtaOut(task=task, timezone=loc.timezone, days=[
        DayOut(date=d.date, rating=d.rating, avoid=[ReasonOut(en=r.en, hi=r.hi) for r in d.avoid],
               windows=[WindowOut(start=w.start, end=w.end, score=w.score,
                                  reasons=[ReasonOut(en=r.en, hi=r.hi) for r in w.reasons]) for w in d.windows])
        for d in result])
