"""Dhruv's conversation and templated introduction."""
import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..calc import moonsign, names, zodiac
from ..models import BirthProfile, ChatConversation, ChatMessage, User, utcnow

KIND = "dhruv"
TITLE = "Dhruv"
WELCOME = "welcome"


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
                   now: datetime, notification_log_id: int | None = None) -> ChatMessage:
    message = ChatMessage(conversation=conv, role="assistant", text=body, lang=lang, source=source,
                          created_at=now, notification_log_id=notification_log_id)
    db.add(message)
    conv.updated_at = now
    return message


def welcome_copy(profile: BirthProfile, lang: str) -> tuple[str, list[str]]:
    moon_sign, birth_star = profile.moon_sign, None
    if profile.birth_time is not None:
        moon = moonsign.moon_at_birth(profile.birth_date, profile.birth_time, profile.timezone,
                                     profile.utc_offset_minutes)
        moon_sign, birth_star = moon.sign, moon.nakshatra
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
