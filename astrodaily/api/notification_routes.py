"""Push notification settings and device registration."""
import uuid
from datetime import datetime, time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user
from ..calc.fasts import normalize_fast_kinds
from ..config import get_settings
from ..db import get_db
from ..models import DeviceToken, InboxMessage, NotificationLog, NotificationPrefs, User, utcnow
from ..notify import plan
from ..ratelimit import limit
from .profile_routes import require_consent

MAX_DEVICES = 10

router = APIRouter(prefix="/v1/me", tags=["notifications"],
                   dependencies=[Depends(limit("me", "rate_limit_default_per_minute"))])


class DeviceIn(BaseModel):
    token: str = Field(min_length=20, max_length=4096, description="The FCM registration token")
    platform: Literal["android", "ios", "web"]
    dhruv: StrictBool = False
    plan: int = Field(default=0, ge=0, le=100, description="1: this app can open everything the daily plan sends")


class DeviceOut(BaseModel):
    id: uuid.UUID
    platform: str
    created_at: datetime
    last_seen_at: datetime
    active: bool


class PrefsIn(BaseModel):
    daily_enabled: bool | None = None
    daily_time: time | None = Field(default=None, description="Local time at your city, HH:MM")
    transit_enabled: bool | None = Field(default=None, description="Alerts when a planet changes sign or turns retrograde")
    extras_enabled: bool | None = Field(default=None, description="Birthday, Moon days, week preview, evening and bedtime tips: at most one a day")
    worship_enabled: bool | None = Field(default=None, description="The weekday worship reminder (off until turned on)")
    offers_enabled: bool | None = None
    dhruv_frequency: Literal["daily", "important", "off"] | None = Field(
        default=None, description="How often Dhruv may start a chat")
    push_level: Literal["all", "fewer", "off"] | None = Field(
        default=None, description="The daily plan: all, fewer (2 a day) or off")


class PrefsOut(BaseModel):
    daily_enabled: bool
    daily_time: time
    transit_enabled: bool
    extras_enabled: bool
    worship_enabled: bool
    offers_enabled: bool
    dhruv_frequency: str = "daily"
    fasts: list[str] = []
    language: str
    devices: list[DeviceOut]
    # Messages need a birth profile (the card is personal) and at least one active device.
    ready_to_send: bool
    plan: bool = False  # the server's daily plan is on
    push_level: str | None = None  # all | fewer | off; null while someone is still on Dhruv's "important only"
    notified_today: list[str] = []  # the features already notified today (the app's bubble leaves them out)


class ActivityIn(BaseModel):
    opened: StrictBool = False
    features: list[str] = Field(default_factory=list, max_length=40)


class TappedIn(BaseModel):
    opened: StrictBool = False  # the screen the message named was reached


def _device_out(d: DeviceToken) -> DeviceOut:
    return DeviceOut(id=d.id, platform=d.platform, created_at=d.created_at, last_seen_at=d.last_seen_at,
                     active=d.disabled_at is None)


def _ensure_prefs(user: User) -> NotificationPrefs:
    """The user's settings row, created with the defaults (everything on, 07:30) the first time it is needed."""
    p = user.notification_prefs
    if p is None:
        p = NotificationPrefs(user_id=user.id, daily_enabled=True, transit_enabled=True, extras_enabled=True,
                              worship_enabled=False, daily_time=time(7, 30))
        user.notification_prefs = p
    return p


def _prefs_out(user: User, db: Session | None = None) -> PrefsOut:
    p = user.notification_prefs
    enabled = p.daily_enabled if p else True  # no row yet: the defaults
    transit = p.transit_enabled if p else True
    extras = p.extras_enabled if p else True
    worship = p.worship_enabled if p else False
    return PrefsOut(
        daily_enabled=enabled, daily_time=p.daily_time if p else time(7, 30),
        transit_enabled=transit, extras_enabled=extras, worship_enabled=worship, language=user.language,
        offers_enabled=p.offers_enabled if p else True,
        dhruv_frequency=p.dhruv_frequency if p else "daily",
        fasts=normalize_fast_kinds(p.fasts if p else ""),
        plan=get_settings().notify_plan_enabled,
        push_level=plan.chosen_level(p),
        notified_today=plan.notified_today(db, user, utcnow())
        if db is not None and get_settings().notify_plan_enabled else [],
        devices=[_device_out(d) for d in user.devices],
        ready_to_send=bool((enabled or transit or extras or worship) and user.profiles and any(d.disabled_at is None for d in user.devices)),
    )


