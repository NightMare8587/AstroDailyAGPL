"""Dhruv's conversation, his templated introduction, and what the person did with the messages he started."""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..calc import moonsign, names, zodiac
from ..models import BirthProfile, ChatConversation, ChatMessage, NotificationLog, User, utcnow

log = logging.getLogger("astrodaily.chat")

KIND = "dhruv"
TITLE = "Dhruv"
WELCOME = "welcome"
LOG_PREFIX = "d:"  # notification_log kinds of the messages Dhruv started
FREE_REPLY_FOR = timedelta(hours=48)
CLAIM_LIFE = timedelta(minutes=5)  # a claimed free reply that was never finished (a crash) can be claimed again


def lock_account(db: Session, user_id: uuid.UUID) -> bool:
    """Serialize first messages and reminder claims for this account."""
    if db.get_bind().dialect.name == "sqlite":
        # SQLite has no row locks. Take its write lock before reading the conversation or daily claims.
        result = db.execute(update(User).where(User.id == user_id).values(id=User.id))
        return result.rowcount == 1
    return db.scalar(select(User.id).where(User.id == user_id).with_for_update(key_share=True)) is not None


def conversation(db: Session, user_id: uuid.UUID) -> ChatConversation | None:
    return db.scalar(select(ChatConversation).where(
        ChatConversation.user_id == user_id, ChatConversation.kind == KIND))


def ensure_conversation(db: Session, user_id: uuid.UUID, profile: BirthProfile) -> ChatConversation:
    """Called with the account locked."""
    conv = conversation(db, user_id)
    if conv is None:
        conv = ChatConversation(user_id=user_id, profile_id=profile.id, kind=KIND, title=TITLE)
        db.add(conv)
    elif conv.profile_id is None:
        conv.profile_id = profile.id
    return conv


def append_message(db: Session, conv: ChatConversation, body: str, lang: str, source: str,
                   now: datetime, notification_log_id: int | None = None,
                   chips: list[str] | None = None) -> ChatMessage:
    message = ChatMessage(conversation=conv, role="assistant", text=body, lang=lang, source=source,
                          created_at=now, notification_log_id=notification_log_id, chips=chips)
    db.add(message)
    conv.updated_at = now
    return message


def mark_seen(db: Session, user_id: uuid.UUID, now: datetime) -> None:
    """The person opened Dhruv or wrote to him: everything he sent so far counts as seen. The caller commits."""
    db.execute(update(NotificationLog).where(
        NotificationLog.user_id == user_id, NotificationLog.kind.startswith(LOG_PREFIX), NotificationLog.seen_at.is_(None))
        .values(seen_at=now, updated_at=NotificationLog.updated_at).execution_options(synchronize_session=False))


@dataclass(frozen=True)
class Started:
    """The newest message Dhruv started in a conversation, while nobody has answered it."""
    log_id: int
    chips: list[str] | None
    free_until: datetime


def unanswered(db: Session, conv: ChatConversation) -> Started | None:
    row = db.execute(select(ChatMessage.notification_log_id, ChatMessage.chips, ChatMessage.created_at,
                            NotificationLog.replied_at)
                     .join(NotificationLog, NotificationLog.id == ChatMessage.notification_log_id)
                     .where(ChatMessage.conversation_id == conv.id)
                     .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(1)).first()
    if row is None or row.replied_at is not None:
        return None
    sent = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=utcnow().tzinfo)
    return Started(row.notification_log_id, row.chips, sent + FREE_REPLY_FOR)


def claim_free_reply(db: Session, started: Started | None) -> datetime | None:
    """Take the one free reply of this message, before the model is asked: of two sends at the same moment only one gets
    it. Returns the claim, to give back with ``release_free_reply`` when no reply came of it."""
    now = utcnow()
    if started is None or now > started.free_until:
        return None
    took = db.execute(update(NotificationLog).where(
        NotificationLog.id == started.log_id, NotificationLog.replied_at.is_(None),
        or_(NotificationLog.free_reply_at.is_(None), NotificationLog.free_reply_at < now - CLAIM_LIFE))
        .values(free_reply_at=now, updated_at=NotificationLog.updated_at).execution_options(synchronize_session=False))
    db.commit()
    return now if took.rowcount == 1 else None


def release_free_reply(db: Session, started: Started, claim: datetime) -> None:
    try:
        db.rollback()
        db.execute(update(NotificationLog).where(
            NotificationLog.id == started.log_id, NotificationLog.free_reply_at == claim, NotificationLog.replied_at.is_(None))
            .values(free_reply_at=None, updated_at=NotificationLog.updated_at).execution_options(synchronize_session=False))
        db.commit()
    except Exception as exc:  # the claim runs out by itself after CLAIM_LIFE
        log.warning("free reply not given back: %s", type(exc).__name__)


def mark_replied(db: Session, started: Started, text: str, now: datetime) -> None:
    """The caller commits."""
    chip = " ".join(text.split()).casefold() in {c.casefold() for c in started.chips or ()}
    db.execute(update(NotificationLog).where(NotificationLog.id == started.log_id, NotificationLog.replied_at.is_(None))
               .values(replied_at=now, chip_reply=chip, updated_at=NotificationLog.updated_at)
               .execution_options(synchronize_session=False))


def welcome_copy(profile: BirthProfile, lang: str) -> tuple[str, list[str]]:
    moon_sign, birth_star = profile.moon_sign, None
    if profile.birth_time is not None:
        moon = moonsign.moon_at_birth(profile.birth_date, profile.birth_time, profile.timezone,
                                     profile.utc_offset_minutes)
        moon_sign, birth_star = moon.sign, moon.nakshatra if profile.exact else None
    i = int(lang == "hi")
    sign = zodiac.SIGNS[moon_sign - 1][i] if moon_sign else None
    star = names.NAKSHATRA[birth_star - 1][i] if birth_star else None
    if lang == "hi":
        intro = "नमस्ते! मैं ध्रुव हूँ, आपका एआई ज्योतिषी।"
        fact = f"आपकी चंद्र राशि {sign} है।" if sign else ""
        chips = [
            f"मेरी {sign} चंद्र राशि का क्या मतलब है?" if sign else "मेरी कुंडली से क्या पता चलता है?",
            f"मेरा {star} नक्षत्र क्या बताता है?" if star else "मेरी चंद्र राशि मेरी भावनाओं से कैसे जुड़ी है?",
            "मेरी कुंडली के हिसाब से आज किस बात पर ध्यान दूँ?",
        ]
        offer = "चलिए, आपकी कुंडली को साथ समझते हैं।"
    else:
        intro = "Hi! I’m Dhruv, your AI astrologer."
        fact = f"Your Moon is in {sign}." if sign else ""
        chips = [
            f"What does my {sign} Moon mean?" if sign else "What can I learn from my chart?",
            f"What does my {star} birth star mean?" if star else "How does my Moon sign relate to my feelings?",
            "What stands out for me today in my chart?",
        ]
        offer = "We can explore your chart together, one question at a time."
    return " ".join(filter(None, (intro, fact, offer))), chips


def welcome(db: Session, user_id: uuid.UUID, profile: BirthProfile,
            lang: str) -> tuple[ChatConversation, ChatMessage, list[str], bool]:
    conv = ensure_conversation(db, user_id, profile)
    existing = db.scalar(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.source == WELCOME)) if conv.id else None
    body, chips = welcome_copy(conv.profile or profile, existing.lang if existing else lang)
    if existing is not None:
        return conv, existing, chips, False
    return conv, append_message(db, conv, body, lang, WELCOME, utcnow()), chips, True
