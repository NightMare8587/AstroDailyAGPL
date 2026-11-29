"""The Sounds library. A premium track's file address is only sent to accounts that may play it."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user
from ..billing.service import is_premium
from ..config import get_settings
from ..db import get_db
from ..models import SoundTrack, User

router = APIRouter(tags=["sounds"])


class Title(BaseModel):
    en: str
    hi: str


class TrackOut(BaseModel):
    id: int
    scene: Literal["sleep", "focus", "calm"]
    art: Literal["rain", "ocean", "forest", "fire", "nature"]
    title: Title
    premium: bool
    locked: bool
    url: str | None  # empty while locked
    credit: str | None


class SoundsOut(BaseModel):
    tracks: list[TrackOut]


@router.get("/v1/sounds", response_model=SoundsOut)
def sounds(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SoundsOut:
    paywall = get_settings().daily_horoscope_requires_premium and not is_premium(user)
    rows = db.scalars(select(SoundTrack).where(SoundTrack.status == "live").order_by(SoundTrack.scene, SoundTrack.sort, SoundTrack.id))
    out = []
    for r in rows:
        locked = r.premium and paywall
        out.append(TrackOut(id=r.id, scene=r.scene, art=r.art, title=Title(en=r.title_en, hi=r.title_hi), premium=r.premium,
                            locked=locked, url=None if locked else r.url, credit=r.credit))
    return SoundsOut(tracks=out)
