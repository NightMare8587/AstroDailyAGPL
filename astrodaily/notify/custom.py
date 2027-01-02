"""A one-off push message written by hand (title, body, where a tap should go), for testing and announcements.
Used by the ``send_push`` script and the protected ``/v1/admin/push`` endpoint."""
from dataclasses import dataclass, replace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .inbox import record as record_inbox
from .plan import PLAN_VERSION, claim_hand
from ..config import get_settings
from ..models import DeviceToken, User, utcnow
from .sender import Push, Sender

# Where a tap can take the app (the app opens that screen). Nothing else is accepted.
CLICK_ACTIONS = ("today", "chart", "ask", "sounds", "me", "premium", "sky", "calendar", "week", "worship")
PLANET_AREAS = ("career", "money", "relationships", "health", "mind")


def valid_click_action(action: str) -> bool:
    """A screen name, or "planet:<area>" for a planet story."""
    if action in CLICK_ACTIONS:
        return True
    return action.startswith("planet:") and action[7:] in PLANET_AREAS
TITLE_MAX = 100
BODY_MAX = 500


class CustomPushError(ValueError):
    """The request itself is wrong (a bad field or target), not a sending problem."""


@dataclass
class CustomResult:
    sender: str = ""
    devices: int = 0
    sent: int = 0
    dead: int = 0  # the push service said the token is gone; it is switched off
    failed: int = 0
    dry_run: bool = False


def send_custom(db: Session, sender: Sender, *, title: str, body: str, click_action: str | None = None,
                email: str | None = None, token: str | None = None, everyone: bool = False,
                dry_run: bool = False) -> CustomResult:
    title, body = (title or "").strip(), (body or "").strip()
    if not title or not body:
        raise CustomPushError("title and body are required")
    if len(title) > TITLE_MAX or len(body) > BODY_MAX:
        raise CustomPushError(f"title is at most {TITLE_MAX} characters and body at most {BODY_MAX}")
    if click_action is not None and not valid_click_action(click_action):
        raise CustomPushError("click_action must be one of: " + ", ".join(CLICK_ACTIONS) + ", planet:<" + "|".join(PLANET_AREAS) + ">")
    if sum(bool(x) for x in (email, token, everyone)) != 1:
        raise CustomPushError("choose exactly one target: email, token or everyone")

    if email:
        user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
        if user is None:
            raise CustomPushError("no account with that email")
        devices = [d for d in user.devices if d.disabled_at is None]
        tokens = [(d.token, d) for d in devices]
    elif token:
        found = db.scalar(select(DeviceToken).where(DeviceToken.token == token))
        tokens = [(token, found)]  # a token we do not know can still be tried
    else:
        devices = db.scalars(select(DeviceToken).where(DeviceToken.disabled_at.is_(None))).all()
        tokens = [(d.token, d) for d in devices]

    data = {"type": "custom"}
    if click_action:
        data["click_action"] = click_action
    push = Push(title=title, body=body, data=data)
    out = CustomResult(sender=sender.name, devices=len(tokens), dry_run=dry_run)
    if dry_run:
        return out
    reached: set = set()
    places: dict = {}  # plan accounts: the log row of the place this message takes, or None when none is free
    if get_settings().notify_plan_enabled:
        on_plan = {d.user_id for _, d in tokens if d is not None and d.plan >= PLAN_VERSION}
        for uid in on_plan:
            places[uid] = claim_hand(db, db.get(User, uid), utcnow())
        db.commit()
        tokens = [(tok, d) for tok, d in tokens if d is None or d.user_id not in places
                  or places[d.user_id] is not None and d.plan >= PLAN_VERSION]
        out.devices = len(tokens)
    push_for_plan = replace(push, ttl=3600)
    for tok, device in tokens:
        on_plan_phone = device is not None and places.get(device.user_id) is not None
        outcome = sender.send(tok, push_for_plan if on_plan_phone else push)
        if outcome == "ok":
            out.sent += 1
            if device is not None:
                reached.add(device.user_id)
        elif outcome == "dead_token":
            out.dead += 1
            if device is not None:
                device.disabled_at = utcnow()
        else:
            out.failed += 1
    for uid in reached:  # each person whose phone took it gets it in the bell, once
        user = db.get(User, uid)
        if user is not None:
            record_inbox(db, user, push)
    for uid, row in places.items():
        if row is not None:
            row.status = "sent" if uid in reached else "failed"
    db.commit()
    return out
