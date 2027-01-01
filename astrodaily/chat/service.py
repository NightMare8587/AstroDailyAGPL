"""One chat turn: safety check, build the prompt from the engine's facts, ask the model, check the reply, store."""
import logging
import math
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from itertools import takewhile
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import ratelimit
from ..billing.service import aware, chat_limit, chat_topic_limit, is_premium
from ..config import get_settings
from ..horoscope.service import today_in
from ..models import BirthProfile, ChatConversation, ChatMessage, ChatUsage, DhruvFollowup, User, primary_profile, utcnow
from . import dhruv, followups
from .dhruv import KIND as DHRUV
from .context import build_context, day_location, has_usable_match, help_countries
from .llm import LlmClient, LlmError, LlmResult, Turn
from .prompt import HINDI_RETRY_NOTE, MONEY_NOTE, MONEY_RETRY_NOTE, RETRY_NOTE, SUMMARY_SYSTEM, system_prompt
from .question import big_money, context_options, money_reply_breaks, stiff_hindi, why_line
from .safety import FALLBACK_REPLY, breaks_tone_rules, crisis_reply, is_crisis

log = logging.getLogger("astrodaily.chat")
USAGE_WINDOW = timedelta(hours=24)
WAIT_EVERY_SECONDS = 10
PHOTO_MARKER = "[photo]"
# remaining_today where there is no daily limit. Every app version reads a number there, and shows it only when small
# (builds up to 16 show it always).
NO_DAILY_LIMIT = 999
LimitKind = Literal["first_day", "daily"]
_COMPATIBILITY = re.compile(
    r"(compatib|\bmatch(?:ing)?\b|kundli\s*milan|gun[a]?\s*milan|ashtakoot|soulmate|life\s*partner|"
    r"\bmarry\b|\bmarriage\b|\brishta\b|मिलान|मैच|कुंडली\s*मेल|गुण\s*मेल|जीवनसाथी|शादी|विवाह|रिश्ता)",
    re.IGNORECASE)


class DailyLimitReached(Exception):
    def __init__(self, allowance: "LocalAllowance | None" = None):
        self.allowance = allowance


@dataclass(frozen=True)
class LocalAllowance:
    kind: LimitKind
    cap: int
    start: datetime
    end: datetime

    def remaining(self, db: Session, user: User) -> int:
        used = db.scalar(select(func.count(ChatUsage.id)).where(
            ChatUsage.user_id == user.id, ChatUsage.created_at >= self.start, ChatUsage.created_at < self.end)) or 0
        return max(0, self.cap - used)

    def retry_after_seconds(self, now: datetime) -> int:
        return max(1, math.ceil((self.end - now).total_seconds()))


def local_allowance(user: User, now: datetime) -> LocalAllowance | None:
    settings = get_settings()
    if (settings.open_start_from is None or user.created_at is None
            or aware(user.created_at) < aware(settings.open_start_chat_from) or is_premium(user, now)):
        return None
    place = user.home_place or primary_profile(user)
    zone = ZoneInfo(place.timezone if place else "Asia/Kolkata")
    day = now.astimezone(zone).date()
    first = day == aware(user.created_at).astimezone(zone).date()
    start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    return LocalAllowance("first_day" if first else "daily", 3 if first else 1, start, end)


def messages_today(db: Session, user: User, now: datetime | None = None, topic: bool = False) -> int:
    """Messages sent in the last 24 hours: the main allowance, or (topic=True) the one for chats opened from a screen."""
    since = (now or datetime.now(timezone.utc)) - USAGE_WINDOW
    # Counted from a log that is not part of any chat, so clearing a chat does not give the messages back.
    return db.scalar(select(func.count(ChatUsage.id)).where(ChatUsage.user_id == user.id, ChatUsage.created_at >= since,
                                                              ChatUsage.topic == topic)) or 0


def _limit_for(user: User, topic: bool) -> int | None:
    return chat_topic_limit(user) if topic else chat_limit(user)


