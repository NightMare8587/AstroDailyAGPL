"""Upcoming fasts and fast-reminder preferences (free)."""
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..calc.fasts import FAST_KINDS, FastDay, normalize_fast_kinds, upcoming_fasts
from ..db import get_db
from ..horoscope import service
from ..models import User, primary_profile
from ..ratelimit import limit
from .horoscope_routes import _home_location, _profile_location
from .notification_routes import _ensure_prefs
from .profile_routes import require_consent
from .routes import Named
from .schemas import PlaceOut

router = APIRouter(
    prefix="/v1/me",
    tags=["fasts"],
    dependencies=[Depends(limit("fasts", "rate_limit_default_per_minute"))],
)

FastKind = Literal["ekadashi", "pradosh", "sankashti", "purnima"]


class FastWindowOut(BaseModel):
    start: datetime
    end: datetime | None = None


class FastDayOut(BaseModel):
    kind: FastKind
    date: date_type
    name: Named
    paksha: Literal["shukla", "krishna"]
    parana: FastWindowOut | None = None
    moonrise: datetime | None = None
    pradosh_kaal: FastWindowOut | None = None


class FastsOut(BaseModel):
    kept: list[FastKind]
    timezone: str
    place: PlaceOut | None = None
    fasts: list[FastDayOut]
    ongoing: FastDayOut | None = None


class FastsIn(BaseModel):
    fasts: list[FastKind]


def _location_for(user: User) -> tuple[service.DayLocation, PlaceOut | None]:
    home = _home_location(user)
    if home is not None:
        return home, PlaceOut.from_place(user.home_place) if user.home_place else None
    profile = primary_profile(user)
    if profile is not None:
        return _profile_location(profile), None
    return service.DEFAULT_LOCATION, None


def _fast_out(f: FastDay) -> FastDayOut:
    return FastDayOut(
        kind=f.kind,  # type: ignore[arg-type]
        date=f.date,
        name=Named(en=f.name_en, hi=f.name_hi),
        paksha=f.paksha,  # type: ignore[arg-type]
        parana=FastWindowOut(start=f.parana.start, end=f.parana.end) if f.parana else None,
        moonrise=f.moonrise,
        pradosh_kaal=FastWindowOut(start=f.pradosh_kaal.start, end=f.pradosh_kaal.end) if f.pradosh_kaal else None,
    )


def _kept_list(user: User) -> list[FastKind]:
    prefs = user.notification_prefs
    return normalize_fast_kinds(prefs.fasts if prefs else "")  # type: ignore[return-value]


def _schedule(loc: service.DayLocation, place: PlaceOut | None, days: int, kept: list[FastKind]) -> FastsOut:
    now = datetime.now(ZoneInfo(loc.timezone))
    start = now.date()
    end = start + timedelta(days=days - 1)
    items = upcoming_fasts(start - timedelta(days=1), end, loc.latitude, loc.longitude, loc.timezone, FAST_KINDS)
    ongoing = next((item for item in items if item.date < start and item.parana
                    and item.parana.end and item.parana.end > now), None)
    return FastsOut(kept=kept, timezone=loc.timezone, place=place,
                    fasts=[_fast_out(item) for item in items if item.date >= start],
                    ongoing=_fast_out(ongoing) if ongoing else None)


@router.get("/fasts", response_model=FastsOut)
def get_fasts(
    days: int = Query(60, ge=1, le=120),
    user: User = Depends(require_consent),
) -> FastsOut:
    """Upcoming fasts (Ekadashi, Pradosh, Sankashti, Purnima) with home-city timings, plus the user's kept fasts."""
    loc, place = _location_for(user)
    return _schedule(loc, place, days, _kept_list(user))


@router.put("/fasts", response_model=FastsOut)
def set_fasts(
    body: FastsIn,
    days: int = Query(60, ge=1, le=120),
    user: User = Depends(require_consent),
    db: Session = Depends(get_db),
) -> FastsOut:
    """Save which fasts the user keeps (drives evening-before reminders)."""
    prefs = _ensure_prefs(user)
    kept = normalize_fast_kinds(body.fasts)
    prefs.fasts = ",".join(kept)
    db.commit()
    loc, place = _location_for(user)
    return _schedule(loc, place, days, kept)  # type: ignore[arg-type]
