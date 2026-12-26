"""Evening-before reminders for the fasts a user keeps (Ekadashi, Pradosh, Sankashti, Purnima).

Respects existing notification settings (NotificationPrefs.extras_enabled), user language,
and home city time zone. Never sends twice for one fast (and extras.moon_day skips the
same-day Ekadashi / Purnima notification when covered by fast reminders). Ekadashi reminders
include the next-day Parana window (Pratah Kaal, or Aparahna when Hari Vasara ends later).
"""
import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.fasts import FastDay, normalize_fast_kinds, upcoming_fasts
from ..models import NotificationPrefs, User, primary_profile
from .dispatch import RunResult, deliver_reminder, user_location
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")

KIND_PREFIX = "f:"  # f:ekadashi (10), d:f:ekadashi (12) — fits NotificationLog.kind String(16)
REMINDER_AT = time(19, 0)


def _fmt_time(dt: datetime, lang: str) -> str:
    if lang == "hi":
        return dt.strftime("%H:%M")
    s = dt.strftime("%I:%M %p").lstrip("0")
    return s.lower()


def fast_push(fast: FastDay, lang: str) -> Push:
    """Build the evening-before reminder push for one fast."""
    hi = lang == "hi"
    if fast.kind == "ekadashi":
        title = "कल एकादशी है" if hi else "Ekadashi tomorrow"
        if fast.parana is not None:
            start_s = _fmt_time(fast.parana.start, lang)
            if fast.parana.end is not None:
                end_s = _fmt_time(fast.parana.end, lang)
                body = (
                    f"{fast.name_hi}। अगले दिन पारण {start_s}–{end_s}।"
                    if hi
                    else f"{fast.name_en}. Parana next day {start_s}–{end_s}."
                )
            else:
                body = (
                    f"{fast.name_hi}। अगले दिन सूर्योदय ({start_s}) के बाद पारण।"
                    if hi
                    else f"{fast.name_en}. Parana next day after sunrise ({start_s})."
                )
        else:
            body = (
                f"{fast.name_hi}। पारण समय देखने के लिए टैप करें।"
                if hi
                else f"{fast.name_en}. Tap to see parana timing."
            )
        dhruv_body = (
            f"कल {fast.name_hi} है। यदि आप व्रत रखते हैं, तो पारण और समय के लिए फ़ास्ट हेल्पर देख सकते हैं।"
            if hi
            else f"Tomorrow is {fast.name_en}. You can check your parana window in the Fast Helper."
        )
    elif fast.kind == "pradosh":
        title = "कल प्रदोष व्रत है" if hi else "Pradosh tomorrow"
        if fast.pradosh_kaal is not None and fast.pradosh_kaal.end is not None:
            w = f"{_fmt_time(fast.pradosh_kaal.start, lang)}–{_fmt_time(fast.pradosh_kaal.end, lang)}"
            body = (
                f"{fast.name_hi}। प्रदोष काल {w}।"
                if hi
                else f"{fast.name_en}. Pradosh Kaal {w}."
            )
        else:
            body = f"{fast.name_hi}। समय देखने के लिए टैप करें।" if hi else f"{fast.name_en}. Tap to see Pradosh Kaal."
        dhruv_body = (
            f"कल {fast.name_hi} है। शाम के प्रदोष काल का समय ऐप में तैयार है।"
            if hi
            else f"Tomorrow is {fast.name_en}. Evening Pradosh Kaal timings for your city are ready."
        )
    elif fast.kind == "sankashti":
        title = "कल संकष्टी चतुर्थी है" if hi else "Sankashti Chaturthi tomorrow"
        if fast.moonrise is not None:
            mr = _fmt_time(fast.moonrise, lang)
            body = f"चंद्रोदय {mr}।" if hi else f"Moonrise at {mr}."
        else:
            body = "चंद्रोदय का समय देखने के लिए टैप करें।" if hi else "Tap to see moonrise timing."
        dhruv_body = (
            "कल संकष्टी चतुर्थी है। आपके शहर के चंद्रोदय का समय ऐप में है।"
            if hi
            else "Tomorrow is Sankashti Chaturthi. Moonrise timing for your city is ready in the app."
        )
    else:  # purnima
        title = "कल पूर्णिमा है" if hi else "Purnima tomorrow"
        if fast.moonrise is not None:
            mr = _fmt_time(fast.moonrise, lang)
            body = f"चंद्रोदय {mr}।" if hi else f"Moonrise at {mr}."
        else:
            body = "चंद्रोदय का समय देखने के लिए टैप करें।" if hi else "Tap to see moonrise timing."
        dhruv_body = (
            "कल पूर्णिमा है। आपके शहर के चंद्रोदय का समय ऐप में है।"
            if hi
            else "Tomorrow is Purnima. Moonrise timing for your city is ready in the app."
        )
    return Push(
        title,
        body,
        {"type": "fast", "fast": fast.kind, "date": fast.date.isoformat(), "click_action": "fasts"},
        dhruv_body=dhruv_body,
    )


def run_fasts_once(
    db: Session,
    sender: Sender,
    now: datetime | None = None,
    max_late_minutes: int = 180,
    dry_run: bool = False,
) -> RunResult:
    """Send evening-before fast reminders due now."""
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    users = db.scalars(
        select(User)
        .join(NotificationPrefs, NotificationPrefs.user_id == User.id)
        .where(
            NotificationPrefs.extras_enabled.is_(True),
            NotificationPrefs.fasts != "",
            User.consented_at.is_not(None),
        )
    ).all()
    max_late = timedelta(minutes=max_late_minutes)
    for user in users:
        out.considered += 1
        profile = primary_profile(user)
        devices = [d for d in user.devices if d.disabled_at is None]
        prefs = user.notification_prefs
        kept = normalize_fast_kinds(prefs.fasts if prefs else "")
        if profile is None or not devices or not kept:
            out.skipped += 1
            continue
        loc = user_location(user, profile)
        tz = ZoneInfo(loc.timezone)
        local_now = now.astimezone(tz)
        day = local_now.date()
        due = datetime.combine(day, REMINDER_AT, tzinfo=tz)
        is_due = timedelta(0) <= local_now - due <= max_late
        if not is_due:
            out.skipped += 1
            continue
        tomorrow = day + timedelta(days=1)
        try:
            fasts = upcoming_fasts(tomorrow, tomorrow, loc.latitude, loc.longitude, loc.timezone, kept)
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.exception("fast reminder calculation failed")
            continue
        if not fasts:
            out.skipped += 1
            continue
        lang = user.language if user.language in ("en", "hi") else "en"
        for fast in fasts:
            deliver_reminder(
                db,
                sender,
                out,
                user,
                profile,
                devices,
                f"{KIND_PREFIX}{fast.kind}",
                local_now,
                lambda f=fast: fast_push(f, lang),
                legacy_due=True,
                dhruv_due=True,
                dry_run=dry_run,
            )
    return out