def usage_status(db: Session, user: User, conv: ChatConversation, *, screen: str | None = None
                 ) -> tuple[int, int | None, LimitKind | None]:
    now = utcnow()
    if allowance := local_allowance(user, now):
        remaining = allowance.remaining(db, user)
        return (remaining, None, None) if remaining else (0, allowance.retry_after_seconds(now), allowance.kind)
    topic = screen is not None or bool(conv.topic)
    cap = _limit_for(user, topic)
    if cap is None:
        return NO_DAILY_LIMIT, None, None
    remaining = max(0, cap - messages_today(db, user, topic=topic))
    return remaining, None if remaining else _rolling_retry(db, user, cap, topic), None


def retry_after_seconds(db: Session, user: User, conv: ChatConversation, *, screen: str | None = None) -> int:
    topic = screen is not None or bool(conv.topic)
    return _rolling_retry(db, user, _limit_for(user, topic), topic)


def _rolling_retry(db: Session, user: User, cap: int, topic: bool) -> int:
    """When rolling usage falls below the cap, even if a plan change put it over."""
    if cap <= 0:
        return int(USAGE_WINDOW.total_seconds())
    usage = db.scalar(select(ChatUsage.created_at).where(ChatUsage.user_id == user.id, ChatUsage.topic == topic)
                      .order_by(ChatUsage.created_at.desc()).offset(cap - 1).limit(1))
    if usage is None:
        return 1
    usage = usage if usage.tzinfo else usage.replace(tzinfo=timezone.utc)
    return max(1, math.ceil((usage + USAGE_WINDOW - datetime.now(timezone.utc)).total_seconds()))


def _title(text: str) -> str:
    t = " ".join(text.split())
    return t if len(t) <= 60 else t[:59].rstrip() + "…"


@dataclass
class _Prep:
    crisis: bool
    topic: bool
    system: str = ""
    turns: list[Turn] | None = None
    action: dict[str, str] | None = None
    # Follow-ups: the extra instruction, the person's local date, and what they wrote just before.
    note: str = ""
    today: date | None = None
    said: list[str] = field(default_factory=list)
    money: bool = False  # about a big money decision: the answer is checked before any of it is shown
    usage_at: datetime | None = None


@dataclass
class _Free:
    """The reply to a message Dhruv started: which one, and whether this turn is its free reply."""
    started: dhruv.Started | None = None
    claim: datetime | None = None
    stored: bool = False


@dataclass
class Reply:
    message: ChatMessage
    action: dict[str, str] | None = None
    followup: DhruvFollowup | None = None


@contextmanager
def _free_reply(db: Session, conv: ChatConversation, screen: str | None) -> Iterator[_Free]:
    """The first reply to a message Dhruv started does not use the allowance. A question about a screen is not a reply
    to it. When the turn fails, or the person leaves before it is stored, the free reply is given back."""
    free = _Free()
    if conv.kind == DHRUV and screen is None:
        free.started = dhruv.unanswered(db, conv)
        free.claim = dhruv.claim_free_reply(db, free.started)
    try:
        yield free
    finally:
        if free.claim is not None and not free.stored:
            dhruv.release_free_reply(db, free.started, free.claim)


def stored_text(text: str, has_image: bool) -> str:
    """What the chat history keeps: the typed text and, for a photo, only a '[photo]' marker (never the image)."""
    if not has_image:
        return text
    return f"{PHOTO_MARKER} {text}" if text else PHOTO_MARKER


def wants_compatibility(text: str) -> bool:
    return bool(_COMPATIBILITY.search(text))


def mentions_saved_person(user: User, profile: BirthProfile, said: list[str]) -> bool:
    words = " ".join(said).casefold()
    return any(len(label) > 2 and re.search(rf"(?<!\w){re.escape(label)}(?!\w)", words)
               for p in user.profiles if p.id != profile.id
               if (label := " ".join((p.label or "").split()).casefold()))


