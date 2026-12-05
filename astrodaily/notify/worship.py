"""The weekday worship reminder: "Tuesday is Hanuman's day. A two-minute mantra and japa. Tap to begin."

Religious, so it is OFF until the person turns it on (``NotificationPrefs.worship_enabled``). It is its own message, sent
at 06:45 on the person's local time, and is not part of the "one extra a day" rule in ``extras``. The deity of each
weekday is the common traditional one; it is information, not advice, and families and regions differ.
"""
import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import NotificationLog, NotificationPrefs, User, primary_profile, utcnow
from .dispatch import RunResult, claim, user_location
from .inbox import record as record_inbox
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")

KIND = "worship"
SEND_AT = time(6, 45)

# Monday = 0 .. Sunday = 6 (Python's weekday): (day, deity) in English and Hindi.
WEEKDAY = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
}
DEITY = {
    "en": ["Shiva", "Hanuman", "Ganesha", "Vishnu", "Lakshmi", "Shani", "Surya"],
    "hi": ["शिव जी", "हनुमान जी", "गणेश जी", "विष्णु जी", "लक्ष्मी जी", "शनि देव", "सूर्य देव"],
}


def worship_push(weekday: int, lang: str) -> Push:
    day, deity = WEEKDAY[lang][weekday], DEITY[lang][weekday]
    if lang == "hi":
        title = f"{day} {deity} का दिन है"
        body = "आज के लिए दो मिनट का मंत्र और जप। शुरू करने के लिए टैप करें।"
    else:
        title = f"{day} is {deity}'s day"
        body = "A two-minute mantra and japa for today. Tap to begin."
    return Push(title=title, body=body, data={"type": "worship", "click_action": "worship"})


def run_worship_once(db: Session, sender: Sender, now: datetime | None = None, max_late_minutes: int = 180,
                     dry_run: bool = False) -> RunResult:
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    users = db.scalars(
        select(User).join(NotificationPrefs, NotificationPrefs.user_id == User.id)
        .where(NotificationPrefs.worship_enabled.is_(True), User.consented_at.is_not(None))
    ).all()
    for user in users:
        out.considered += 1
        profile = primary_profile(user)
        devices = [d for d in user.devices if d.disabled_at is None]
        if profile is None or not devices:
            out.skipped += 1
            continue
        tz = ZoneInfo(user_location(user, profile).timezone)
        local_now = now.astimezone(tz)
        day = local_now.date()
        due = datetime.combine(day, SEND_AT, tzinfo=tz)
        if not timedelta(0) <= local_now - due <= timedelta(minutes=max_late_minutes):
            out.skipped += 1
            continue
        if dry_run:
            already = db.scalar(select(NotificationLog.id).where(
                NotificationLog.user_id == user.id, NotificationLog.kind == KIND, NotificationLog.local_date == day))
            out.sent += already is None
            out.skipped += already is not None
            continue
        if not claim(db, user, day, KIND):
            out.skipped += 1
            continue
        db.commit()  # the claim is durable before anything is sent
        ok = False
        try:
            push = worship_push(day.weekday(), user.language if user.language in WEEKDAY else "en")
            outcomes = []
            for d in devices:
                oc = sender.send(d.token, push)
                outcomes.append(oc)
                if oc == "dead_token":
                    d.disabled_at = utcnow()
                    out.devices_disabled += 1
            ok = "ok" in outcomes
            if ok:
                record_inbox(db, user, push)
        except Exception as exc:  # one bad user must not stop the run
            out.errors.append(type(exc).__name__)
            log.exception("worship notification failed")
        row = db.scalar(select(NotificationLog).where(
            NotificationLog.user_id == user.id, NotificationLog.kind == KIND, NotificationLog.local_date == day))
        row.status = "sent" if ok else "failed"
        db.commit()
        out.sent += ok
        out.failed += not ok
    return out
