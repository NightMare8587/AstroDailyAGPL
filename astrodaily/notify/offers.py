"""Premium offers scheduled in the user's local time and limited across all campaigns."""
import logging
import uuid
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..billing import paywall
from ..billing.service import aware, is_premium
from ..chat.service import USAGE_WINDOW
from ..config import Settings, get_settings
from ..models import ChatUsage, DeviceToken, NotificationLog, NotificationPrefs, User, primary_profile, utcnow
from .dispatch import DHRUV_PREFIX, RunResult, claim
from .inbox import record as record_inbox
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")

ABANDON, QUOTA, TRIAL, WEEK = "offer_abandon", "offer_quota", "offer_trial", "offer_week"
KINDS = (ABANDON, QUOTA, TRIAL, WEEK)
WEEK_PREVIEW = "x:week"
SEVEN_DAYS = timedelta(days=7)
PAUSE = timedelta(days=30)
QUOTA_START, QUOTA_END = time(9), time(21)
BODIES = {
    ABANDON: ("Explore what’s included with AstroDaily Premium.",
              "देखें कि AstroDaily प्रीमियम में क्या मिलता है।"),
    QUOTA: ("With Premium, ask Dhruv as much as you like.",
            "प्रीमियम के साथ ध्रुव से जितना चाहें, उतना पूछें।"),
    TRIAL: ("See if a free trial of AstroDaily Premium is available to you.",
            "देखें कि क्या आप AstroDaily प्रीमियम मुफ़्त में आज़मा सकते हैं।"),
    WEEK: ("One day this week stands out for you. See which.",
           "इस हफ़्ते एक दिन आपके लिए ख़ास है। देखें कौन सा।"),
}

# For an account behind the hard paywall, the "saw Premium, did not buy" message is about what it asked.
WAITING = {
    "marriage": ("Your dates for the wedding are waiting.", "शादी के लिए आपकी तारीखें तैयार हैं।"),
    "job": ("Your dates for the job are waiting.", "नौकरी के लिए आपकी तारीखें तैयार हैं।"),
    "money": ("Your dates to buy or sign are waiting.", "खरीदने या सौदा करने की आपकी तारीखें तैयार हैं।"),
    "date": ("Your best dates are waiting.", "आपकी सबसे अच्छी तारीखें तैयार हैं।"),
    "single": ("Your good days are waiting.", "आपके अच्छे दिन तैयार हैं।"),
    "trouble": ("Your good days together are waiting.", "साथ के आपके अच्छे दिन तैयार हैं।"),
    "family": ("Your dates for home and family are waiting.", "घर-परिवार के लिए आपकी तारीखें तैयार हैं।"),
    "studies": ("Your dates for studies are waiting.", "पढ़ाई के लिए आपकी तारीखें तैयार हैं।"),
    "other": ("Your best dates are waiting.", "आपकी सबसे अच्छी तारीखें तैयार हैं।"),
}


def offers_enabled(user: User) -> bool:
    prefs = user.notification_prefs
    return prefs is None or prefs.offers_enabled


def lock_user(db: Session, user_id: uuid.UUID) -> User | None:
    # Serialize claims across kinds, including the Sunday preview. Lock just the user, not the joined home city.
    return db.scalar(select(User).where(User.id == user_id).with_for_update(of=User, key_share=True)
                     .execution_options(populate_existing=True))


def has_week_delivery(db: Session, user: User, day: date, kind: str) -> bool:
    return db.scalar(select(NotificationLog.id).where(
        NotificationLog.user_id == user.id, NotificationLog.local_date == day,
        NotificationLog.kind == kind, NotificationLog.status.in_(("sending", "sent")))) is not None


