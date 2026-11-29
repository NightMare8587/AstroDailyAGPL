"""Google Play real-time developer notifications (Pub/Sub push). Renewals, cancellations and refunds reach the server
without the app being open. A notification only says "something changed for this purchase": the server then asks
Google for the truth rather than believing the message."""
import base64
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..billing import service
from ..billing.google_play import GoogleVerifier
from ..billing.verify import InvalidPurchase, StoreUnavailable, utc_now
from ..config import get_settings
from ..db import get_db
from ..models import Subscription

router = APIRouter(tags=["billing"])

SUBSCRIPTION_REVOKED = 12


def check_push_token(authorization: str | None) -> None:
    """Pub/Sub signs its push with a Google token for the service account we named: anything else is refused."""
    s = get_settings()
    if not s.google_play_rtdn_audience or not s.google_play_rtdn_service_account:
        raise HTTPException(status_code=404, detail="Not found")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Unauthorised")
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    try:
        claims = id_token.verify_oauth2_token(authorization[7:], google_requests.Request(), audience=s.google_play_rtdn_audience)
    except ValueError:
        raise HTTPException(status_code=401, detail="Unauthorised")
    if not claims.get("email_verified") or claims.get("email") != s.google_play_rtdn_service_account:
        raise HTTPException(status_code=401, detail="Unauthorised")


@router.post("/v1/billing/google/notifications", status_code=204)
def notifications(body: dict, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> Response:
    check_push_token(authorization)
    try:
        note = json.loads(base64.b64decode(body["message"]["data"]))
    except (KeyError, ValueError, TypeError):
        return Response(status_code=204)  # not ours; a retry would not help
    if note.get("packageName") != get_settings().google_play_package_name:
        return Response(status_code=204)
    sub_note = note.get("subscriptionNotification")
    if not sub_note:  # a test message, or a kind of notification we do not use
        return Response(status_code=204)
    token = sub_note.get("purchaseToken", "")
    sub = db.scalar(select(Subscription).where(Subscription.purchase_token == token))
    if sub is None:  # the app has not sent us this purchase yet; it will, and the first check reads the same state
        return Response(status_code=204)
    verifier = GoogleVerifier()
    try:
        data = verifier.fetch(token)
        info = verifier.info(data, utc_now())
        verifier.acknowledge(data, token)
    except InvalidPurchase:  # Google no longer knows it (long expired): no access
        info = None
    except StoreUnavailable:
        raise HTTPException(status_code=503, detail="Try again")  # Pub/Sub retries
    revoked = sub_note.get("notificationType") == SUBSCRIPTION_REVOKED
    if info is None:
        sub.expires_at, sub.auto_renewing = min(service.aware(sub.expires_at), utc_now()), False
        db.commit()
    else:
        service.refresh(db, sub, info, revoked)
    return Response(status_code=204)