def _prepare(db: Session, user: User, conv: ChatConversation, text: str, lang: str, client: LlmClient | None,
             dhruv_client: bool, screen: str | None, *, image: bytes | None = None,
             image_mime: str | None = None, free: bool = False) -> _Prep:
    """The checks and the prompt, before anything is asked of the model. [text] is already the stored text."""
    s = get_settings()
    crisis = is_crisis(text)
    topic = screen is not None or bool(conv.topic)
    now = utcnow()
    # The daily cap protects cost; it must never stand between a person in distress and the helpline answer.
    usage_at = None
    if not crisis and is_premium(user, now):
        ratelimit.hit("dhruv_minute", str(user.id), s.chat_premium_per_minute, 60)
        ratelimit.hit("dhruv_hour", str(user.id), s.chat_premium_per_hour, 3600)
    if not crisis and not free:
        allowance = local_allowance(user, now)
        if allowance is not None:
            # Serialize metered sends across entry points until the turn commits its usage.
            if not dhruv.lock_account(db, user.id):
                raise LlmError("no account")
            now = utcnow()
            allowance = local_allowance(user, now)
        if allowance is not None:
            if allowance.remaining(db, user) == 0:
                raise DailyLimitReached(allowance)
            usage_at = now
        elif (cap := _limit_for(user, topic)) is not None and messages_today(db, user, topic=topic) >= cap:
            raise DailyLimitReached
    if crisis:
        return _Prep(True, topic, usage_at=now if local_allowance(user, now) else None)
    if client is None:
        raise LlmError("not configured")
    profile = db.get(BirthProfile, conv.profile_id) if conv.profile_id else None
    if profile is None:
        raise LlmError("no profile")
    messages = _unsummarised(conv)[-s.chat_history_messages:]
    # Gemini starts with a user turn. Keep Dhruv's opening in the prompt so "tell me more" still has context.
    opening = [m.text for m in takewhile(lambda m: m.role == "assistant", messages)]
    history = [Turn(m.role, m.text) for m in messages[len(opening):]]
    # Saved people's details leave the server only when the chat is about them.
    said = [text, screen or "", *(t.text for t in history)]
    include_matches = any(wants_compatibility(t) for t in said) or mentions_saved_person(user, profile, said)
    last = messages[-1] if messages and screen is None else None
    asked = (last.text, last.chips) if last is not None and last.notification_log_id is not None else None
    last_answer = messages[-1].text if messages and messages[-1].role == "assistant" else None
    previous = next((t.text for t in reversed(history) if t.role == "user"), None)
    money = big_money(text, [t.text for t in history if t.role == "user"])
    options = context_options(
        text, previous, last_answer,
        plain_turn=image is None and screen is None and not conv.topic and asked is None)
    facts = build_context(user, profile, include_matches=include_matches, **options) + why_line(text, last_answer)
    facts += MONEY_NOTE if money else ""
    system = system_prompt(lang, facts, conv.summary, screen if screen is not None else _topic(conv),
                           dhruv=dhruv_client or conv.kind == DHRUV, opening=opening, has_image=image is not None, asked=asked,
                           countries=help_countries(db, user))
    action = None
    if wants_compatibility(text) and not has_usable_match(user, profile):
        action = {"type": "open_match"}
    prep = _Prep(False, topic, system, history + [Turn("user", text, image=image, image_mime=image_mime)], action,
                 money=money, usage_at=usage_at)
    # Only in Dhruv's own chat: that is where he would ask. Not for someone who wants him to start nothing.
    prefs = user.notification_prefs
    if followups.enabled() and conv.kind == DHRUV and (prefs is None or prefs.dhruv_frequency != "off"):
        prep.today = today_in(day_location(user, profile).timezone)
        prep.note = followups.prompt_note(prep.today)
        prep.said = [t.text for t in history if t.role == "user"][-2:]
    return prep


def _unsummarised(conv: ChatConversation) -> list[ChatMessage]:
    through = conv.summarized_through
    return [m for m in conv.messages if through is None or m.id > through]


