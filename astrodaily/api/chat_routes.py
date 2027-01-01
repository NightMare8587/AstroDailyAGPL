"""AI chat with the guide. Personal data: consent required, owner only, deleted with the account."""
import base64
import binascii
import json
import uuid
from collections.abc import Generator, Iterator
from datetime import datetime
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, SkipValidation, StrictBool, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth.deps import get_ask_user, get_current_user
from ..auth.tokens import create_ask_token
from ..billing.service import is_premium
from ..chat import dhruv, service as chat
from ..chat.llm import GeminiClient, LlmClient, LlmError
from ..config import get_settings
from ..db import get_db
from ..horoscope.card import DISCLAIMER
from ..models import BirthProfile, ChatConversation, ChatMessage, ChatReport, User, primary_profile, utcnow
from ..ratelimit import limit
from .dhruv_routes import FollowupOut, followup_out
from .profile_routes import require_consent

Lang = Literal["en", "hi"]

chat_rate_limit = Depends(limit("chat", "rate_limit_chat_per_minute"))
router = APIRouter(prefix="/v1/chat", tags=["chat"], dependencies=[chat_rate_limit])
quick_ask_router = APIRouter(prefix="/v1", tags=["chat"])

NO_BIRTH_PROFILE = "Create a birth profile first (POST /v1/profiles)."
DAILY_LIMIT = "Daily message limit reached. Please come back tomorrow."
GUIDE_UNAVAILABLE = "Dhruv is unavailable right now. Please try again shortly."


def get_llm_client() -> LlmClient | None:
    """None when no API key is configured (the endpoint then answers 503). Tests override this."""
    s = get_settings()
    if not s.gemini_api_key:
        return None
    return GeminiClient(s.gemini_api_key, s.gemini_model, s.chat_max_output_tokens, s.chat_timeout_seconds)


TOPICS = ("planet", "today", "week", "worship", "chart", "period", "calendar", "moon", "datecheck", "match")


TopicLabel = Annotated[str, Field(max_length=80)]
TopicNote = Annotated[str, Field(max_length=600)]


class ScreenIn(BaseModel):
    topic: str | None = None  # opened from a screen: one of TOPICS
    topic_label: TopicLabel | None = None
    topic_note: TopicNote | None = None

    def check_topic(self) -> None:
        if self.topic is not None and self.topic not in TOPICS:
            raise HTTPException(status_code=422, detail="Unknown topic")

    def display_context(self) -> tuple[str | None, str | None]:
        return (" ".join((self.topic_label or "").split()) or None,
                " ".join((self.topic_note or "").split()) or None)


class ConversationIn(ScreenIn):
    profile_id: uuid.UUID | None = None  # default: your first profile


class ImageIn(BaseModel):
    data: str  # base64 JPEG or PNG; the real content (magic bytes) is checked, never the declared type
    mime_type: str | None = None


class MessageIn(BaseModel):
    text: str = ""
    lang: Lang | None = None  # default: your account language
    dhruv: StrictBool = False  # opt in to Dhruv's voice for a screen-specific conversation
    image: ImageIn | None = None  # one optional photo per message; never stored


class ConversationMessageIn(MessageIn):
    # Validate these only after establishing that the conversation belongs to the caller and is Dhruv's.
    topic: SkipValidation[str | None] = None
    topic_label: SkipValidation[TopicLabel | None] = None
    topic_note: SkipValidation[TopicNote | None] = None

    def screen_context(self, conv: ChatConversation) -> str | None:
        if conv.kind != dhruv.KIND:
            return None
        try:
            screen = ScreenIn(topic=self.topic, topic_label=self.topic_label, topic_note=self.topic_note)
        except ValidationError as exc:
            errors = [{**error, "loc": ("body", *error["loc"])} for error in exc.errors()]
            raise RequestValidationError(errors) from exc
        screen.check_topic()
        if screen.topic is None:
            return None
        return " - ".join(part for part in screen.display_context() if part)


class WelcomeIn(BaseModel):
    lang: Lang


class WelcomeOut(BaseModel):
    conversation_id: uuid.UUID
    message: str
    chips: list[str]
    created: bool


class MessageOut(BaseModel):
    id: int
    role: str
    text: str
    lang: str
    source: str
    created_at: datetime
    chips: list[str] | None = None  # one-tap answers, on messages Dhruv started


class ConversationOut(BaseModel):
    id: uuid.UUID
    profile_id: uuid.UUID | None
    title: str | None
    kind: str
    topic: str | None = None
    topic_label: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class ActionOut(BaseModel):
    type: str  # e.g. "open_match"; older app versions safely ignore the optional field


