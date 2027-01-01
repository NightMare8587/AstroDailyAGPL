"""The hard paywall for new accounts ("decision first"): who it applies to, and who is locked out right now.

Off unless HARD_PAYWALL_FROM is set. Then it applies only to accounts created at or after that moment; everyone older, and
anyone with a running subscription or trial, is never locked. Turning the switch off unlocks everybody at once.

Apps from before the paywall cannot show it, so a locked account is only refused content (``enforced``) once an app that
knows the decision screens has asked for them: that first request sets ``User.paywall_gated_at``. From then on every
client of that account is held to it, also an older app installed later."""
from datetime import datetime, timezone

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from ..auth.deps import _bearer
from ..auth.tokens import decode_access_token, decode_ask_token, decode_widget_token
from ..config import get_settings
from ..db import get_optional_db
from ..models import User, utcnow
from .service import aware, is_premium


def applies(user: User, now: datetime | None = None) -> bool:
    """True when this account belongs to the hard paywall, whether or not it has paid."""
    settings = get_settings()
    start = settings.hard_paywall_from
    if settings.open_start_from is not None:
        return False
    if start is None or user.created_at is None:
        return False
    start = aware(start).astimezone(timezone.utc)
    return (now or utcnow()) >= start and aware(user.created_at) >= start


def open_start(user: User) -> bool:
    start = get_settings().open_start_from
    return start is not None and user.created_at is not None and aware(user.created_at) >= aware(start)


def early_paywall(user: User) -> bool:
    return (open_start(user) and get_settings().early_paywall and user.paywall_seen_at is None
            and not is_premium(user))


def is_locked(user: User, now: datetime | None = None) -> bool:
    return applies(user, now) and not is_premium(user, now)


def enforced(user: User, now: datetime | None = None) -> bool:
    """Locked, and its app knows how to show that."""
    return user.paywall_gated_at is not None and is_locked(user, now)


def _user_id(token: str):
    try:
        return decode_access_token(token)
    except (jwt.PyJWTError, ValueError):
        pass
    for decode in (decode_widget_token, decode_ask_token):
        try:
            return decode(token)[0]
        except (jwt.PyJWTError, ValueError):
            pass
    return None


def gate(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
         db: Session | None = Depends(get_optional_db)) -> None:
    """Router dependency for everything a locked account may not use. It says nothing about who is signed in: a missing or
    bad token passes through, and the endpoint answers that itself. Works for the app's, the widget's and the quick-ask
    token."""
    settings = get_settings()
    if settings.open_start_from is not None or settings.hard_paywall_from is None or creds is None or db is None:
        return
    user_id = _user_id(creds.credentials)
    user = db.get(User, user_id) if user_id is not None else None
    if user is not None and enforced(user):
        raise HTTPException(status_code=402, detail="premium_required")