def _checked(client: LlmClient, prep: _Prep, result: LlmResult, lang: str) -> tuple[str, str, LlmResult]:
    """The checks on a finished answer: at most one more call, whatever is wrong with the first. A second answer that
    still breaks the tone rules becomes a fixed fallback. A money verdict or stiff Hindi alone never blocks an answer."""
    retried = not result.text  # nothing but the silent event line: ask once more, without that instruction
    if retried:
        result = client.generate(prep.system, prep.turns)
    note = None
    if not retried and prep.money and money_reply_breaks(result.text):
        note = MONEY_RETRY_NOTE
    elif not retried and lang == "hi" and stiff_hindi(result.text, prep.turns[-1].text):
        note = HINDI_RETRY_NOTE
    if breaks_tone_rules(result.text):
        if not retried:
            log.info("model reply broke tone rules; retrying once")
            result = client.generate(prep.system + RETRY_NOTE + (MONEY_RETRY_NOTE if prep.money else ""), prep.turns)
    elif note:
        try:
            again = client.generate(prep.system + note, prep.turns)
        except LlmError:
            again = None
        if again is not None and again.text and not breaks_tone_rules(again.text):
            result = again
    if breaks_tone_rules(result.text):
        return FALLBACK_REPLY[lang], "fallback", result
    return result.text, "model", result


def _without_marker(prep: _Prep, result: LlmResult) -> tuple[LlmResult, list[str]]:
    """The reply as the person may see it, and the event lines the model added."""
    if not prep.note:
        return result, []
    text, notes = followups.split_marker(result.text)
    return replace(result, text=text.strip()), notes


def _answer(client: LlmClient, prep: _Prep, lang: str) -> tuple[str, str, LlmResult, list[str]]:
    """A whole answer, checked, with the event lines the model added."""
    first, notes = _without_marker(prep, client.generate(prep.system + prep.note, prep.turns))
    return *_checked(client, prep, first, lang), notes


def _store(db: Session, conv: ChatConversation, text: str, lang: str, reply: str, source: str,
           result: LlmResult | None, prep: _Prep, free: _Free, notes: list[str] | None = None) -> Reply:
    now = datetime.now(timezone.utc)
    conv.messages.append(ChatMessage(role="user", text=text, lang=lang, source="user", created_at=now))
    if free.claim is None:
        db.add(ChatUsage(user_id=conv.user_id, created_at=prep.usage_at or now, topic=prep.topic))
    if conv.kind == DHRUV:
        dhruv.mark_seen(db, conv.user_id, now)
        # A send that found the free reply taken leaves it alone: the one that took it may still fail and give it back.
        if free.started is not None and (free.claim is not None or now > free.started.free_until):
            dhruv.mark_replied(db, free.started, text, now)
    msg = ChatMessage(role="assistant", text=reply, lang=lang, source=source, model=result.model if result else None,
                      tokens_in=result.tokens_in if result else None, tokens_out=result.tokens_out if result else None,
                      created_at=now + timedelta(microseconds=1))
    conv.messages.append(msg)
    if conv.title is None:
        conv.title = _title(text)
    conv.updated_at = now
    followup = None
    event = followups.find_event(notes, text, prep.said, reply, prep.today) if notes and source == "model" else None
    if event is not None:
        db.flush()
        followup = followups.offer(db, conv.user_id, conv.id, event, prep.today, now + timedelta(microseconds=1))
    db.commit()
    free.stored = True
    return Reply(msg, prep.action, followup)


def compact(db: Session, conv: ChatConversation, client: LlmClient | None) -> None:
    """When the history reaches its limit, fold the older messages into the conversation's short summary and keep only
    the latest few as they are. A failure here changes nothing: the prompt still only carries the latest messages."""
    s = get_settings()
    pending = _unsummarised(conv)
    if client is None or len(pending) < s.chat_history_messages:
        return
    old = pending[:-s.chat_compact_keep_messages] if s.chat_compact_keep_messages > 0 else pending
    if not old:
        return
    lines = ([f"EXISTING SUMMARY:\n{conv.summary}\n"] if conv.summary else []) + ["NEW MESSAGES:"]
    lines += [f"{'Person' if m.role == 'user' else 'Guide'}: {m.text}" for m in old]
    try:
        result = client.generate(SUMMARY_SYSTEM, [Turn("user", "\n".join(lines))])
    except LlmError:
        log.info("could not summarise the chat; keeping the latest messages only")
        return
    conv.summary, conv.summarized_through = result.text, old[-1].id
    db.commit()


