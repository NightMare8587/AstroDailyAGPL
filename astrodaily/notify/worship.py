"""The weekday worship reminder: "Tuesday is Hanuman's day. A two-minute mantra and japa. Tap to begin."

Religious, so it is OFF until the person turns it on (``NotificationPrefs.worship_enabled``). It is its own message, sent
at 06:45 on the person's local time, and is not part of the "one extra a day" rule in ``extras``. The deity of each
weekday is the common traditional one; it is information, not advice, and families and regions differ.
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import NotificationPrefs, User, primary_profile
from .dispatch import DHRUV_START, RunResult, deliver_reminder, user_location
from .sender import Push, Sender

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
        note = f"आज {day} है, परंपरा में {deity} का दिन। आपकी पूजा का समय याद दिलाने आया हूँ।"
    else:
        title = f"{day} is {deity}'s day"
        body = "A two-minute mantra and japa for today. Tap to begin."
        note = f"It’s {day}, traditionally {deity}’s day. I’m here with the worship reminder you asked for."
    return Push(title=title, body=body, data={"type": "worship", "click_action": "worship"}, dhruv_body=note)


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
        dhruv_due = datetime.combine(day, DHRUV_START, tzinfo=tz)
        max_late = timedelta(minutes=max_late_minutes)
        deliver_reminder(db, sender, out, user, profile, devices, KIND, local_now,
                         lambda: worship_push(day.weekday(), user.language if user.language in WEEKDAY else "en"),
                         legacy_due=timedelta(0) <= local_now - due <= max_late,
                         dhruv_due=timedelta(0) <= local_now - dhruv_due <= max_late, dry_run=dry_run)
    return out
