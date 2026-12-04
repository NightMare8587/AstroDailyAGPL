"""The bell in the app: a short list of the messages sent to a person, so one the phone missed can still be read.

Written when a message was handed to the push service (at least one phone took it). Keeps the latest KEEP messages
and nothing older than KEEP_DAYS. The text is the lock-screen text: no birth details.
"""
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import InboxMessage, User, utcnow
from .sender import Push

KEEP = 50
KEEP_DAYS = 30


def record(db: Session, user: User, push: Push) -> None:
    """Add a sent message to the person's inbox and trim the old ones. The caller commits."""
    db.add(InboxMessage(user_id=user.id, title=push.title[:120], body=push.body[:500],
                        click_action=(push.data.get("click_action") or None), created_at=utcnow()))
    db.flush()
    cutoff = utcnow() - timedelta(days=KEEP_DAYS)
    keep_ids = select(InboxMessage.id).where(InboxMessage.user_id == user.id).order_by(
        InboxMessage.created_at.desc(), InboxMessage.id.desc()).limit(KEEP)
    db.execute(delete(InboxMessage).where(
        InboxMessage.user_id == user.id,
        (InboxMessage.id.not_in(keep_ids)) | (InboxMessage.created_at < cutoff)))
