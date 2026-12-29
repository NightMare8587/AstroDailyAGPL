"""One delivery run: find users whose daily message is due now, send it, record that it was sent."""
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..billing import paywall
from ..billing.service import is_premium
from ..chat import dhruv
from ..config import get_settings
from ..content.apply import localize
from ..content.catalog import Catalog
from ..horoscope import service
from ..models import BirthProfile, ChatMessage, DeviceToken, NotificationLog, NotificationPrefs, User, primary_profile, utcnow
from .inbox import record as record_inbox
from .message import daily_push, planet_push
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")
KIND = "daily"
MAX_ATTEMPTS = 3
DHRUV_PREFIX = "d:"
DHRUV_START, DHRUV_END = time(7), time(21)
DHRUV_WORSHIP = DHRUV_PREFIX + "worship"


@dataclass
class RunResult:
    considered: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    devices_disabled: int = 0
    sender: str = ""
    errors: list[str] = field(default_factory=list)


def user_location(user: User, profile: BirthProfile) -> service.DayLocation:
    """Where the user is: their home city, else where they were born (same rule as the card API)."""
    p = user.home_place
    if p is not None:
        return service.DayLocation(p.latitude, p.longitude, p.timezone, p.name, "home")
    return service.DayLocation(profile.latitude, profile.longitude, profile.timezone, profile.place_name, "profile")


def due_local_date(user: User, prefs: NotificationPrefs, profile: BirthProfile, now: datetime,
                   max_late: timedelta, earliest: time | None = None) -> date | None:
    """The user's local date if their send time has passed within the allowed lateness, else None."""
    tz = ZoneInfo(user_location(user, profile).timezone)
    local_now = now.astimezone(tz)
    scheduled = max(prefs.daily_time, earliest) if earliest is not None else prefs.daily_time
    target = datetime.combine(local_now.date(), scheduled, tzinfo=tz)
    return local_now.date() if timedelta(0) <= local_now - target <= max_late else None


def claim(db: Session, user: User, day: date, kind: str = KIND) -> bool:
    """Take the right to send this user's message for this day. False if someone else already has it."""
    row = db.scalar(select(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.kind == kind, NotificationLog.local_date == day))
    if row is None:
        try:
            with db.begin_nested():
                db.add(NotificationLog(user_id=user.id, kind=kind, local_date=day, status="sending", attempts=1))
            return True
        except IntegrityError:
            return False
    if row.status == "failed" and row.attempts < MAX_ATTEMPTS:
        res = db.execute(update(NotificationLog).where(
            NotificationLog.id == row.id, NotificationLog.status == "failed", NotificationLog.attempts == row.attempts,
        ).values(status="sending", attempts=row.attempts + 1, updated_at=utcnow()))
        return res.rowcount == 1
    return False


def _reminder_log(db: Session, user: User, day: date, kind: str) -> NotificationLog | None:
    return db.scalar(select(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.kind == kind, NotificationLog.local_date == day))


def _has_dhruv_slot(db: Session, user: User, day: date, kind: str, row: NotificationLog | None) -> bool:
    if row is not None or kind == DHRUV_WORSHIP:
        return True
    # A claim already visible in chat counts even if FCM asks us to retry the delivery.
    count = db.scalar(select(func.count(NotificationLog.id)).where(
        NotificationLog.user_id == user.id, NotificationLog.local_date == day,
        NotificationLog.kind.startswith(DHRUV_PREFIX), NotificationLog.kind != DHRUV_WORSHIP))
    return count < 2


def _chat_push(db: Session, user: User, profile: BirthProfile, row: NotificationLog, push: Push,
               now: datetime) -> Push | None:
    if row.attempts == 1:
        if push.dhruv_body is None:
            raise ValueError(f"Missing Dhruv copy for reminder {row.kind}")
        conv = dhruv.ensure_conversation(db, user.id, profile)
        message = dhruv.append_message(db, conv, push.dhruv_body, user.language, "reminder", now, row.id)
        db.flush()
    else:
        message = db.scalar(select(ChatMessage).where(ChatMessage.notification_log_id == row.id))
        if message is None:  # conversation was deleted after the original attempt
            return None
    return Push(dhruv.TITLE, message.text, {
        **push.data, "dhruv": "1", "title": dhruv.TITLE, "body": message.text,
        "click_action": "dhruv", "conversation_id": str(message.conversation_id),
    }, data_only=True)


