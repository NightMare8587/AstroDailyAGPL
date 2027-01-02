"""The two messages of an event the person asked Dhruv to follow: good luck that morning, "how did it go?" afterwards.

Only for people who said yes in the chat, and only on phones that show Dhruv. The notification never says what the event
is: lock screens are public. The real text is the chat message.
"""
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..chat import followups
from ..models import DhruvFollowup, User, primary_profile
from .dhruv_texts import Line
from .dispatch import RunResult, deliver_reminder, user_location
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")
BODY = {"en": "Dhruv has a question for you", "hi": "ध्रुव आपसे कुछ पूछना चाहता है"}


def followup_push(send: followups.Send, lang: str) -> Push:
    kind = "followup_ask" if send.kind.startswith(followups.ASK) else "followup_luck"
    return Push("Dhruv", BODY.get(lang, BODY["en"]), {"type": "followup"}, dhruv=Line(kind, {"label": send.followup.label}),
                private=True)


def run_followups_once(db: Session, sender: Sender, now: datetime | None = None, max_late_minutes: int = 180,
                       dry_run: bool = False, only: tuple = (), ttl: int | None = None) -> RunResult:
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    if not dry_run:
        followups.purge(db, now)
    if not followups.enabled():
        return out
    late = timedelta(minutes=max_late_minutes)
    users = db.scalars(select(User).where(User.consented_at.is_not(None), User.id.in_(
        select(DhruvFollowup.user_id).where(DhruvFollowup.status == followups.ACCEPTED,
                                            DhruvFollowup.event_date <= (now + timedelta(days=1)).date())), *only)).all()
    for user in users:
        out.considered += 1
        try:
            profile = primary_profile(user)
            devices = [d for d in user.devices if d.disabled_at is None and d.dhruv]
            if profile is None or not devices:
                out.skipped += 1
                continue
            tz = ZoneInfo(user_location(user, profile).timezone)
            local_now = now.astimezone(tz)
            rows = db.scalars(select(DhruvFollowup).where(
                DhruvFollowup.user_id == user.id, DhruvFollowup.status == followups.ACCEPTED)
                .order_by(DhruvFollowup.created_at)).all()
            due = [s for f in rows for s in followups.sends_on(f, local_now.date(), tz)
                   if timedelta(0) <= local_now - s.at <= late and not followups.already_told(db, f, tz)]
            if not due:
                out.skipped += 1
            # Built now: the row can be gone by the time a later message of this run is sent.
            for kind, push in [(s.kind, replace(followup_push(s, user.language), ttl=ttl)) for s in due]:
                deliver_reminder(db, sender, out, user, profile, devices, kind, local_now, lambda: push,
                                 legacy_due=False, dry_run=dry_run)
        except Exception as exc:  # one person must not stop the run
            db.rollback()
            out.errors.append(type(exc).__name__)
            log.exception("follow-up could not be sent")
    return out