def _push(kind: str, user: User, trial_live: bool) -> Push:
    hi = user.language == "hi"
    body = BODIES[kind][hi]
    answer = user.decision_answer
    if kind == ABANDON and answer is not None and paywall.enforced(user):
        body = WAITING[answer.choice][hi]
    elif trial_live and kind != TRIAL and not user.subscriptions and get_settings().billing_provider != "razorpay":
        body += (" देखें कि क्या मुफ़्त ट्रायल उपलब्ध है।" if hi else " See if a free trial is available.")
    return Push("AstroDaily प्रीमियम" if hi else "AstroDaily Premium", body,
                {"type": kind, "campaign": kind, "click_action": "premium"})


def _due(local_now: datetime, day: date, at: time, max_late: timedelta) -> bool:
    target = datetime.combine(day, at, tzinfo=local_now.tzinfo)
    return local_now.date() == day and timedelta(0) <= local_now - target <= max_late


def _quota_due(db: Session, user: User, local_now: datetime, cap: int, max_late: timedelta) -> bool:
    if cap <= 0 or not QUOTA_START <= local_now.time() < QUOTA_END:
        return False
    now = local_now.astimezone(timezone.utc)
    # Include yesterday evening's resets so they can be delivered from 09:00 today.
    earliest = datetime.combine(local_now.date() - timedelta(days=1), QUOTA_END, local_now.tzinfo)
    since = earliest.astimezone(timezone.utc) - USAGE_WINDOW
    usage = [aware(stamp).astimezone(timezone.utc) for stamp in db.scalars(select(ChatUsage.created_at).where(
        ChatUsage.user_id == user.id, ChatUsage.topic.is_(False), ChatUsage.created_at.between(since, now))
        .order_by(ChatUsage.created_at))]
    if len(usage) - bisect_left(usage, now - USAGE_WINDOW) >= cap:
        return False  # the person has already used up the allowance again
    for stamp in usage:
        reset = stamp + USAGE_WINDOW
        if not earliest <= reset < now:
            continue
        # At this expiry, the window must cross from full to below the cap.
        end = bisect_left(usage, reset)
        before = end - bisect_left(usage, stamp)
        after = bisect_right(usage, reset) - bisect_right(usage, stamp)
        if not after < cap <= before:
            continue
        local_reset = reset.astimezone(local_now.tzinfo)
        day, at = local_reset.date(), local_reset.time()
        if at >= QUOTA_END:
            day += timedelta(days=1)
        if not QUOTA_START <= at < QUOTA_END:
            at = QUOTA_START
        if _due(local_now, day, at, max_late):
            return True
    return False


def _campaign(db: Session, user: User, local_now: datetime, settings: Settings,
              max_late: timedelta) -> str | None:
    day = local_now.date()
    if user.paywall_seen_at is not None:
        seen = aware(user.paywall_seen_at)
        followup_day = seen.astimezone(local_now.tzinfo).date() + timedelta(days=1)
        if _due(local_now, followup_day, time(19), max_late) and not any(
                aware(sub.created_at) >= seen for sub in user.subscriptions):
            return ABANDON
    if paywall.enforced(user):
        return None  # the other offers speak of screens a locked account does not have
    if settings.offer_trial_live and not user.subscriptions:
        day_three = aware(user.created_at).astimezone(local_now.tzinfo).date() + timedelta(days=3)
        if _due(local_now, day_three, time(11), max_late) and not db.scalar(select(NotificationLog.id).where(
                NotificationLog.user_id == user.id, NotificationLog.kind == TRIAL,
                NotificationLog.status.in_(("sending", "sent"))).limit(1)):
            return TRIAL
    if (day.weekday() == 6 and _due(local_now, day, time(18), max_late)
            and not has_week_delivery(db, user, day, WEEK_PREVIEW)
            and not has_week_delivery(db, user, day, DHRUV_PREFIX + WEEK_PREVIEW)):
        return WEEK
    if _quota_due(db, user, local_now, settings.chat_free_daily_message_limit, max_late):
        return QUOTA
    return None


