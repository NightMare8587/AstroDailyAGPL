"""Razorpay as the store: a small first payment, then an auto-pay subscription (UPI Autopay or card mandate).

One subscription per purchase. The person pays ``razorpay_trial_paise`` at checkout; the plan amount is first charged
``razorpay_trial_hours`` later (``start_at``). Nothing the app says is believed: the server creates the subscription,
checks Checkout's signature and reads the state back from Razorpay. A signature that is missing or wrong is not the end:
Razorpay itself may still say that this person paid (``confirm``). Banks debit some hours after the date (they must
tell the person first), so access runs ``razorpay_grace_hours`` past a date while the mandate still stands.

Rows are kept in ``subscriptions`` with the Razorpay subscription id as ``purchase_token``. Source "razorpay" is real
money (live keys), "rzp_test" is a test user's purchase (test keys): each row is always asked about with its own keys.

One person, one mandate. A payment can succeed without the app or the webhook telling us yet, so every checkout is kept
in ``razorpay_checkouts`` and looked up at Razorpay before another is made (``open_checkout``). Should two be paid all
the same, the first one recorded stands and the other is stopped at once (``apply``).
"""
import hashlib
import hmac
import logging
import math
import re
import uuid
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import RazorpayCheckout, Subscription, User
from .plans import get_plans
from .service import aware, current, is_premium, listed_until
from .verify import InvalidPurchase, StoreUnavailable, utc_now

log = logging.getLogger("astrodaily.billing")

API = "https://api.razorpay.com/v1"
SOURCE = "razorpay"
TEST_SOURCE = "rzp_test"
SOURCES = (SOURCE, TEST_SOURCE)
TOKEN_PREFIX = "rzp:"  # what the app hands to POST /v1/me/subscription: rzp:<payment id>:<signature>:<subscription id>
OVER = {"cancelled", "completed", "expired"}
REUSE_FOR = timedelta(minutes=5)  # a checkout with less time left than this is not opened again


class AlreadyPaid(Exception):
    """This person has Premium, bought or from PREMIUM_EMAILS: nothing more may be sold to them."""


class TrialUsed(Exception):
    """A trial was asked for and this account has had one: the full price must not be charged instead."""


def is_test_user(user: User) -> bool:
    listed = {e.strip().lower() for e in get_settings().razorpay_test_users.split(",") if e.strip()}
    return user.email_verified and user.email.lower() in listed


def keys(test: bool) -> tuple[str | None, str | None]:
    s = get_settings()
    if test:
        return s.razorpay_test_key_id, s.razorpay_test_key_secret
    return s.razorpay_key_id, s.razorpay_key_secret


def plan_ids(test: bool) -> dict[str, str]:
    s = get_settings()
    ids = ({"monthly": s.razorpay_test_plan_id_monthly, "yearly": s.razorpay_test_plan_id_yearly} if test
           else {"monthly": s.razorpay_plan_id_monthly, "yearly": s.razorpay_plan_id_yearly})
    return {plan: rzp for plan, rzp in ids.items() if rzp}


def cycles(plan: str) -> int:
    """How many times a new mandate may charge: a mandate needs an end, and UPI apps may refuse a very distant one."""
    s = get_settings()
    return {"monthly": s.razorpay_monthly_cycles, "yearly": s.razorpay_yearly_cycles}[plan]


def configured(test: bool) -> bool:
    return all(keys(test))


def _call(test: bool, method: str, path: str, body: dict | None = None) -> dict:
    if not configured(test):
        raise StoreUnavailable("Razorpay keys are not set")
    try:
        r = requests.request(method, f"{API}{path}", json=body, timeout=15, auth=keys(test))
    except requests.RequestException as exc:
        raise StoreUnavailable("Razorpay could not be reached") from exc
    if r.status_code != 200:
        if method == "GET" and r.status_code in (400, 404):
            raise InvalidPurchase("Razorpay does not know this")
        raise StoreUnavailable(f"Razorpay answered {r.status_code}")
    return r.json()


_prices: dict[str, int] = {}  # Razorpay plan id -> rupees; a plan's amount can never change at Razorpay


def price_inr(test: bool, rzp_plan_id: str) -> int:
    """What Razorpay will really charge for a plan, so the app never shows another number."""
    if rzp_plan_id not in _prices:
        _prices[rzp_plan_id] = _call(test, "GET", f"/plans/{rzp_plan_id}")["item"]["amount"] // 100
    return _prices[rzp_plan_id]


