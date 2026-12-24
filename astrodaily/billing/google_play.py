"""Google Play as the store: ask the Play Developer API what a purchase token is worth.

The app sends the token it got from the Play billing library. Nothing the app says about it is believed: the server
reads the subscription from Google (``purchases.subscriptionsv2.get``) and takes the plan, expiry and renewal from that.
A new purchase is also acknowledged here; Google refunds a purchase that is not acknowledged within three days.
"""
import json
from datetime import datetime, timezone

from ..config import get_settings
from .verify import InvalidPurchase, PurchaseInfo, StoreUnavailable

API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
# Access runs to the expiry date in these states (cancelled = will not renew; grace period = payment retrying).
ACCESS_STATES = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_CANCELED", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD"}
# Base plan ids in Play Console are the plan ids the app and the server use.
PLANS = {"monthly", "yearly"}


def _session():
    """An authorised HTTP session for the Play Developer API, from the service-account JSON in the settings."""
    raw = get_settings().google_play_service_account_json
    if not raw:
        raise StoreUnavailable("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON is not set")
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    try:
        creds = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[SCOPE])
    except (ValueError, KeyError) as exc:
        raise StoreUnavailable("the Play service account is not valid") from exc
    return AuthorizedSession(creds)


def _moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


class GoogleVerifier:
    name = "google"

    def __init__(self, session=None):
        self._session_override = session

    def _http(self):
        return self._session_override or _session()

    def fetch(self, purchase_token: str) -> dict:
        package = get_settings().google_play_package_name
        try:
            r = self._http().get(f"{API}/{package}/purchases/subscriptionsv2/tokens/{purchase_token}", timeout=15)
        except StoreUnavailable:
            raise
        except Exception as exc:
            raise StoreUnavailable("Google Play could not be reached") from exc
        if r.status_code in (400, 404, 410):
            raise InvalidPurchase("Google Play does not know this purchase")
        if r.status_code != 200:
            raise StoreUnavailable(f"Google Play answered {r.status_code}")
        return r.json()

    def info(self, data: dict, now: datetime) -> PurchaseInfo:
        """The plan, expiry and renewal from a Play subscription, or InvalidPurchase if it is not one of ours."""
        items = data.get("lineItems") or []
        if not items:
            raise InvalidPurchase("no subscription in this purchase")
        item = items[0]
        plan = (item.get("offerDetails") or {}).get("basePlanId")
        if plan not in PLANS:
            raise InvalidPurchase("not one of our plans")
        state = data.get("subscriptionState")
        if state == "SUBSCRIPTION_STATE_PENDING":
            raise InvalidPurchase("payment is still pending")
        expires = _moment(item["expiryTime"])
        if state not in ACCESS_STATES:  # expired, on hold or paused: no access now
            expires = min(expires, now)
        renewing = bool((item.get("autoRenewingPlan") or {}).get("autoRenewEnabled"))
        trial = "freeTrial" in (item.get("offerPhase") or {})
        return PurchaseInfo(plan, expires, renewing, trial)

    def verify(self, product_id: str | None, purchase_token: str, now: datetime) -> PurchaseInfo:
        data = self.fetch(purchase_token)
        info = self.info(data, now)
        if product_id is not None and info.product_id != product_id:
            raise InvalidPurchase("that purchase is for a different plan")
        self.acknowledge(data, purchase_token)
        return info

    def acknowledge(self, data: dict, purchase_token: str) -> None:
        """Acknowledge a new purchase. A failure is not the person's problem: Google keeps the purchase and the next
        verification (or a notification) tries again, well inside the three days."""
        if data.get("acknowledgementState") != "ACKNOWLEDGEMENT_STATE_PENDING":
            return
        package = get_settings().google_play_package_name
        product = data["lineItems"][0].get("productId")
        try:
            self._http().post(f"{API}/{package}/purchases/subscriptions/{product}/tokens/{purchase_token}:acknowledge", json={}, timeout=15)
        except Exception:
            pass