def respond(db: Session, user: User, conv: ChatConversation, text: str, lang: str, client: LlmClient | None,
            *, dhruv_client: bool = False, screen: str | None = None, image: bytes | None = None,
            image_mime: str | None = None) -> Reply:
    """Store the user's message and the reply, and return it with what goes with it. Raises DailyLimitReached, or
    LlmError when the model is unavailable (in which case nothing is stored, so the person can simply try again)."""
    shown = stored_text(text, image is not None)
    with _free_reply(db, conv, screen) as free:
        prep = _prepare(db, user, conv, shown, lang, client, dhruv_client, screen, image=image, image_mime=image_mime,
                        free=free.claim is not None)
        if prep.crisis:
            out = _store(db, conv, shown, lang, crisis_reply(lang, help_countries(db, user)), "safety", None, prep, free)
        else:
            reply, source, result, notes = _answer(client, prep, lang)
            out = _store(db, conv, shown, lang, reply, source, result, prep, free, notes)
    compact(db, conv, client)
    return out


def respond_stream(db: Session, user: User, conv: ChatConversation, text: str, lang: str, client: LlmClient | None,
                   *, dhruv_client: bool = False, screen: str | None = None, image: bytes | None = None,
                   image_mime: str | None = None
                   ) -> Iterator[tuple[str, object]]:
    """The same turn as ``respond``, as events: ("delta", text) while the model writes, ("replace", text) if the tone
    check swaps the finished answer for another, then ("done", Reply). Nothing is stored unless it
    finishes. A big money question is shown only once checked: ("wait", "") events keep the connection open meanwhile."""
    shown = stored_text(text, image is not None)
    with _free_reply(db, conv, screen) as free:
        prep = _prepare(db, user, conv, shown, lang, client, dhruv_client, screen, image=image, image_mime=image_mime,
                        free=free.claim is not None)
        if prep.crisis:
            out = _store(db, conv, shown, lang, crisis_reply(lang, help_countries(db, user)), "safety", None, prep, free)
            yield "replace", out.message.text
        elif prep.money:
            # Two model calls can outlast what the app waits for (40 s for the headers, 30 s of silence).
            pool = ThreadPoolExecutor(max_workers=1)  # only the model is called there, never the database
            try:
                job = pool.submit(_answer, client, prep, lang)
                yield "wait", ""
                while not wait([job], timeout=WAIT_EVERY_SECONDS).done:
                    yield "wait", ""
                reply, source, result, notes = job.result()
            finally:
                pool.shutdown(wait=False)
            out = _store(db, conv, shown, lang, reply, source, result, prep, free, notes)
            yield "delta", reply
        else:
            result = None
            marker = followups.MarkerFilter() if prep.note else None
            for piece in client.stream(prep.system + prep.note, prep.turns):
                if isinstance(piece, LlmResult):
                    result = piece
                elif marker is None:
                    yield "delta", piece
                elif safe := marker.feed(piece):
                    yield "delta", safe
            if marker is not None and (rest := marker.finish()):
                yield "delta", rest
            first, notes = _without_marker(prep, result)
            reply, source, result = _checked(client, prep, first, lang)
            if reply != first.text:
                yield "replace", reply
            out = _store(db, conv, shown, lang, reply, source, result, prep, free, notes)
    yield "done", out
    compact(db, conv, client)


def _topic(conv: ChatConversation) -> str | None:
    if not conv.topic:
        return None
    return " - ".join(x for x in (conv.topic_label, conv.topic_note) if x)
