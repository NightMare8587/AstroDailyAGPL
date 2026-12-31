"""What Dhruv may follow up on, and the app's note that his message was opened. Personal data: owner only."""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user
from ..chat import dhruv, followups
from ..chat.context import day_location
from ..db import get_db
from ..horoscope.service import today_in
from ..models import DhruvFollowup, User, primary_profile, utcnow
from ..ratelimit import limit
from .profile_routes import require_consent

router = APIRouter(prefix="/v1/me/dhruv", tags=["dhruv"],
                   dependencies=[Depends(limit("me", "rate_limit_default_per_minute"))])


class FollowupOut(BaseModel):
    id: uuid.UUID
    label: str
    kind: str
    date: date


class FollowupItem(FollowupOut):
    status: Literal["offered", "accepted"]


class FollowupsOut(BaseModel):
    items: list[FollowupItem]


def followup_out(f: DhruvFollowup) -> FollowupOut:
    return FollowupOut(id=f.id, label=f.label, kind=f.kind, date=f.event_date)


def _item(f: DhruvFollowup) -> FollowupItem:
    return FollowupItem(**followup_out(f).model_dump(), status=f.status)


def _today(user: User) -> date:
    profile = primary_profile(user)
    return today_in(day_location(user, profile).timezone if profile else "Asia/Kolkata")


def _own(db: Session, user: User, followup_id: uuid.UUID) -> DhruvFollowup:
    f = db.get(DhruvFollowup, followup_id, populate_existing=True)
    if f is None or f.user_id != user.id:  # someone else's looks the same as a missing one
        raise HTTPException(status_code=404, detail="Follow-up not found")
    return f


@router.get("/followups", response_model=FollowupsOut)
def list_followups(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> FollowupsOut:
    """The events Dhruv follows (accepted), and the offers still waiting for an answer; soonest first."""
    today, on = _today(user), followups.enabled()
    rows = db.scalars(select(DhruvFollowup).where(DhruvFollowup.user_id == user.id)
                      .order_by(DhruvFollowup.event_date, DhruvFollowup.created_at)).all()
    return FollowupsOut(items=[_item(f) for f in rows if f.status == followups.ACCEPTED
                               or (on and followups.is_open_offer(f, today))])


@router.post("/followups/{followup_id}/accept", response_model=FollowupItem)
def accept_followup(followup_id: uuid.UUID, user: User = Depends(require_consent),
                    db: Session = Depends(get_db)) -> FollowupItem:
    """Yes, ask me how it went. Saying yes twice changes nothing."""
    dhruv.lock_account(db, user.id)  # two answers at once must not both take the last place
    f = _own(db, user, followup_id)
    if f.status != followups.ACCEPTED:
        today = _today(user)
        if not followups.enabled() or not followups.is_open_offer(f, today):
            raise HTTPException(status_code=404, detail="Follow-up not found")
        if followups.accepted_count(db, user.id, today) >= followups.MAX_ACCEPTED:
            raise HTTPException(status_code=409, detail=f"At most {followups.MAX_ACCEPTED} follow-ups at a time. Remove one first.")
        f.status = followups.ACCEPTED
    out = _item(f)
    db.commit()
    return out


@router.delete("/followups/{followup_id}", status_code=204)
def delete_followup(followup_id: uuid.UUID, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)) -> None:
    """No, or not any more: the event is forgotten."""
    db.delete(_own(db, user, followup_id))
    db.commit()


@router.post("/seen", status_code=204)
def seen(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """Dhruv's message or tab was opened. From the first call on, messages that go unanswered make him quieter."""
    now = utcnow()
    db.execute(update(User).where(User.id == user.id).values(dhruv_seen_at=now)
               .execution_options(synchronize_session=False))
    dhruv.mark_seen(db, user.id, now)
    db.commit()