def trial_eligible(user: User) -> bool:
    # One trial per account, whichever store the earlier purchase came from. A test user may try the trial again.
    if is_test_user(user):
        return all(s.source == TEST_SOURCE for s in user.subscriptions)
    return not user.subscriptions


def trial_days() -> int:
    return max(1, math.ceil(get_settings().razorpay_trial_hours / 24))


def fetch(test: bool, subscription_id: str) -> dict:
    return _call(test, "GET", f"/subscriptions/{subscription_id}")


def create(test: bool, user: User, plan: str, trial: bool, now: datetime) -> dict:
    s = get_settings()
    body = {
        "plan_id": plan_ids(test)[plan], "total_count": cycles(plan), "customer_notify": 1,
        "expire_by": int((now + timedelta(hours=1)).timestamp()),  # an abandoned checkout dies by itself
        "notes": {"user_id": str(user.id), "plan": plan, "trial": "1" if trial else "0"},
    }
    if trial:
        body["start_at"] = int((now + timedelta(hours=s.razorpay_trial_hours)).timestamp())
        body["addons"] = [{"item": {"name": "Trial", "amount": s.razorpay_trial_paise, "currency": "INR"}}]
    return _call(test, "POST", "/subscriptions", body)


def _lock(db: Session, user: User) -> None:
    """One change at a time to a person's mandates, until the next commit. Rows that point at the user can still be added."""
    db.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))


def open_checkout(db: Session, user: User, plan: str, trial: bool, now: datetime, test: bool) -> str:
    """The id of the subscription to pay for: the one already waiting for this person if there is one, else a new one.
    Raises AlreadyPaid when an earlier checkout turns out to have been paid, TrialUsed when a trial is no longer due."""
    if listed_until(user, now):  # before anything is cancelled: nothing is being bought that could replace it
        raise AlreadyPaid
    cancel(db, user, now, at_once=True)  # an old mandate that stopped paying must not run beside a new one
    _lock(db, user)
    db.refresh(user)  # a purchase may have been recorded while we waited
    unpaid = settle(db, user, now, test)
    if is_premium(user, now):
        raise AlreadyPaid
    cancel(db, user, now, at_once=True)  # paid once, but it no longer gives access
    _lock(db, user)
    waiting = None
    for entity in unpaid:
        if waiting is None and _same_offer(entity, test, plan, trial, now):
            waiting = entity["id"]
        else:
            _drop_unpaid(db, test, entity["id"])
    if waiting is None:
        if trial and not trial_eligible(user):  # an earlier checkout, only now known to be paid, used it
            raise TrialUsed
        waiting = create(test, user, plan, trial, now)["id"]
        db.add(RazorpayCheckout(subscription_id=waiting, user_id=user.id, test=test))
    db.commit()
    return waiting


def settle(db: Session, user: User, now: datetime, test: bool) -> list[dict]:
    """Ask Razorpay about every checkout of this person that nobody reported back on, and record the paid ones. Returns
    those still unpaid. Test and live never mix: a test mandate takes no money."""
    unpaid = []
    for sub_id in db.scalars(select(RazorpayCheckout.subscription_id).where(
            RazorpayCheckout.user_id == user.id, RazorpayCheckout.test == test).order_by(RazorpayCheckout.created_at)).all():
        try:
            entity = fetch(test, sub_id)
        except InvalidPurchase:
            entity = {"status": "expired"}
        charged_in_full = entity.get("status") == "completed" and entity.get("paid_count")  # at once, with one cycle
        if entity.get("status") in OVER and not charged_in_full:
            _forget(db, sub_id)
        elif entity.get("status") == "created":
            unpaid.append(entity)
        else:
            apply(db, user, entity, now, test)
    return unpaid


def stop_all(db: Session, user: User, now: datetime, at_once: bool = False) -> int:
    """Stop every mandate, also one that was paid without us hearing of it. ``at_once``: the account is being deleted,
    so checkouts still unpaid go too. How many were stopped."""
    for test in (False, True):
        try:
            unpaid = settle(db, user, now, test)
        except StoreUnavailable:
            if not test:  # no money in a test mandate: it must not stop a deletion
                raise
            continue
        if at_once:
            for entity in unpaid:
                _drop_unpaid(db, test, entity["id"])
    return cancel(db, user, now, at_once)