class ReplyOut(BaseModel):
    reply: MessageOut
    remaining_today: int
    disclaimer: dict[str, str]
    retry_after_seconds: int | None = None
    limit_kind: chat.LimitKind | None = None
    action: ActionOut | None = None
    followup: FollowupOut | None = None  # an event the person just mentioned: "Shall I ask how it went?"


class AskTokenOut(BaseModel):
    token: str
    expires_at: datetime


class QuickAskOut(BaseModel):
    reply: str
    remaining_today: int
    retry_after_seconds: int | None = None
    limit_kind: chat.LimitKind | None = None


def _conv_out(c: ChatConversation) -> ConversationOut:
    return ConversationOut(id=c.id, profile_id=c.profile_id, title=c.title, kind=c.kind, topic=c.topic,
                           topic_label=c.topic_label, created_at=c.created_at, updated_at=c.updated_at)


def _msg_out(m) -> MessageOut:
    return MessageOut(id=m.id, role=m.role, text=m.text, lang=m.lang, source=m.source, created_at=m.created_at,
                      chips=m.chips)


def _reply_out(db: Session, user: User, conv: ChatConversation, out: chat.Reply, screen: str | None) -> ReplyOut:
    remaining, retry, kind = chat.usage_status(db, user, conv, screen=screen)
    return ReplyOut(reply=_msg_out(out.message), remaining_today=remaining, disclaimer=dict(DISCLAIMER),
                    retry_after_seconds=retry, limit_kind=kind,
                    action=ActionOut(**out.action) if out.action else None,
                    followup=followup_out(out.followup) if out.followup else None)


def _daily_limit_response(db: Session, user: User, conv: ChatConversation, error: chat.DailyLimitReached,
                          *, screen: str | None = None) -> JSONResponse:
    allowance = error.allowance
    retry = (allowance.retry_after_seconds(utcnow()) if allowance
             else chat.retry_after_seconds(db, user, conv, screen=screen))
    content = {
        "detail": DAILY_LIMIT, "reason": "daily_limit", "premium": is_premium(user), "retry_after_seconds": retry,
    }
    if allowance:
        content["limit_kind"] = allowance.kind
    return JSONResponse(status_code=429, content=content, headers={"Retry-After": str(retry)})


def _own(db: Session, user: User, conv_id: uuid.UUID) -> ChatConversation:
    c = db.get(ChatConversation, conv_id)
    if c is None or c.user_id != user.id:  # someone else's conversation looks the same as a missing one
        raise HTTPException(status_code=404, detail="Conversation not found")
    return c


def _new_conversation(body: ConversationIn, user: User, db: Session) -> ChatConversation:
    if body.profile_id is None:
        profile = primary_profile(user)
        if profile is None:
            raise HTTPException(status_code=409, detail=NO_BIRTH_PROFILE)
    else:
        profile = db.get(BirthProfile, body.profile_id)
        if profile is None or profile.user_id != user.id:
            raise HTTPException(status_code=404, detail="Profile not found")
    body.check_topic()
    cap = get_settings().chat_max_conversations
    capped = (ChatConversation.user_id == user.id, ChatConversation.kind != dhruv.KIND)
    count = db.scalar(select(func.count(ChatConversation.id)).where(*capped)) or 0
    if count >= cap and body.topic is not None:  # screen chats are throwaway: make room by dropping the oldest of them
        old = db.scalars(select(ChatConversation).where(*capped, ChatConversation.topic.is_not(None))
                         .order_by(ChatConversation.updated_at).limit(count - cap + 1)).all()
        for o in old:
            db.delete(o)
        db.flush()
        count -= len(old)
    if count >= cap:
        raise HTTPException(status_code=409, detail="Too many conversations. Delete an old one first.")
    label, note = body.display_context()
    c = ChatConversation(user_id=user.id, profile_id=profile.id, topic=body.topic, topic_label=label,
                         topic_note=note, title=label if body.topic else None)
    db.add(c)
    return c


@router.post("/welcome", response_model=WelcomeOut)
def welcome(body: WelcomeIn, user: User = Depends(require_consent), db: Session = Depends(get_db)) -> WelcomeOut:
    if not dhruv.lock_account(db, user.id):
        raise HTTPException(status_code=404, detail="Account not found")
    profile = primary_profile(user)
    if profile is None:
        raise HTTPException(status_code=409, detail=NO_BIRTH_PROFILE)
    conv, message, chips, created = dhruv.welcome(db, user.id, profile, body.lang)
    db.commit()
    return WelcomeOut(conversation_id=conv.id, message=message.text, chips=chips, created=created)


