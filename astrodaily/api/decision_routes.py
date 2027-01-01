"""The first answer for a new account and the dates it unlocks.

Free open-start accounts see the first good date. In the legacy hard-paywall flow, free accounts see the words.
With Premium, ``when`` holds all the recommended dates, worked out with the muhurta rules from today on."""
import uuid
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..billing import paywall
from ..billing.service import aware, is_premium
from ..chat.context import help_countries
from ..chat.llm import GeminiClient, LlmClient
from ..chat.safety import crisis_reply, is_crisis
from ..config import get_settings
from ..calc import muhurta
from ..db import get_db
from ..horoscope import decision, service
from ..horoscope.decision_topics import Topic
from ..horoscope.decision_understand import MAX_TEXT, understand
from ..models import DecisionAnswer, User, utcnow
from ..ratelimit import client_ip, hit, limit
from .horoscope_routes import _compute, _first_profile
from .muhurta_routes import DayOut, ReasonOut, TaskId, _birth_nakshatra, _day_out, _where
from .profile_routes import _own_profile, require_consent

router = APIRouter(prefix="/v1/me/decision", tags=["decision"],
                   dependencies=[Depends(limit("me", "rate_limit_default_per_minute"))])

MAX_AHEAD = timedelta(days=730)
TOPIC_TIMEOUT = 8  # seconds: the person is waiting, and a general topic is a fine answer
# The JSON asked for is under 100 tokens. Gemini counts a model's thinking in the same allowance, so there is room for
# that too: a cut-off reply could not be read. Low temperature: this is sorting, not writing.
TOPIC_MAX_TOKENS, TOPIC_TEMPERATURE = 512, 0.1


def get_topic_client() -> LlmClient | None:
    """None when no API key is configured (every question is then a general one). Tests override this."""
    s = get_settings()
    if not s.gemini_api_key:
        return None
    return GeminiClient(s.gemini_api_key, s.gemini_model, TOPIC_MAX_TOKENS, TOPIC_TIMEOUT,
                        temperature=TOPIC_TEMPERATURE)


class UnderstandIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    lang: Literal["en", "hi"] = "en"


class UnderstandOut(BaseModel):
    kind: Literal["topic", "general", "crisis"]
    topic: Topic | None  # send it back with choice "other"; null for a crisis message
    line: str            # what Dhruv says back, or the crisis reply


class DecisionIn(BaseModel):
    choice: decision.Choice
    partner_profile_id: uuid.UUID | None = None  # marriage: a saved profile of the other person
    date: date_type | None = None                # date: the day asked about
    task: TaskId | None = None                   # date: what it is for
    topic: Topic | None = None                   # other: what the question was about (from /understand)


class GroupOut(BaseModel):
    task: TaskId
    days: list[DayOut]


class WhenOut(BaseModel):
    timezone: str
    day: DayOut | None = None  # choice "date": the day asked about, with its best times
    groups: list[GroupOut]     # up to 3 coming good days for each activity


class AnswerOut(BaseModel):
    choice: decision.Choice
    task: TaskId | None
    date: date_type | None
    question: ReasonOut
    messages: list[ReasonOut]
    when_line: ReasonOut
    when: WhenOut | None  # null while locked
    created_at: datetime
    more_dates: int = 0


class DecisionOut(BaseModel):
    locked: bool
    answer: AnswerOut | None


def _when(user: User, db: Session, row: DecisionAnswer) -> WhenOut:
    loc = _where(db, user, None)
    today = service.today_in(loc.timezone)
    where = (loc.latitude, loc.longitude, loc.timezone)
    if row.choice != "date":
        return WhenOut(timezone=loc.timezone, day=None, groups=[
            GroupOut(task=t, days=[_day_out(d) for d in _compute(decision.find_dates, t, today, *where)])
            for t in decision.DATE_TASKS[row.texts.get("topic", "general") if row.choice == "other" else row.choice]])
    nak = _birth_nakshatra(user, row.task)
    day = _compute(muhurta.evaluate_range, row.task, row.event_date, 1, *where, None, nak)[0]
    return WhenOut(timezone=loc.timezone, day=_day_out(day), groups=[
        GroupOut(task=row.task, days=[_day_out(d) for d in _better(row.task, day, today, where, nak)])])


def _better(task: str, day: muhurta.MuhurtaDay, today: date_type, where: tuple, nak: int | None,
            wanted: int = decision.WANTED) -> list[muhurta.MuhurtaDay]:
    if day.rating == "best":
        return []
    above = "good" if day.rating == "good" else "okay"  # a "better date" is always at least a good one
    return _compute(decision.find_dates, task, max(day.date, today), *where, nak, above, wanted, day.date)


