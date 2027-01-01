"""Plans, a person's subscription, and buying one."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth.deps import get_current_user, get_optional_user
from ..billing import razorpay, service
from ..billing.display_price import DisplayPrice, checked_price
from ..billing.paywall_video import PaywallVideo, paywall_video
from ..billing.plans import get_plans
from ..billing.verify import BillingNotConfigured, InvalidPurchase, StoreUnavailable, get_verifier, utc_now
from ..config import FOREVER, get_settings
from ..db import get_db
from ..models import User
from ..ratelimit import limit

router = APIRouter(tags=["billing"], dependencies=[Depends(limit("me", "rate_limit_default_per_minute"))])


class PlanOut(BaseModel):
    id: str
    period_days: int
    price_inr: int
    trial_days: int


class PlansOut(BaseModel):
    provider: str  # "none" (nothing on sale), "fake" (test store), "google" or "razorpay"
    plans: list[PlanOut]
    paywall_video: PaywallVideo | None = None  # the clip on the hard paywall; none = shown without one
    upi_receiver: str | None = None  # the name UPI apps show for a Razorpay payment; none = the app does not mention it


class SubscriptionOut(BaseModel):
    premium: bool
    plan: str | None = None
    expires_at: datetime | None = None  # while Razorpay renews: the next charge, without our grace on top
    auto_renewing: bool = False  # false once cancelled: access runs to expires_at and then ends
    trial: bool = False
    source: str | None = None  # who takes this subscription's money
    provider: str
    renewal_price: DisplayPrice | None = None


class PurchaseIn(BaseModel):
    product_id: Literal["monthly", "yearly"] | None = None  # optional with Google: the plan is read from the store
    purchase_token: str = Field(min_length=8, max_length=512)
    shown_price: object = None  # bad display metadata must not stop purchase verification


def subscription_out(user: User) -> SubscriptionOut:
    sub = service.current(user)
    free_until = service.listed_until(user)
    provider = get_settings().billing_provider
    # A purchase that renews is always shown: the date money is taken, and the way to cancel. One that only runs out gives
    # way to PREMIUM_EMAILS when that lasts longer, or the app would announce an end that is not coming.
    if free_until and (sub is None or not sub.auto_renewing and service.aware(sub.expires_at) < free_until):
        until = None if free_until == FOREVER else free_until.astimezone(timezone.utc).replace(microsecond=0)
        return SubscriptionOut(premium=True, expires_at=until, provider=provider)
    if sub is None:
        return SubscriptionOut(premium=False, provider=provider)
    ends = service.aware(sub.expires_at)
    if sub.source in razorpay.SOURCES and sub.auto_renewing:  # the app shows this as the day money is taken
        ends -= timedelta(hours=get_settings().razorpay_grace_hours)
    return SubscriptionOut(premium=True, plan=sub.product_id, expires_at=ends,
                           auto_renewing=sub.auto_renewing, trial=sub.trial,
                           source=razorpay.SOURCE if sub.source in razorpay.SOURCES else sub.source, provider=provider,
                           renewal_price=sub.renewal_price if sub.source == "google" and sub.auto_renewing else None)


@router.get("/v1/plans", response_model=PlansOut)
def plans(request: Request, gateways: str = "", user: User | None = Depends(get_optional_user)) -> PlansOut:
    """``gateways``: what the app can open besides Google Play. Older apps send nothing and keep being offered Play."""
    if request.state.bad_token:  # a test user must not be answered as a stranger: the app refreshes and asks again
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    provider = get_settings().billing_provider
    opens_razorpay = "razorpay" in gateways.split(",")
    if opens_razorpay and user is not None and razorpay.is_test_user(user) and razorpay.configured(True):
        provider = "razorpay"
    elif provider == "razorpay" and not opens_razorpay:
        provider = "google" if get_settings().google_play_service_account_json else "none"
    return PlansOut(provider=provider,
                    plans=[PlanOut(id=p.id, period_days=p.period_days, price_inr=p.price_inr, trial_days=p.trial_days)
                           for p in get_plans().values()],
                    paywall_video=paywall_video(),
                    upi_receiver=(get_settings().upi_receiver_name or None) if provider == "razorpay" else None)


@router.get("/v1/me/subscription", response_model=SubscriptionOut)
def my_subscription(user: User = Depends(get_current_user)) -> SubscriptionOut:
    return subscription_out(user)


@router.post("/v1/me/subscription", response_model=SubscriptionOut)
def buy(body: PurchaseIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SubscriptionOut:
    """Hand over the store's purchase token. The server checks it with the store; the app's word is not enough."""
    if body.purchase_token.startswith(razorpay.TOKEN_PREFIX):
        try:
            razorpay.confirm(db, user, body.purchase_token)
        except InvalidPurchase:
            raise HTTPException(status_code=422, detail="That purchase could not be verified.")
        except StoreUnavailable:
            raise HTTPException(status_code=503, detail="The store could not be reached. Try again in a moment.")
        return subscription_out(user)
    try:
        verifier = get_verifier()
    except BillingNotConfigured:
        raise HTTPException(status_code=503, detail="Purchases are not available yet.")
    try:
        info = verifier.verify(body.product_id, body.purchase_token, utc_now())
    except InvalidPurchase:
        raise HTTPException(status_code=422, detail="That purchase could not be verified.")
    except StoreUnavailable:
        raise HTTPException(status_code=503, detail="The store could not be reached. Try again in a moment.")
    try:
        shown_price = checked_price(body.shown_price) if verifier.name == "google" else None
        service.record_purchase(db, user, info, body.purchase_token, verifier.name, shown_price)
    except service.TokenBelongsToSomeoneElse:
        raise HTTPException(status_code=409, detail="That purchase belongs to another account.")
    return subscription_out(user)


def _fake_only() -> None:
    if get_settings().billing_provider != "fake":
        raise HTTPException(status_code=404, detail="Not found")


@router.post("/v1/me/subscription/fake/cancel", response_model=SubscriptionOut)
def fake_cancel(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SubscriptionOut:
    """Test store only. Like cancelling in Google Play: it stops renewing, access runs to the end of the period."""
    _fake_only()
    sub = service.current(user)
    if sub is None:
        raise HTTPException(status_code=404, detail="No active subscription")
    sub.auto_renewing = False
    db.commit()
    return subscription_out(user)


@router.post("/v1/me/subscription/fake/expire", response_model=SubscriptionOut)
def fake_expire(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SubscriptionOut:
    """Test store only. Ends the subscription now, as if the period had run out."""
    _fake_only()
    for sub in user.subscriptions:
        sub.expires_at = min(service.aware(sub.expires_at), utc_now())
        sub.auto_renewing = False
    db.commit()
    return subscription_out(user)
