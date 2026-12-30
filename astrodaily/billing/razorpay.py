"""Razorpay as the store: a small first payment, then an auto-pay subscription (UPI Autopay or card mandate).

One subscription per purchase. The person pays ``razorpay_trial_paise`` at checkout; the plan amount is first charged
``razorpay_trial_hours`` later (``start_at``). Nothing the app says is believed: the server creates the subscription,
checks Checkout's signature and reads the state back from Razorpay. Banks debit some hours after the date (they must
tell the person first), so access runs ``razorpay_grace_hours`` past a date while the mandate still stands.

Rows are kept in ``subscriptions`` with the Razorpay subscription id as ``purchase_token``. Source "razorpay" is real
money (live keys), "rzp_test" is a test user's purchase (test keys): each row is always asked about with its own keys.
"""
import hashlib
import hmac
import math
import uuid
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Subscription, User
from .plans import get_plans
from .service import aware
from .verify import InvalidPurchase, StoreUnavailable, utc_now

API = "https://api.razorpay.com/v1"
SOURCE = "razorpay"
TEST_SOURCE = "rzp_test"
SOURCES = (SOURCE, TEST_SOURCE)
TOKEN_PREFIX = "rzp:"  # what the app hands to POST /v1/me/subscription: rzp:<payment id>:<signature>:<subscription id>
CYCLES = {"monthly": 120, "yearly": 10}  # ten years: a mandate needs an end
OVER = {"cancelled", "completed", "expired"}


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
        "plan_id": plan_ids(test)[plan], "total_count": CYCLES[plan], "customer_notify": 1,
        "expire_by": int((now + timedelta(hours=1)).timestamp()),  # an abandoned checkout dies by itself
        "notes": {"user_id": str(user.id), "plan": plan, "trial": "1" if trial else "0"},
    }
    if trial:
        body["start_at"] = int((now + timedelta(hours=s.razorpay_trial_hours)).timestamp())
        body["addons"] = [{"item": {"name": "Trial", "amount": s.razorpay_trial_paise, "currency": "INR"}}]
    return _call(test, "POST", "/subscriptions", body)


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
        return _apply(db, user, entity, now, test, stop)
    except IntegrityError:  # the app and the webhook saved the same new purchase at the same moment
        db.rollback()
        return _apply(db, user, entity, now, test, stop)


def _apply(db: Session, user: User, entity: dict, now: datetime, test: bool, stop: bool) -> Subscription | None:
    notes = entity.get("notes") or {}
    plan = notes.get("plan") if notes else None
    if plan not in get_plans():
        raise InvalidPurchase("not one of our subscriptions")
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
    db.commit()
    db.refresh(user)
    return row


def confirm(db: Session, user: User, token: str) -> None:
    """Checkout's answer: check its signature, then read the subscription from Razorpay."""
    parts = token.split(":")
    if len(parts) != 4 or parts[0] + ":" != TOKEN_PREFIX:
        raise InvalidPurchase("not a Razorpay purchase")
    _, payment_id, signature, subscription_id = parts
    test = is_test_user(user)
    if not configured(test):
        raise StoreUnavailable("Razorpay keys are not set")
    if not subscription_id.startswith("sub_") or not subscription_id[4:].isalnum():
        raise InvalidPurchase("not a Razorpay subscription")
    if not _signed(keys(test)[1], f"{payment_id}|{subscription_id}".encode(), signature):
        raise InvalidPurchase("bad signature")
    entity = fetch(test, subscription_id)
    if owner_of(entity) != user.id:
        raise InvalidPurchase("that subscription belongs to another account")
    if entity.get("status") == "created":  # the signature proves the payment; the status can lag a moment
        entity["status"] = "authenticated"
    apply(db, user, entity, utc_now(), test)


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