def _out(user: User, db: Session, row: DecisionAnswer | None) -> DecisionOut:
    answer = None
    if row is not None:
        premium = is_premium(user)
        preview = paywall.open_start(user) and not premium
        when = _when(user, db, row) if premium or preview else None
        answer = AnswerOut(choice=row.choice, task=row.task, date=row.event_date, created_at=aware(row.created_at),
                           question=row.texts["question"], messages=row.texts["messages"],
                           when_line=row.texts["when_line"], when=when)
        if preview and when is not None:
            answer.more_dates = _first_good_date(when)
    return DecisionOut(locked=paywall.is_locked(user), answer=answer)


def _first_good_date(when: WhenOut) -> int:
    """Keep the earliest recommended day across activities, using activity order to break ties."""
    dates = [(day.date, group.task, day) for group in when.groups for day in group.days]
    if when.day is not None and when.day.rating in ("good", "best"):
        dates.insert(0, (when.day.date, None, when.day))
    when.day = None
    when.groups = []
    if dates:
        _, task, day = min(dates, key=lambda item: item[0])
        if task is None:
            when.day = day
        else:
            when.groups = [GroupOut(task=task, days=[day])]
    return max(0, len(dates) - 1)


def _saved(db: Session, user: User) -> DecisionAnswer | None:
    return db.scalar(select(DecisionAnswer).where(DecisionAnswer.user_id == user.id))


def _enter(user: User, db: Session) -> None:
    """Allow first answers for either cohort and record the legacy app's ability to show the lock."""
    if paywall.open_start(user):
        return
    if not paywall.applies(user):
        raise HTTPException(status_code=404, detail="Not found")
    if user.paywall_gated_at is None:
        user.paywall_gated_at = utcnow()
        db.commit()


@router.get("", response_model=DecisionOut, response_model_exclude_unset=True)
def my_decision(user: User = Depends(require_consent), db: Session = Depends(get_db)) -> DecisionOut:
    """The saved answer, if there is one, for either onboarding cohort."""
    _enter(user, db)
    return _out(user, db, _saved(db, user))


@router.post("/understand", response_model=UnderstandOut)
def understand_question(body: UnderstandIn, request: Request, user: User = Depends(require_consent),
                        db: Session = Depends(get_db),
                        client: LlmClient | None = Depends(get_topic_client)) -> UnderstandOut:
    """What a person's own question is about, to confirm before answering. The question is not stored or logged."""
    _enter(user, db)
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="text is required")
    # A crisis message always gets its reply: it costs no model call, so no limit or earlier answer stands in its way.
    if not is_crisis(text):
        if _saved(db, user) is not None:
            raise HTTPException(status_code=409, detail="Already answered.")
        settings = get_settings()
        hit("decision_understand", client_ip(request, settings), settings.rate_limit_chat_per_minute, 60.0)
        hit("decision_understand_account", str(user.id), settings.rate_limit_understand_per_account_hour, 3600.0)
    out = understand(text, body.lang, client)
    line = crisis_reply(body.lang, help_countries(db, user)) if out.kind == "crisis" else out.line
    return UnderstandOut(kind=out.kind, topic=out.topic, line=line)


@router.post("", response_model=DecisionOut, response_model_exclude_unset=True)
def ask_decision(body: DecisionIn, user: User = Depends(require_consent), db: Session = Depends(get_db)) -> DecisionOut:
    """Dhruv's free answer: once per account. Asking again, whatever the question, returns the first answer."""
    _enter(user, db)
    row = _saved(db, user)
    if row is not None:
        return _out(user, db, row)
    profile = _first_profile(user)
    partner = event = None
    if body.choice == "marriage":
        if body.partner_profile_id is None:
            raise HTTPException(status_code=422, detail="partner_profile_id is required")
        partner = _own_profile(db, user, body.partner_profile_id)
        if partner.id == profile.id:
            raise HTTPException(status_code=422, detail="Choose someone other than yourself.")
    if body.choice == "date":
        if body.date is None or body.task is None:
            raise HTTPException(status_code=422, detail="date and task are required")
        loc = _where(db, user, None)
        today = service.today_in(loc.timezone)
        if not today <= body.date <= today + MAX_AHEAD:
            raise HTTPException(status_code=422, detail="date must be from today to two years ahead")
        where = (loc.latitude, loc.longitude, loc.timezone)
        nak = _birth_nakshatra(user, body.task)
        day = _compute(muhurta.evaluate_range, body.task, body.date, 1, *where, None, nak)[0]
        event = decision.Event(body.task, day, bool(_better(body.task, day, today, where, nak, wanted=1)))
    try:
        texts = _compute(decision.compose, body.choice, user.first_name or profile.label, profile, utcnow(), partner, event, body.topic)
    except decision.MoonUnknown:
        raise HTTPException(status_code=409, detail="The birth details give no Moon sign.")
    row = DecisionAnswer(user_id=user.id, choice=body.choice, task=body.task if event else None,
                         event_date=body.date if event else None, texts=texts)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:  # asked twice at once: the first answer wins
        db.rollback()
        row = _saved(db, user)
        if row is None:
            raise
    return _out(user, db, row)
