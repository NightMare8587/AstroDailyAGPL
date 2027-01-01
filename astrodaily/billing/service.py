"""Who is premium, and recording a purchase."""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Subscription, User
from .display_price import DisplayPrice
from .verify import PurchaseInfo, utc_now


def aware(moment: datetime) -> datetime:
    """SQLite hands back dates without a zone; everything here is UTC."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def current(user: User, now: datetime | None = None) -> Subscription | None:
    """The subscription that gives access right now: not revoked, not expired; the one that lasts longest."""
    now = now or utc_now()
    live = [s for s in user.subscriptions if s.revoked_at is None and aware(s.expires_at) > now]
    return max(live, key=lambda s: aware(s.expires_at), default=None)


def listed_until(user: User, now: datetime | None = None) -> datetime | None:
    """Free Premium from PREMIUM_EMAILS: the last moment of it (FOREVER without a date), None if not listed or over. Not a
    purchase: nothing about money may rest on it."""
    until = get_settings().premium_until.get(user.email.lower()) if user.email_verified else None
    return until if until is not None and (now or utc_now()) <= until else None


def is_premium(user: User | None, now: datetime | None = None) -> bool:
    return user is not None and (current(user, now) is not None or listed_until(user, now) is not None)


def chat_limit(user: User) -> int:
    """User messages allowed per rolling 24 hours: more for paying users."""
    s = get_settings()
    return s.chat_daily_message_limit if is_premium(user) else s.chat_free_daily_message_limit


def chat_topic_limit(user: User) -> int:
    """Messages allowed per rolling 24 hours in chats opened from a screen: a separate allowance."""
    s = get_settings()
    return s.chat_topic_message_limit if is_premium(user) else s.chat_free_topic_message_limit


class TokenBelongsToSomeoneElse(Exception):
    pass


def record_purchase(db: Session, user: User, info: PurchaseInfo, token: str, source: str,
                    shown_price: DisplayPrice | None = None) -> Subscription:
    """Save a verified purchase. The same token again just refreshes it; a token already used by another account is refused."""
    row = db.scalar(select(Subscription).where(Subscription.purchase_token == token))
    if row is not None and row.user_id != user.id:
        raise TokenBelongsToSomeoneElse
    if row is None:
        row = Subscription(user_id=user.id, product_id=info.product_id, source=source, purchase_token=token,
                           expires_at=info.expires_at, auto_renewing=info.auto_renewing, trial=info.trial,
                           renewal_price=shown_price)
        db.add(row)
    else:
        if shown_price is not None or row.product_id != info.product_id:
            row.renewal_price = shown_price
        row.product_id = info.product_id
        row.expires_at, row.auto_renewing, row.trial = info.expires_at, info.auto_renewing, info.trial
    db.commit()
    db.refresh(user)
    return row


def refresh(db: Session, sub: Subscription, info: PurchaseInfo, revoked: bool = False) -> Subscription:
    """What the store says now about a purchase we already know: renewal moves the expiry on, cancelling stops
    auto-renewal, a refund ends access at once."""
    sub.expires_at, sub.auto_renewing, sub.trial = info.expires_at, info.auto_renewing, info.trial
    if revoked or info.revoked:
        sub.revoked_at = sub.revoked_at or utc_now()
    db.commit()
    return sub
