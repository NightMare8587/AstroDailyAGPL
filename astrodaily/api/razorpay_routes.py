"""Razorpay: what to offer this person, starting a checkout, cancelling auto-pay, and Razorpay's webhook. Checkout's
result goes to POST /v1/me/subscription like any other purchase.

Only a new checkout depends on BILLING_PROVIDER=razorpay. Cancelling and the webhook work whenever the keys are set, so
switching back to Google Play leaves earlier Razorpay subscribers looked after."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user
from ..billing import razorpay, service
from ..billing.verify import InvalidPurchase, StoreUnavailable, utc_now
from ..config import get_settings
from ..db import get_db
from ..models import User
from ..ratelimit import limit
from .billing_routes import SubscriptionOut, subscription_out

router = APIRouter(tags=["billing"])
mine = [Depends(limit("me", "rate_limit_default_per_minute"))]
UNREACHABLE = "The payment service could not be reached. Try again in a moment."


class OfferOut(BaseModel):
    price_inr: int
    trial_days: int | None = None  # none: no trial for this account, the plan is charged at once
    trial_price_inr: int | None = None


class OffersOut(BaseModel):
    plans: dict[str, OfferOut]


class CheckoutIn(BaseModel):
    product_id: Literal["monthly", "yearly"]
    trial: bool


class CheckoutOut(BaseModel):
    key_id: str
    subscription_id: str
    email: str


def _on_sale(user: User) -> bool:
    """Refuses unless Razorpay sells to this person; returns whether in test mode."""
    test = razorpay.is_test_user(user)
    if not razorpay.configured(test) or not (test or get_settings().billing_provider == "razorpay"):
        raise HTTPException(status_code=503, detail="Purchases are not available yet.")
    return test


@router.get("/v1/me/razorpay/offer", response_model=OffersOut, dependencies=mine)
def offer(user: User = Depends(get_current_user)) -> OffersOut:
    test = _on_sale(user)
    s = get_settings()
    trial = razorpay.trial_eligible(user)
    try:
        return OffersOut(plans={plan: OfferOut(price_inr=razorpay.price_inr(test, rzp),
                                               trial_days=razorpay.trial_days() if trial else None,
                                               trial_price_inr=s.razorpay_trial_paise // 100 if trial else None)
                                for plan, rzp in razorpay.plan_ids(test).items()})
    except (InvalidPurchase, StoreUnavailable):
        raise HTTPException(status_code=503, detail=UNREACHABLE)


@router.post("/v1/me/razorpay/checkout", response_model=CheckoutOut, dependencies=mine)
def checkout(body: CheckoutIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CheckoutOut:
    test = _on_sale(user)
    if service.is_premium(user):
        raise HTTPException(status_code=409, detail="You already have Premium.")
    if body.product_id not in razorpay.plan_ids(test):
        raise HTTPException(status_code=422, detail="That plan is not on sale.")
    if body.trial and not razorpay.trial_eligible(user):  # never charge the full price to someone who was shown a trial
        raise HTTPException(status_code=409, detail="The trial is not available for this account.")
    now = utc_now()
    try:
        razorpay.cancel(db, user, now, at_once=True)  # an old mandate that stopped paying must not run beside a new one
        created = razorpay.create(test, user, body.product_id, body.trial, now)
    except (InvalidPurchase, StoreUnavailable):
        raise HTTPException(status_code=503, detail=UNREACHABLE)
    return CheckoutOut(key_id=razorpay.keys(test)[0], subscription_id=created["id"], email=user.email)


@router.post("/v1/me/subscription/cancel", response_model=SubscriptionOut, dependencies=mine)
def cancel(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SubscriptionOut:
    """Stop Razorpay auto-pay. Google Play subscriptions are cancelled in Google Play."""
    try:
        if not razorpay.cancel(db, user, utc_now()):
            raise HTTPException(status_code=404, detail="No active subscription")
    except (InvalidPurchase, StoreUnavailable):
        raise HTTPException(status_code=503, detail=UNREACHABLE)
    return subscription_out(user)


@router.post("/v1/billing/razorpay/webhook", status_code=204)
async def webhook(request: Request, x_razorpay_signature: str = Header(default=""),
                  db: Session = Depends(get_db)) -> Response:
    """A message only says that something changed: the server then asks Razorpay for the truth."""
    if not razorpay.webhook_secrets():
        raise HTTPException(status_code=404, detail="Not found")
    raw = await request.body()
    test = razorpay.webhook_mode(raw, x_razorpay_signature)
    if test is None:
        raise HTTPException(status_code=401, detail="Unauthorised")
    try:
        subscription_id = json.loads(raw)["payload"]["subscription"]["entity"]["id"]
    except (ValueError, KeyError, TypeError):
        return Response(status_code=204)  # not about a subscription; a retry would not help
    try:
        entity = razorpay.fetch(test, subscription_id)
        owner = razorpay.owner_of(entity)
        if owner is None:  # not made by this server
            return Response(status_code=204)
        user = db.get(User, owner)
        if user is not None:
            razorpay.apply(db, user, entity, utc_now(), test)
        elif entity.get("status") not in razorpay.OVER:
            razorpay.cancel_orphan(test, subscription_id)
    except InvalidPurchase:
        return Response(status_code=204)
    except StoreUnavailable:
        raise HTTPException(status_code=503, detail="Try again")  # Razorpay retries
    return Response(status_code=204)