@router.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(body: ConversationIn, user: User = Depends(require_consent),
                        db: Session = Depends(get_db)) -> ConversationOut:
    c = _new_conversation(body, user, db)
    db.commit()
    return _conv_out(c)


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(topics: bool = False, user: User = Depends(require_consent)) -> list[ConversationOut]:
    """The ongoing chats; chats opened from a screen are left out unless ?topics=true (older apps take the first one as theirs)."""
    visible = [c for c in user.conversations if topics or c.topic is None]
    # Older apps take the first ongoing chat without checking its kind.
    return [_conv_out(c) for c in sorted(visible, key=lambda c: c.kind == dhruv.KIND)]


@router.get("/conversations/{conv_id}", response_model=ConversationDetail)
def get_conversation(conv_id: uuid.UUID, user: User = Depends(require_consent),
                     db: Session = Depends(get_db)) -> ConversationDetail:
    c = _own(db, user, conv_id)
    return ConversationDetail(**_conv_out(c).model_dump(), messages=[_msg_out(m) for m in c.messages])


def _image_input(image: ImageIn | None) -> tuple[bytes | None, str | None]:
    """Check one attached photo by its actual content. Returns (bytes, mime) or (None, None). Never logs the bytes."""
    if image is None:
        return None, None
    try:
        raw = base64.b64decode(image.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Image data is not valid")
    if not raw:
        raise HTTPException(status_code=422, detail="Image is empty")
    if len(raw) > get_settings().chat_max_image_bytes:
        raise HTTPException(status_code=422, detail="Image is too large")
    if raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    else:
        raise HTTPException(status_code=422, detail="Only JPEG or PNG images are allowed")
    return raw, mime


def _message_input(body: MessageIn, user: User) -> tuple[str, str, bytes | None, str | None]:
    max_chars = get_settings().chat_max_message_chars
    text = body.text.strip()
    image, mime = _image_input(body.image)
    if not text and image is None:
        raise HTTPException(status_code=422, detail="Message is empty")
    if len(text) > max_chars:
        raise HTTPException(status_code=422, detail=f"Message is longer than {max_chars} characters")
    lang = body.lang or ("hi" if user.language == "hi" else "en")
    return text, lang, image, mime


@quick_ask_router.post("/me/ask-token", response_model=AskTokenOut,
                       dependencies=[Depends(limit("me", "rate_limit_default_per_minute"))])
def issue_ask_token(user: User = Depends(require_consent)) -> AskTokenOut:
    token, exp = create_ask_token(user.id)
    return AskTokenOut(token=token, expires_at=exp)


@quick_ask_router.post("/quick-ask", response_model=QuickAskOut, response_model_exclude_none=True,
                       dependencies=[chat_rate_limit])
def quick_ask(body: MessageIn, user: User = Depends(get_ask_user), db: Session = Depends(get_db),
              client: LlmClient | None = Depends(get_llm_client)) -> QuickAskOut | JSONResponse:
    require_consent(user)
    text, lang, image, image_mime = _message_input(body, user)
    conv = dhruv.conversation(db, user.id)
    if conv is None:
        conv = db.scalar(select(ChatConversation).where(
            ChatConversation.user_id == user.id, ChatConversation.topic.is_(None))
            .order_by(ChatConversation.updated_at.desc()).limit(1))
    if conv is None:
        conv = _new_conversation(ConversationIn(), user, db)
    elif conv.profile_id is None:
        profile = primary_profile(user)
        if profile is None:
            raise HTTPException(status_code=409, detail=NO_BIRTH_PROFILE)
        conv.profile_id = profile.id
    try:
        out = chat.respond(db, user, conv, text, lang, client, dhruv_client=body.dhruv,
                           image=image, image_mime=image_mime)
    except chat.DailyLimitReached as exc:
        return _daily_limit_response(db, user, conv, exc)
    except LlmError:
        raise HTTPException(status_code=503, detail=GUIDE_UNAVAILABLE)
    remaining, retry, kind = chat.usage_status(db, user, conv)
    return QuickAskOut(reply=out.message.text, remaining_today=remaining,
                       retry_after_seconds=retry if kind else None, limit_kind=kind)


@router.post("/conversations/{conv_id}/messages", response_model=ReplyOut, response_model_exclude_none=True)
def send_message(conv_id: uuid.UUID, body: ConversationMessageIn, user: User = Depends(require_consent),
                 db: Session = Depends(get_db), client: LlmClient | None = Depends(get_llm_client)) -> ReplyOut | JSONResponse:
    conv = _own(db, user, conv_id)
    text, lang, image, image_mime = _message_input(body, user)
    screen = body.screen_context(conv)
    try:
        out = chat.respond(db, user, conv, text, lang, client, dhruv_client=body.dhruv, screen=screen,
                           image=image, image_mime=image_mime)
    except chat.DailyLimitReached as exc:
        return _daily_limit_response(db, user, conv, exc, screen=screen)
    except LlmError:
        raise HTTPException(status_code=503, detail=GUIDE_UNAVAILABLE)
    return _reply_out(db, user, conv, out, screen)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class _TurnStream(StreamingResponse):
    """Ends the turn as soon as the response is over. When the app hangs up half way, nothing else would close it before
    the garbage collector does, and the turn would hold on to the free reply until then."""

    def __init__(self, frames: Iterator[str], turn: Generator) -> None:
        super().__init__(frames, media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        self._turn = turn

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self._turn.close)


@router.post("/conversations/{conv_id}/messages/stream")
def send_message_stream(conv_id: uuid.UUID, body: ConversationMessageIn, user: User = Depends(require_consent),
                        db: Session = Depends(get_db), client: LlmClient | None = Depends(get_llm_client)):
    """Same as POST .../messages, but the reply arrives as server-sent events while the model writes it:
    ``delta`` {text} (more text), ``replace`` {text} (the finished answer was swapped by the tone check or is a fixed
    safety answer), ``done`` {reply, remaining_today, disclaimer}, or ``error`` {status} if it breaks off (nothing is
    stored then). Problems found before the first word use the same status codes as the plain endpoint."""
    conv = _own(db, user, conv_id)
    text, lang, image, image_mime = _message_input(body, user)
    screen = body.screen_context(conv)
    events = chat.respond_stream(db, user, conv, text, lang, client, dhruv_client=body.dhruv, screen=screen,
                                 image=image, image_mime=image_mime)
    try:
        first = next(events)  # fails here, before any output, when the cap is reached or the model is unavailable
    except chat.DailyLimitReached as exc:
        return _daily_limit_response(db, user, conv, exc, screen=screen)
    except LlmError:
        raise HTTPException(status_code=503, detail=GUIDE_UNAVAILABLE)

    def frames():
        pending = first
        while True:
            kind, value = pending
            if kind == "wait":
                yield ": wait\n\n"  # a comment: the app reads only "event:" and "data:" lines
            elif kind == "done":
                yield _sse("done", _reply_out(db, user, conv, value, screen).model_dump(mode="json", exclude_none=True))
            else:
                yield _sse(kind, {"text": value})
            try:
                pending = next(events)
            except StopIteration:
                return
            except (LlmError, chat.DailyLimitReached):
                yield _sse("error", {"status": 503})
                return

    return _TurnStream(frames(), events)


ReportReason = Literal["inaccurate", "offensive", "harmful", "other"]


class ReportIn(BaseModel):
    reason: ReportReason
    note: str | None = Field(default=None, max_length=500)
    message_text: str = Field(min_length=1, max_length=4000)
    conversation_id: uuid.UUID | None = None


class ReportOut(BaseModel):
    id: int
    status: str = "received"


@quick_ask_router.post("/chat/reports", status_code=201, response_model=ReportOut,
                       dependencies=[Depends(limit("chat_report", "rate_limit_chat_per_minute"))])
def report_reply(body: ReportIn, user: User = Depends(require_consent),
                 db: Session = Depends(get_db)) -> ReportOut:
    """Store an in-app report on a Dhruv reply. Deleted when the account is deleted."""
    text = body.message_text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Message text is required")
    note = " ".join((body.note or "").split()) or None
    conv_id: uuid.UUID | None = None
    if body.conversation_id is not None:
        conv = db.get(ChatConversation, body.conversation_id)
        if conv is not None and conv.user_id == user.id:
            conv_id = conv.id
    report = ChatReport(
        user_id=user.id,
        conversation_id=conv_id,
        reason=body.reason,
        note=note,
        message_text=text,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return ReportOut(id=report.id)


@router.delete("/conversations/{conv_id}", status_code=204)
def delete_conversation(conv_id: uuid.UUID, user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)) -> None:
    db.delete(_own(db, user, conv_id))
    db.commit()