@router.get("/notifications", response_model=PrefsOut)
def get_notifications(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PrefsOut:
    return _prefs_out(user, db)


@router.put("/notifications", response_model=PrefsOut)
def set_notifications(body: PrefsIn, user: User = Depends(require_consent),
                      db: Session = Depends(get_db)) -> PrefsOut:
    """Turn each kind of message on or off and choose the daily time. Everything is on by default."""
    p = _ensure_prefs(user)
    if body.daily_enabled is not None:
        p.daily_enabled = body.daily_enabled
    if body.transit_enabled is not None:
        p.transit_enabled = body.transit_enabled
    if body.extras_enabled is not None:
        p.extras_enabled = body.extras_enabled
    if body.worship_enabled is not None:
        p.worship_enabled = body.worship_enabled
    if body.offers_enabled is not None:
        p.offers_enabled = body.offers_enabled
    if body.dhruv_frequency is not None:
        p.dhruv_frequency = body.dhruv_frequency
    if body.push_level is not None:
        p.push_level = body.push_level
        # the same wish for the messages from before the plan, should it be switched off
        p.dhruv_frequency = "off" if body.push_level == "off" else "daily"
    if body.daily_time is not None:
        p.daily_time = body.daily_time.replace(second=0, microsecond=0, tzinfo=None)
    db.commit()
    return _prefs_out(user, db)


@router.post("/app-activity", status_code=204)
def app_activity(body: ActivityIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """The app was opened, or features in it were. Times and feature names only, used to pick what is sent."""
    now = utcnow()
    if body.opened:
        plan.record_open(user, now)
    plan.record_features(db, user, body.features, now)
    try:
        db.commit()
    except IntegrityError:  # two reports of the same new feature at once: the other one saved it
        db.rollback()


@router.post("/notifications/{log_id}/tapped", status_code=204)
def notification_tapped(log_id: int, body: TappedIn, user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)) -> None:
    row = db.get(NotificationLog, log_id)
    if row is None or row.user_id != user.id or not row.kind.startswith(plan.PREFIX):
        raise HTTPException(status_code=404, detail="Notification not found")
    now = utcnow()
    row.tapped_at = row.tapped_at or now
    if body.opened:
        row.opened_at = row.opened_at or now
        feature = plan.feature_of(row.template)
        if feature:
            plan.record_features(db, user, [feature], now)
    db.commit()


@router.post("/paywall-seen", status_code=204)
def mark_paywall_seen(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    now = utcnow()
    db.execute(update(User).where(User.id == user.id,
                                  (User.paywall_seen_at.is_(None) | (User.paywall_seen_at < now)))
               .values(paywall_seen_at=now).execution_options(synchronize_session=False))
    db.commit()


@router.post("/devices", response_model=DeviceOut, status_code=201)
def register_device(body: DeviceIn, user: User = Depends(require_consent),
                    db: Session = Depends(get_db)) -> DeviceOut:
    """Register (or refresh) this device's push token. A token that was on another account moves to this one,
    since a token belongs to the phone, not the person."""
    existing = db.scalar(select(DeviceToken).where(DeviceToken.token == body.token))
    if existing is None and len(user.devices) >= MAX_DEVICES:
        raise HTTPException(status_code=409, detail=f"At most {MAX_DEVICES} devices per account")
    if existing is None:
        existing = DeviceToken(user_id=user.id, token=body.token, platform=body.platform)
        db.add(existing)
    else:
        existing.user_id = user.id
        existing.platform = body.platform
        existing.disabled_at = None
        existing.last_seen_at = utcnow()
    existing.dhruv = body.dhruv
    existing.plan = body.plan
    _ensure_prefs(user)  # a phone that can receive messages has settings, on by default, that the person can change
    db.commit()
    return _device_out(existing)


@router.delete("/devices/{device_id}", status_code=204)
def remove_device(device_id: uuid.UUID, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)) -> None:
    d = db.get(DeviceToken, device_id)
    if d is None or d.user_id != user.id:  # someone else's device looks the same as a missing one
        raise HTTPException(status_code=404, detail="Device not found")
    db.delete(d)
    db.commit()


# ---------------------------------------------------------------- the bell

class InboxItemOut(BaseModel):
    id: int
    title: str
    body: str
    click_action: str | None
    created_at: datetime
    read: bool


class InboxOut(BaseModel):
    unread: int
    items: list[InboxItemOut]


@router.get("/inbox", response_model=InboxOut)
def get_inbox(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> InboxOut:
    """The latest messages sent to this account (newest first), and how many are still unread."""
    rows = db.scalars(select(InboxMessage).where(InboxMessage.user_id == user.id).order_by(
        InboxMessage.created_at.desc(), InboxMessage.id.desc()).limit(50)).all()
    unread = db.scalar(select(func.count()).select_from(InboxMessage).where(
        InboxMessage.user_id == user.id, InboxMessage.read_at.is_(None))) or 0
    return InboxOut(unread=unread, items=[InboxItemOut(
        id=r.id, title=r.title, body=r.body, click_action=r.click_action, created_at=r.created_at,
        read=r.read_at is not None) for r in rows])


@router.post("/inbox/read", status_code=204)
def mark_inbox_read(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """Mark everything read (the bell's dot goes away)."""
    db.execute(update(InboxMessage).where(InboxMessage.user_id == user.id, InboxMessage.read_at.is_(None))
               .values(read_at=utcnow()))
    db.commit()