def _drop_unpaid(db: Session, test: bool, sub_id: str) -> None:
    try:
        cancel_orphan(test, sub_id)
        _forget(db, sub_id)
    except StoreUnavailable:
        pass  # Razorpay may refuse to cancel an unpaid one. It dies by itself; apply() and the webhook stop it if paid.


def _forget(db: Session, sub_id: str) -> None:
    db.execute(delete(RazorpayCheckout).where(RazorpayCheckout.subscription_id == sub_id))


def _same_offer(entity: dict, test: bool, plan: str, trial: bool, now: datetime) -> bool:
    """Whether paying for this subscription is exactly what the person is asking for now."""
    dies = _moment(entity.get("expire_by"))
    return (entity.get("plan_id") == plan_ids(test)[plan] and entity.get("total_count") == cycles(plan)
            and dies is not None and dies > now + REUSE_FOR and (entity.get("notes") or {}).get("trial") == ("1" if trial else "0"))


def _signed(secret: str, message: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def webhook_secrets() -> dict[bool, str]:
    """By mode: True is the test webhook. Both post to the same address."""
    s = get_settings()
    both = {False: s.razorpay_webhook_secret, True: s.razorpay_test_webhook_secret}
    return {test: secret for test, secret in both.items() if secret}


def webhook_mode(raw: bytes, signature: str) -> bool | None:
    """Whether the test or the live webhook signed this; None for neither."""
    return next((test for test, secret in webhook_secrets().items() if _signed(secret, raw, signature)), None)


def _moment(stamp: int | None) -> datetime | None:
    return datetime.fromtimestamp(stamp, timezone.utc) if stamp else None


def owner_of(entity: dict) -> uuid.UUID | None:
    notes = entity.get("notes") or {}  # Razorpay sends [] when there are none
    try:
        return uuid.UUID(notes["user_id"])
    except (KeyError, TypeError, ValueError):
        return None


def apply(db: Session, user: User, entity: dict, now: datetime, test: bool, stop: bool = False) -> Subscription | None:
    """Write down what Razorpay says about one of this person's subscriptions. ``stop``: they just cancelled it."""
    try:
        row = _apply(db, user, entity, now, test, stop)
    except IntegrityError:  # the app and the webhook saved the same new purchase at the same moment
        db.rollback()
        row = _apply(db, user, entity, now, test, stop)
    if row is not None and row.auto_renewing and any(
            s.id < row.id and s.source == row.source and s.auto_renewing and s.revoked_at is None
            and aware(s.expires_at) > now for s in user.subscriptions):
        entity = _call(test, "POST", f"/subscriptions/{row.purchase_token}/cancel", {"cancel_at_cycle_end": False})
        row = _apply(db, user, entity, now, test, stop=True)
    return row


def _apply(db: Session, user: User, entity: dict, now: datetime, test: bool, stop: bool) -> Subscription | None:
    notes = entity.get("notes") or {}
    plan = notes.get("plan") if notes else None
    if plan not in get_plans():
        raise InvalidPurchase("not one of our subscriptions")
    _lock(db, user)
    row = db.scalar(select(Subscription).where(Subscription.purchase_token == entity["id"]))
    if row is not None and row.user_id != user.id:
        raise InvalidPurchase("that subscription belongs to another account")

    status = entity.get("status")
    paid = entity.get("paid_count") or 0
    start, end = _moment(entity.get("start_at")), _moment(entity.get("current_end"))
    in_trial = notes.get("trial") == "1" and paid == 0
    renewing = not stop and status not in OVER and (row is None or row.auto_renewing)
    before = aware(row.expires_at) if row is not None else None
    grace = timedelta(hours=get_settings().razorpay_grace_hours) if renewing else timedelta(0)
    date = start if in_trial else end

    if status in ("authenticated", "active"):
        if date is None:  # no trial, and the first charge is still being recorded
            date = now + timedelta(days=get_plans()[plan].period_days)
        expires = date + grace
    elif status == "completed":
        expires = end or before or now
    elif row is None and status not in ("pending", "halted", "paused"):
        return None  # never paid for: nothing to record
    elif status in ("cancelled", "expired"):
        expires = min(before, date or now)  # keep what was paid for, without the grace
    else:  # pending, halted, paused: a charge did not go through, so nothing is added
        expires = before or now

    if row is None:
        row = Subscription(user_id=user.id, product_id=plan, source=TEST_SOURCE if test else SOURCE, purchase_token=entity["id"])
        db.add(row)
    row.expires_at, row.auto_renewing, row.trial = expires, renewing, in_trial
    _forget(db, entity["id"])
    db.commit()
    db.refresh(user)
    return row


def _signature_fault(secret: str, message: bytes, signature: str) -> str | None:
    """Why Checkout's signature proves nothing; None when it is right."""
    if not signature:
        return "missing"
    if len(signature) != hashlib.sha256().digest_size * 2:
        return "wrong length"
    return None if _signed(secret, message, signature) else "mismatch"


def confirm(db: Session, user: User, token: str) -> None:
    """Checkout's answer: check its signature, then read the subscription from Razorpay. Without a good signature only
    Razorpay's own word counts. Every refusal, and every bad signature, leaves one line in the log without personal data."""
    seen = {"signature": "not checked", "mode": "test" if is_test_user(user) else "live", "status": "not read"}
    line = "Razorpay purchase %s: signature %s, mode %s, subscription %s"
    try:
        _confirm(db, user, token, seen)
    except (InvalidPurchase, StoreUnavailable) as exc:
        log.warning(line, f"refused ({exc})", seen["signature"], seen["mode"], seen["status"])
        raise
    if seen["signature"] != "ok":
        log.warning(line, "accepted", seen["signature"], seen["mode"], seen["status"])


def _confirm(db: Session, user: User, token: str, seen: dict[str, str]) -> None:
    parts = token.split(":")
    if len(parts) != 4 or parts[0] + ":" != TOKEN_PREFIX:
        raise InvalidPurchase("not a Razorpay purchase")
    _, payment_id, signature, subscription_id = parts
    test = is_test_user(user)
    if not configured(test):
        raise StoreUnavailable("Razorpay keys are not set")
    if not re.fullmatch(r"sub_[A-Za-z0-9]{1,60}", subscription_id):
        raise InvalidPurchase("not a Razorpay subscription")
    fault = _signature_fault(keys(test)[1], f"{payment_id}|{subscription_id}".encode(), signature)
    seen["signature"] = fault or "ok"
    recorded = None
    if fault:
        recorded = db.scalar(select(Subscription).where(
            Subscription.purchase_token == subscription_id, Subscription.user_id == user.id))
        if recorded is not None:  # asked about with its own keys, also if the person was made a test user since
            test = recorded.source == TEST_SOURCE
            seen["mode"] = "test" if test else "live"
    entity = fetch(test, subscription_id)
    seen["status"] = str(entity.get("status"))
    if owner_of(entity) != user.id:
        raise InvalidPurchase("that subscription belongs to another account")
    if recorded is not None:
        return  # we have it already: the app may stop asking, and nothing changes on an unproven word
    if fault and entity.get("status") not in ("authenticated", "active"):
        raise InvalidPurchase("bad signature, and Razorpay does not say it is paid")
    if entity.get("status") == "created":  # the signature proves the payment; the status can lag a moment
        entity["status"] = "authenticated"
    try:
        apply(db, user, entity, utc_now(), test)
    except StoreUnavailable:  # recorded, but a second mandate could not be stopped yet: the webhook tries again
        if current(user) is None:  # a real purchase only: PREMIUM_EMAILS must not hide a payment that failed
            raise
        log.error("a second Razorpay mandate still stands: %s", subscription_id)


def cancel(db: Session, user: User, now: datetime, at_once: bool = False) -> int:
    """Stop every mandate of this person that still stands. A paid period is kept unless ``at_once``."""
    live = [s for s in user.subscriptions if s.source in SOURCES and s.auto_renewing]
    for row in live:
        test = row.source == TEST_SOURCE
        try:
            entity = fetch(test, row.purchase_token)
            if entity.get("status") not in OVER:
                later = not at_once and entity.get("status") == "active" and (entity.get("paid_count") or 0) > 0
                entity = _call(test, "POST", f"/subscriptions/{row.purchase_token}/cancel", {"cancel_at_cycle_end": later})
            apply(db, user, entity, now, test, stop=True)
        except (InvalidPurchase, StoreUnavailable):
            if not (test and at_once):  # no money in a test mandate: it must not stop a new checkout or a deletion
                raise
    return len(live)


def cancel_orphan(test: bool, subscription_id: str) -> None:
    """A mandate whose account is gone must not keep charging."""
    _call(test, "POST", f"/subscriptions/{subscription_id}/cancel", {"cancel_at_cycle_end": False})
