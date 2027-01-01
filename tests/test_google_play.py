"""Google Play as the store: reading a purchase from the Play Developer API, and the real-time notifications."""
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from astrodaily.billing import google_play
from astrodaily.billing.google_play import GoogleVerifier
from astrodaily.billing.service import aware
from astrodaily.billing.verify import InvalidPurchase, StoreUnavailable
from astrodaily.config import get_settings
from astrodaily.models import Subscription, User
from test_daily_text import login

TOKEN = "play-token-0123456789"
NOW = datetime.now(timezone.utc).replace(microsecond=0)  # purchases in these tests are dated from today


def purchase(plan="monthly", state="SUBSCRIPTION_STATE_ACTIVE", days=30, renew=True, ack="ACKNOWLEDGEMENT_STATE_PENDING"):
    return {
        "subscriptionState": state,
        "acknowledgementState": ack,
        "lineItems": [{
            "productId": "premium",
            "expiryTime": (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "autoRenewingPlan": {"autoRenewEnabled": renew},
            "offerDetails": {"basePlanId": plan},
        }],
    }


class Reply:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data or {}

    def json(self):
        return self._data


class Play:
    """A stand-in for the authorised HTTP session."""
    def __init__(self, reply=None):
        self.reply, self.posts, self.fail = reply or Reply(200, purchase()), [], False

    def get(self, url, timeout):
        if self.fail:
            raise OSError("down")
        self.url = url
        return self.reply

    def post(self, url, json, timeout):
        self.posts.append(url)
        return Reply(200)


@pytest.fixture
def play(monkeypatch):
    p = Play()
    monkeypatch.setattr(google_play, "_session", lambda: p)
    return p


@pytest.fixture
def google(monkeypatch, play):
    monkeypatch.setenv("BILLING_PROVIDER", "google")
    get_settings.cache_clear()
    return play


def test_an_active_monthly_purchase_gives_access_to_its_expiry(play):
    info = GoogleVerifier(play).verify("monthly", TOKEN, NOW)
    assert info.product_id == "monthly" and info.auto_renewing is True and info.trial is False
    assert info.expires_at == NOW + timedelta(days=30)
    assert play.url.endswith(f"/com.consumers.astrodaily/purchases/subscriptionsv2/tokens/{TOKEN}")


def test_a_cancelled_subscription_keeps_access_until_it_ends(play):
    info = GoogleVerifier(play).info(purchase(state="SUBSCRIPTION_STATE_CANCELED", renew=False, days=10), NOW)
    assert info.expires_at == NOW + timedelta(days=10) and info.auto_renewing is False


def test_grace_period_keeps_access(play):
    info = GoogleVerifier(play).info(purchase(state="SUBSCRIPTION_STATE_IN_GRACE_PERIOD", days=3), NOW)
    assert info.expires_at > NOW


@pytest.mark.parametrize("state", ["SUBSCRIPTION_STATE_ON_HOLD", "SUBSCRIPTION_STATE_PAUSED", "SUBSCRIPTION_STATE_EXPIRED"])
def test_on_hold_paused_and_expired_give_no_access_now(play, state):
    info = GoogleVerifier(play).info(purchase(state=state, days=5), NOW)
    assert info.expires_at <= NOW


def test_a_pending_payment_is_not_a_purchase_yet(play):
    with pytest.raises(InvalidPurchase):
        GoogleVerifier(play).info(purchase(state="SUBSCRIPTION_STATE_PENDING"), NOW)


def test_only_our_plans_count(play):
    with pytest.raises(InvalidPurchase):
        GoogleVerifier(play).info(purchase(plan="weekly"), NOW)
    with pytest.raises(InvalidPurchase):
        GoogleVerifier(play).info({"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE", "lineItems": []}, NOW)


def test_the_plan_must_match_what_the_app_said(play):
    with pytest.raises(InvalidPurchase):
        GoogleVerifier(play).verify("yearly", TOKEN, NOW)  # the token is a monthly one


def test_the_plan_can_be_left_out_and_is_read_from_google(client, google):
    h = login(client)
    r = client.post("/v1/me/subscription", headers=h, json={"purchase_token": TOKEN})
    assert r.status_code == 200 and r.json()["plan"] == "monthly"


def test_the_fake_store_still_needs_the_plan(client, monkeypatch):
    monkeypatch.setenv("BILLING_PROVIDER", "fake")
    get_settings.cache_clear()
    h = login(client)
    assert client.post("/v1/me/subscription", headers=h, json={"purchase_token": "fake:monthly:paid:abcdef"}).status_code == 422


def test_a_new_purchase_is_acknowledged_once(play):
    GoogleVerifier(play).verify("monthly", TOKEN, NOW)
    assert play.posts == [f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/com.consumers.astrodaily/purchases/subscriptions/premium/tokens/{TOKEN}:acknowledge"]
    play.posts.clear()
    play.reply = Reply(200, purchase(ack="ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"))
    GoogleVerifier(play).verify("monthly", TOKEN, NOW)
    assert play.posts == []


def test_google_not_knowing_the_token_is_invalid_but_trouble_is_not(play):
    play.reply = Reply(404)
    with pytest.raises(InvalidPurchase):
        GoogleVerifier(play).fetch(TOKEN)
    play.reply = Reply(500)
    with pytest.raises(StoreUnavailable):
        GoogleVerifier(play).fetch(TOKEN)
    play.fail = True
    with pytest.raises(StoreUnavailable):
        GoogleVerifier(play).fetch(TOKEN)


def test_without_credentials_the_store_is_unavailable(monkeypatch):
    monkeypatch.delenv("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", raising=False)
    get_settings.cache_clear()
    with pytest.raises(StoreUnavailable):
        GoogleVerifier().fetch(TOKEN)


def buy(client, h, plan="monthly", token=TOKEN):
    return client.post("/v1/me/subscription", headers=h, json={"product_id": plan, "purchase_token": token})


def test_buying_over_the_api_with_google(client, google):
    h = login(client)
    r = buy(client, h)
    assert r.status_code == 200, r.text
    assert r.json()["premium"] is True and r.json()["plan"] == "monthly" and r.json()["provider"] == "google"
    assert google.posts  # acknowledged


def test_recovering_a_purchase_preserves_its_plan_price(client, google):
    h = login(client)
    original = {"amount_micros": 299_000_000, "currency": "INR"}
    updated = {"amount_micros": 349_000_000, "currency": "INR"}
    purchase_body = {"product_id": "monthly", "purchase_token": TOKEN}

    def post(expected, **fields):
        response = client.post("/v1/me/subscription", headers=h, json=purchase_body | fields)
        assert response.status_code == 200, response.text
        assert response.json()["renewal_price"] == expected
        assert client.get("/v1/me/subscription", headers=h).json()["renewal_price"] == expected

    post(original, shown_price=original)
    post(original)
    post(original, shown_price={"amount_micros": -1, "currency": "INR"})
    post(updated, shown_price=updated)

    google.reply = Reply(200, purchase(plan="yearly"))
    post(None, product_id="yearly")


@pytest.mark.parametrize("shown_price, expected", [
    ({"amount_micros": 299_000_000, "currency": "INR"}, {"amount_micros": 299_000_000, "currency": "INR"}),
    (None, None),
    ({"amount_micros": 0, "currency": "USD"}, None),
    ({"amount_micros": 10**20, "currency": "INR"}, None),
    ({"amount_micros": -1, "currency": "USD"}, None),
    ({"amount_micros": True, "currency": "USD"}, None),
    ({"amount_micros": "299000000", "currency": "INR"}, None),
    ({"amount_micros": 299_000_000, "currency": "ZZZ"}, None),
    (["INR", 299_000_000], None),
])
def test_purchase_display_price_is_optional_and_does_not_affect_verification(client, rtdn, shown_price, expected):
    h = login(client)
    data = purchase()
    data["lineItems"][0]["autoRenewingPlan"]["recurringPrice"] = {"currencyCode": "INR", "units": "253"}
    rtdn.reply = Reply(200, data)
    body = {"product_id": "monthly", "purchase_token": TOKEN}
    if shown_price is not None:
        body["shown_price"] = shown_price
    response = client.post("/v1/me/subscription", headers=h, json=body)
    assert response.status_code == 200 and response.json()["premium"]
    assert response.json()["renewal_price"] == expected
    assert push(client).status_code == 204
    rtdn.fail = True  # reading the subscription must not ask Play
    assert client.get("/v1/me/subscription", headers=h).json()["renewal_price"] == expected


def test_play_free_trial_is_labelled_until_it_renews(client, rtdn):
    h = login(client)
    trial = purchase(days=7)
    trial["lineItems"][0]["offerPhase"] = {"freeTrial": {}}
    rtdn.reply = Reply(200, trial)
    r = buy(client, h)
    assert r.status_code == 200 and r.json()["premium"] and r.json()["trial"]
    assert rtdn.posts
    rtdn.reply = Reply(200, purchase(days=37))
    assert push(client, ntype=2).status_code == 204
    r = client.get("/v1/me/subscription", headers=h)
    assert r.json()["premium"] and r.json()["trial"] is False


def test_the_api_refuses_a_wrong_plan_and_reports_store_trouble(client, google):
    h = login(client)
    assert buy(client, h, plan="yearly").status_code == 422
    google.reply = Reply(503)
    assert buy(client, h).status_code == 503


# ---- real-time notifications ----

URL = "/v1/billing/google/notifications"
SA = "pubsub@project.iam.gserviceaccount.com"


@pytest.fixture
def rtdn(monkeypatch, google):
    monkeypatch.setenv("GOOGLE_PLAY_RTDN_AUDIENCE", "https://api.example/v1/billing/google/notifications")
    monkeypatch.setenv("GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT", SA)
    get_settings.cache_clear()
    from google.oauth2 import id_token

    def verify(token, request, audience=None):
        if token != "good" and token != "wrong-account":
            raise ValueError("bad token")
        return {"email": SA if token == "good" else "evil@x.iam.gserviceaccount.com", "email_verified": True}

    monkeypatch.setattr(id_token, "verify_oauth2_token", verify)
    return google


def push(client, ntype=2, token=TOKEN, package="com.consumers.astrodaily", auth="Bearer good", kind="subscriptionNotification"):
    note = {"version": "1.0", "packageName": package, "eventTimeMillis": "1"}
    note[kind] = {"version": "1.0", "notificationType": ntype, "purchaseToken": token, "subscriptionId": "premium"} if kind == "subscriptionNotification" else {"version": "1.0"}
    data = base64.b64encode(json.dumps(note).encode()).decode()
    headers = {"Authorization": auth} if auth else {}
    return client.post(URL, headers=headers, json={"message": {"data": data, "messageId": "1"}, "subscription": "s"})


def test_notifications_are_off_until_configured(client, google):
    assert push(client).status_code == 404


def test_notifications_need_googles_signed_token(client, rtdn):
    assert push(client, auth=None).status_code == 401
    assert push(client, auth="Bearer forged").status_code == 401
    assert push(client, auth="Bearer wrong-account").status_code == 401


def test_a_renewal_moves_the_expiry_on(client, rtdn):
    h = login(client)
    buy(client, h)
    rtdn.reply = Reply(200, purchase(days=60))
    assert push(client, ntype=2).status_code == 204
    with client.session_factory() as db:
        s = db.query(Subscription).one()
        assert aware(s.expires_at) == NOW + timedelta(days=60)


def test_cancelling_stops_renewal_but_not_access(client, rtdn):
    h = login(client)
    buy(client, h)
    rtdn.reply = Reply(200, purchase(state="SUBSCRIPTION_STATE_CANCELED", renew=False))
    assert push(client, ntype=3).status_code == 204
    with client.session_factory() as db:
        assert db.query(Subscription).one().auto_renewing is False


def test_a_refund_ends_access_at_once(client, rtdn):
    h = login(client)
    buy(client, h)
    rtdn.reply = Reply(200, purchase(state="SUBSCRIPTION_STATE_EXPIRED", renew=False, days=20))
    assert push(client, ntype=12).status_code == 204
    assert client.get("/v1/me/subscription", headers=h).json()["premium"] is False
    with client.session_factory() as db:
        assert db.query(Subscription).one().revoked_at is not None


def test_notifications_we_cannot_use_are_accepted_quietly(client, rtdn):
    h = login(client)
    buy(client, h)
    assert push(client, token="unknown-token-12345").status_code == 204   # not a purchase we have
    assert push(client, package="com.other.app").status_code == 204
    assert push(client, kind="testNotification").status_code == 204
    assert client.post(URL, headers={"Authorization": "Bearer good"}, json={"message": {"data": "!!"}}).status_code == 204


def test_if_google_cannot_be_asked_the_push_is_retried(client, rtdn):
    h = login(client)
    buy(client, h)
    rtdn.reply = Reply(500)
    assert push(client).status_code == 503