def _can_send(db: Session, user: User, now: datetime, local_now: datetime) -> bool:
    if user.consented_at is None or not offers_enabled(user) or is_premium(user, now):
        return False
    if user.offers_paused_until is not None and aware(user.offers_paused_until) > now:
        return False
    day = local_now.date()
    rows = db.scalars(select(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.kind.in_(KINDS),
        NotificationLog.status.in_(("sending", "sent")),
        or_(NotificationLog.local_date == day, NotificationLog.updated_at > now - SEVEN_DAYS))).all()
    return len(rows) < 2 and not any(
        r.local_date == day or aware(r.updated_at).astimezone(local_now.tzinfo).date() == day for r in rows)


def _record_delivery(db: Session, user: User, row: NotificationLog, push: Push, now: datetime) -> None:
    record_inbox(db, user, push)
    if user.paywall_seen_at is not None and aware(user.paywall_seen_at) >= now:
        return
    prior = select(func.count()).select_from(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.kind.in_(KINDS),
        NotificationLog.status == "sent", NotificationLog.id != row.id)
    if user.paywall_seen_at is not None:
        prior = prior.where(NotificationLog.updated_at > user.paywall_seen_at)
    if user.offers_paused_until is not None:
        prior = prior.where(NotificationLog.updated_at >= user.offers_paused_until)
    if db.scalar(prior) >= 2:
        user.offers_paused_until = now + PAUSE


def run_offers_once(db: Session, sender: Sender, now: datetime | None = None,
                    max_late_minutes: int = 180, dry_run: bool = False, only: tuple = ()) -> RunResult:
    settings = get_settings()
    out = RunResult(sender=sender.name)
    if not settings.offers_live:
        return out
    now = aware(now).astimezone(timezone.utc) if now is not None else utcnow()
    max_late = timedelta(minutes=max_late_minutes)
    user_ids = db.scalars(select(User.id).outerjoin(NotificationPrefs).where(
        User.consented_at.is_not(None), or_(NotificationPrefs.offers_enabled.is_(True),
                                            NotificationPrefs.user_id.is_(None)),
        User.devices.any(DeviceToken.disabled_at.is_(None)), *only)).all()
    for user_id in user_ids:
        out.considered += 1
        try:
            user = db.get(User, user_id) if dry_run else lock_user(db, user_id)
            if user is None:
                out.skipped += 1
                continue
            profile = primary_profile(user)
            location = user.home_place or profile
            local_now = now.astimezone(ZoneInfo(location.timezone if location else "Asia/Kolkata"))
            devices = [d for d in user.devices if d.disabled_at is None]
            if not devices or not _can_send(db, user, now, local_now):
                out.skipped += 1
                continue
            kind = _campaign(db, user, local_now, settings, max_late)
            if kind is None:
                out.skipped += 1
                continue
            day = local_now.date()
            if dry_run:
                out.sent += 1
                continue
            if not claim(db, user, day, kind):
                out.skipped += 1
                continue
            row = db.scalar(select(NotificationLog).where(NotificationLog.user_id == user_id,
                                                          NotificationLog.local_date == day,
                                                          NotificationLog.kind == kind))
            row.updated_at = now
            push = _push(kind, user, settings.offer_trial_live)
            db.commit()  # the claim and its place in the cap are durable before anything is sent
            ok = False
            for device in devices:
                try:
                    outcome = sender.send(device.token, push)
                    if outcome == "dead_token":
                        device.disabled_at = utcnow()
                        out.devices_disabled += 1
                    ok |= outcome == "ok"
                except Exception as exc:  # one device must not stop delivery to the others
                    out.errors.append(type(exc).__name__)
                    log.exception("offer notification failed")
            user = lock_user(db, user_id)
            if ok and user is not None:
                _record_delivery(db, user, row, push, now)
            db.execute(update(NotificationLog).where(NotificationLog.id == row.id)
                       .values(status="sent" if ok else "failed", updated_at=now))
            db.commit()
            out.sent += ok
            out.failed += not ok
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.exception("offer notification could not be processed")
        finally:
            db.rollback()  # release the user lock on skipped offers and on errors
    return out