def deliver_reminder(db: Session, sender: Sender, out: RunResult, user: User, profile: BirthProfile,
                     devices: list[DeviceToken], kind: str, local_now: datetime, build: Callable[[], Push],
                     *, legacy_due: bool = True, dhruv_due: bool = True, dry_run: bool = False,
                     scheduled_day: date | None = None) -> None:
    """Claim legacy and Dhruv deliveries independently so retries and quiet hours stay per device."""
    if paywall.enforced(user):  # these messages open screens (and a chat) that a locked account cannot use
        out.skipped += 1
        return
    today = local_now.date()
    push = None
    results = []
    for opted_in, due in ((False, legacy_due), (True, dhruv_due)):
        targets = [device for device in devices if device.dhruv == opted_in and device.disabled_at is None]
        if not due or not targets:
            continue
        delivery_kind = DHRUV_PREFIX + kind if opted_in else kind
        day = scheduled_day or today
        if opted_in and (day != today or not DHRUV_START <= local_now.time() < DHRUV_END):
            continue
        if opted_in and not dry_run and not dhruv.lock_account(db, user.id):
            db.rollback()
            continue
        row = _reminder_log(db, user, day, delivery_kind)
        if opted_in and not _has_dhruv_slot(db, user, day, delivery_kind, row):
            if not dry_run:
                db.rollback()
            continue
        if dry_run:
            if row is None:
                results.append(True)
            continue
        if not claim(db, user, day, delivery_kind):
            db.rollback()
            continue
        try:
            row = _reminder_log(db, user, day, delivery_kind)
            if not opted_in:
                db.commit()  # preserve the legacy claim before building or sending
            if push is None:
                push = build()
            outbound = _chat_push(db, user, profile, row, push, local_now.astimezone(timezone.utc)) if opted_in else push
            if opted_in:
                db.commit()  # commit the message and its cap slot together before the push can open the chat
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.exception("reminder could not be built")
            db.rollback()
            if not opted_in and row is not None:
                row.status = "failed"
                db.commit()
            results.append(False)
            continue
        ok = False
        if outbound is not None:
            # Re-check registrations after committing. Tokens may move accounts or opt out during a run.
            registered = db.scalars(select(DeviceToken).where(
                DeviceToken.id.in_([device.id for device in targets]),
                DeviceToken.user_id == user.id, DeviceToken.disabled_at.is_(None), DeviceToken.dhruv == opted_in
            ).order_by(DeviceToken.created_at).execution_options(populate_existing=True)).all()
            for device in registered:
                try:
                    outcome = sender.send(device.token, outbound)
                    ok |= outcome == "ok"
                    if outcome == "dead_token":
                        device.disabled_at = utcnow()
                        out.devices_disabled += 1
                except Exception as exc:
                    out.errors.append(type(exc).__name__)
                    log.exception("reminder could not be sent to a device")
        if ok and not opted_in:
            record_inbox(db, user, outbound)
        row.status = "sent" if ok else "failed"
        db.commit()
        results.append(ok)
    out.sent += any(results)
    out.failed += bool(results) and not any(results)
    out.skipped += not results


def run_once(db: Session, sender: Sender, catalog: Catalog, now: datetime | None = None,
             max_late_minutes: int = 180, dry_run: bool = False) -> RunResult:
    """dry_run: work out and count what would be sent, writing nothing and sending nothing."""
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    users = db.scalars(
        select(User).join(NotificationPrefs, NotificationPrefs.user_id == User.id)
        .where(NotificationPrefs.daily_enabled.is_(True), User.consented_at.is_not(None))
    ).all()
    for user in users:
        out.considered += 1
        profile = primary_profile(user)
        devices = [d for d in user.devices if d.disabled_at is None]
        prefs = user.notification_prefs
        if profile is None or not devices or prefs is None:
            out.skipped += 1
            continue
        loc = user_location(user, profile)
        local_now = now.astimezone(ZoneInfo(loc.timezone))
        day = local_now.date()
        max_late = timedelta(minutes=max_late_minutes)

        def build() -> Push:
            core = service.personal_card_core(profile, day, loc.latitude, loc.longitude, loc.timezone)
            card, _ = localize(service.with_location(core, loc), catalog, user.language,
                               f"profile:{profile.id}:{day}")
            # With a birth time, the morning message is "see how <planet> affects you today" (it opens that planet's
            # card, which needs the birth time); without one, or if the card has no areas, the plain daily message.
            return (planet_push(card, user.language) if profile.birth_time is not None else None) or daily_push(
                card, user.language, with_window=is_premium(user) or not get_settings().daily_horoscope_requires_premium)

        deliver_reminder(db, sender, out, user, profile, devices, KIND, local_now, build,
                         legacy_due=due_local_date(user, prefs, profile, now, max_late) is not None,
                         dhruv_due=due_local_date(user, prefs, profile, now, max_late, DHRUV_START) is not None,
                         dry_run=dry_run)
    return out
