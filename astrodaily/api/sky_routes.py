"""The sky ahead, for the Sky page: what happens in the coming weeks and what it means for the signed-in person."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User, primary_profile
from ..ratelimit import limit
from ..sky import events, meaning
from .profile_routes import profile_moon, require_consent

router = APIRouter(prefix="/v1/me/sky", tags=["sky"], dependencies=[Depends(limit("sky", "rate_limit_default_per_minute"))])


class Text(BaseModel):
    en: str
    hi: str


class SkyEventOut(BaseModel):
    id: str
    kind: str  # ingress | retrograde | direct | new_moon | full_moon
    planet: str | None  # Sun, Mars ... ; empty for a new or full moon
    when: datetime  # UTC
    sign: int  # the sign it is in after the event, 1..12
    sign_name: Text
    house: int | None  # counted from the person's Moon sign; empty without a birth profile
    title: Text
    meaning: Text | None


class SkyEventsOut(BaseModel):
    moon_sign: int | None
    events: list[SkyEventOut]


@router.get("/events", response_model=SkyEventsOut)
def sky_events(days: int = Query(60, ge=1, le=120), user: User = Depends(require_consent),
               db: Session = Depends(get_db)) -> SkyEventsOut:
    profile = primary_profile(user)
    moon_sign = profile_moon(profile)[0] if profile is not None else None
    out = []
    for e in events.upcoming(datetime.now(timezone.utc), days):
        out.append(SkyEventOut(
            id=e.id, kind=e.kind, planet=e.planet, when=e.when, sign=e.sign, sign_name=Text(**meaning.sign_name(e.sign)),
            house=meaning.house_of(e, moon_sign), title=Text(**meaning.title(e)),
            meaning=Text(**m) if (m := meaning.meaning(e, moon_sign)) else None))
    return SkyEventsOut(moon_sign=moon_sign, events=out)
