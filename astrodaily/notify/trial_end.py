"""A service reminder for a Google Play trial that is about to renew."""
import logging
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..billing.display_price import DisplayPrice, checked_price, formatted_price
from ..billing.google_play import GoogleVerifier
from ..billing.service import aware
from ..billing.verify import InvalidPurchase
from ..config import get_settings
from ..models import DeviceToken, NotificationLog, Subscription, User, primary_profile, utcnow
from .dispatch import RunResult
from .inbox import record as record_inbox
from .plan import PLAN_VERSION, PREFIX, claim, time_to_live
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")
KIND = "trial_end"
DAY_START, DAY_END = time(10), time(20)


def _due(expires_at: datetime, local_now: datetime) -> bool:
    end_day = aware(expires_at).astimezone(local_now.tzinfo).date()
    return (DAY_START <= local_now.time() <= DAY_END
            and end_day == local_now.date() + timedelta(days=1))


def _push(user: User, plan: str, shown_price: DisplayPrice | None) -> Push:
    price = formatted_price(shown_price) if shown_price else None
    if user.language == "hi":
        title = "आपका प्रीमियम कल जारी रहेगा"
        period = "महीने" if plan == "monthly" else "साल"
        body = (f"{price} प्रति {period}। आज का आपका सबसे अच्छा समय तैयार है।" if price
                else "आपका प्लान कल शुरू होगा।")
    else:
        title = "Your Premium continues tomorrow"
        period = "month" if plan == "monthly" else "year"
        body = f"{price} a {period}. Your best time today is ready." if price else "Your plan starts tomorrow."
    return Push(title, body, {"type": KIND, "click_action": "today"})


def _eligible():
    return (Subscription.source == "google", Subscription.trial.is_(True), Subscription.auto_renewing.is_(True),
            Subscription.revoked_at.is_(None), Subscription.trial_end_reminder_claimed_at.is_(None))


def _claim(db: Session, sub_id: int, now: datetime) -> bool:
    result = db.execute(update(Subscription).where(Subscription.id == sub_id, *_eligible()).values(
        trial_end_reminder_claimed_at=now, updated_at=Subscription.updated_at))
    db.commit()  # never retry an ambiguous push attempt
    return result.rowcount == 1


def on_plan(devices: list[DeviceToken]) -> bool:
    return get_settings().notify_plan_enabled and any(d.plan >= PLAN_VERSION for d in devices)


def _deliver(db: Session, sender: Sender, out: RunResult, user: User, devices: list[DeviceToken], push: Push,
             sent_at: datetime) -> None:
    ok = False
    for device in devices:
        try:
            outcome = sender.send(device.token, push)
            if outcome == "dead_token":
                device.disabled_at = utcnow()
                out.devices_disabled += 1
            ok |= outcome == "ok"
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.warning("trial reminder push failed: %s", type(exc).__name__)
    if ok and db.get(User, user.id) is not None:
        record_inbox(db, user, push)
        if on_plan(devices):  # it is one of the day's six
            zone = ZoneInfo((user.home_place or primary_profile(user)).timezone) if (
                user.home_place or primary_profile(user)) else ZoneInfo("Asia/Kolkata")
            claim(db, user, sent_at.astimezone(zone).date(), PREFIX + "trial", "trial", sent_at)
            db.execute(update(NotificationLog).where(
                NotificationLog.user_id == user.id, NotificationLog.kind == PREFIX + "trial",
                NotificationLog.status == "sending").values(status="sent"))
    db.commit()
    out.sent += ok
    out.failed += not ok


def run_trial_end_once(db: Session, sender: Sender, now: datetime | None = None, dry_run: bool = False) -> RunResult:
    out = RunResult(sender=sender.name)
    if get_settings().open_start_from is None:
        return out
    started = aware(now).astimezone(timezone.utc) if now is not None else utcnow()
    ids = db.scalars(select(Subscription.id).where(
        *_eligible(), Subscription.expires_at.between(started, started + timedelta(days=2)))).all()
    verifier = GoogleVerifier()
    for sub_id in ids:
        out.considered += 1
        try:
            sub = db.get(Subscription, sub_id)
            if sub is None:
                out.skipped += 1
                continue
            user = db.get(User, sub.user_id)
            devices = [device for device in user.devices if device.disabled_at is None] if user else []
            if not devices:
                out.skipped += 1
                continue
            place = user.home_place or primary_profile(user)
            zone = ZoneInfo(place.timezone if place else "Asia/Kolkata")
            check_at = started if now is not None else utcnow()
            if not _due(sub.expires_at, check_at.astimezone(zone)):
                out.skipped += 1
                continue
            data = verifier.fetch(sub.purchase_token)
            checked_at = started if now is not None else utcnow()
            local_now = checked_at.astimezone(zone)
            info = verifier.info(data, checked_at)
            if (data.get("subscriptionState") != "SUBSCRIPTION_STATE_ACTIVE" or not info.trial
                    or not info.auto_renewing or not _due(info.expires_at, local_now)):
                out.skipped += 1
                continue
            price = checked_price(sub.renewal_price) if sub.product_id == info.product_id else None
            push = _push(user, info.product_id, price)
            if dry_run:
                out.sent += 1
            elif _claim(db, sub_id, checked_at):
                if on_plan(devices):
                    push = replace(push, channel="morning", ttl=time_to_live(local_now))
                _deliver(db, sender, out, user, devices, push, checked_at)
            else:
                out.skipped += 1
        except InvalidPurchase:
            out.skipped += 1
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.warning("trial reminder could not be processed: %s", type(exc).__name__)
        finally:
            db.rollback()
    return out
