"""Razorpay: the ₹1 trial, the charge after it, cancelling, the webhook and the gateway switch."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta

import pytest

from astrodaily.billing import razorpay
from astrodaily.billing.service import aware
from astrodaily.billing.verify import utc_now
from astrodaily.config import get_settings
from astrodaily.models import Subscription, User
from test_daily_text import login

SUB = "sub_Abc123"


class Razorpay:
    """A stand-in for Razorpay's API."""
    def __init__(self):
        self.entity, self.calls, self.down = None, [], False

    def __call__(self, method, url, json, timeout, auth):
        import requests
        if self.down:
            raise requests.ConnectionError("down")
        path = url.removeprefix(razorpay.API)
        self.calls.append((method, path, json))
        if path.startswith("/plans/"):
            return Reply({"item": {"amount": 4900}})
        if method == "POST" and path == "/subscriptions":
            self.entity = {"id": SUB, "status": "created", "paid_count": 0, "current_end": None,
                           "start_at": json.get("start_at"), "notes": json["notes"],
                           "plan_id": json["plan_id"], "expire_by": json["expire_by"],
                           "total_count": json["total_count"]}
        elif path.endswith("/cancel") and not json["cancel_at_cycle_end"]:
            self.entity["status"] = "cancelled"
        return Reply(dict(self.entity))


class Reply:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


@pytest.fixture
def rzp(monkeypatch):
    for name, value in {"BILLING_PROVIDER": "razorpay", "RAZORPAY_KEY_ID": "rzp_test_key", "RAZORPAY_KEY_SECRET": "secret",
                        "RAZORPAY_WEBHOOK_SECRET": "hook", "RAZORPAY_PLAN_ID_MONTHLY": "plan_month"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    fake = Razorpay()
    monkeypatch.setattr(razorpay.requests, "request", fake)
    razorpay._prices.clear()
    return fake


def token(sub=SUB, payment="pay_1", secret="secret"):
    return f"rzp:{payment}:{hmac.new(secret.encode(), f'{payment}|{sub}'.encode(), hashlib.sha256).hexdigest()}:{sub}"


def start(client, auth, trial=True):
    return client.post("/v1/me/razorpay/checkout", headers=auth, json={"product_id": "monthly", "trial": trial})


def buy(client, auth, rzp, **kw):
    assert start(client, auth).status_code == 200
    rzp.entity["status"] = "authenticated"
    return client.post("/v1/me/subscription", headers=auth, json={"purchase_token": token(**kw)})


def hook(client, secret="hook", sub=SUB):
    raw = json.dumps({"event": "subscription.charged", "payload": {"subscription": {"entity": {"id": sub}}}}).encode()
    return client.post("/v1/billing/razorpay/webhook", content=raw,
                       headers={"X-Razorpay-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()})


def row(client):
    with client.session_factory() as db:
        return db.query(Subscription).one()


def hours_left(client):
    return (aware(row(client).expires_at) - utc_now()).total_seconds() / 3600


def test_the_gateway_switch_only_reaches_apps_that_can_open_it(client, rzp):
    assert client.get("/v1/plans").json()["provider"] == "none"  # an older app: no Play account configured here
    assert client.get("/v1/plans?gateways=razorpay").json()["provider"] == "razorpay"


def test_offer_shows_the_one_rupee_trial_and_razorpays_price(client, rzp):
    auth = login(client)
    offer = client.get("/v1/me/razorpay/offer", headers=auth).json()["plans"]
    assert offer == {"monthly": {"price_inr": 49, "trial_days": 1, "trial_price_inr": 1}}


def test_checkout_takes_one_rupee_now_and_the_plan_a_day_later(client, rzp):
    out = start(client, login(client)).json()
    assert out["subscription_id"] == SUB and out["key_id"] == "rzp_test_key"
    body = rzp.calls[-1][2]
    assert body["addons"][0]["item"]["amount"] == 100
    assert abs(body["start_at"] - (utc_now() + timedelta(hours=24)).timestamp()) < 60


def test_a_paid_trial_gives_access_past_the_charge_time(client, rzp):
    auth = login(client)
    out = buy(client, auth, rzp).json()
    assert out["premium"] and out["trial"] and out["source"] == "razorpay" and out["auto_renewing"]
    assert 47 < hours_left(client) <= 48
    assert row(client).purchase_token == SUB
    offer = client.get("/v1/me/razorpay/offer", headers=auth).json()["plans"]["monthly"]
    assert offer["trial_days"] is None
    assert start(client, auth, trial=False).status_code == 409  # already Premium


def test_the_app_is_told_the_day_money_is_taken(client, rzp):
    """Access lasts a day longer than that, so a late charge locks nobody out; the date on screen must not."""
    auth = login(client)

    def told():
        return round(datetime.fromisoformat(client.get("/v1/me/subscription", headers=auth).json()["expires_at"]).timestamp())

    buy(client, auth, rzp)
    assert told() == rzp.entity["start_at"]
    end = int((utc_now() + timedelta(days=30)).timestamp())
    rzp.entity.update(status="active", paid_count=1, current_end=end)
    hook(client)
    assert told() == end and hours_left(client) > 30 * 24
    client.post("/v1/me/subscription/cancel", headers=auth)
    assert told() == end  # nothing is taken off twice once auto-pay has stopped


def test_a_forged_purchase_is_refused(client, rzp):
    auth = login(client)
    start(client, auth)  # never paid
    assert client.post("/v1/me/subscription", headers=auth, json={"purchase_token": token(secret="wrong")}).status_code == 422
    with client.session_factory() as db:
        assert db.query(Subscription).count() == 0


def test_another_accounts_subscription_is_refused(client, rzp):
    start(client, login(client))
    rzp.entity["status"] = "authenticated"
    r = client.post("/v1/me/subscription", headers=login(client, "someone-else"), json={"purchase_token": token()})
    assert r.status_code == 422


def test_the_webhook_moves_access_on_when_the_charge_succeeds(client, rzp):
    buy(client, login(client), rzp)
    end = utc_now() + timedelta(days=30)
    rzp.entity.update(status="active", paid_count=1, current_end=int(end.timestamp()))
    assert hook(client).status_code == 204
    assert not row(client).trial and 30 * 24 < hours_left(client) <= 31 * 24


def test_a_failed_charge_adds_nothing(client, rzp):
    buy(client, login(client), rzp)
    before = row(client).expires_at
    rzp.entity["status"] = "halted"
    hook(client)
    assert row(client).expires_at == before


def test_the_webhook_refuses_a_wrong_signature(client, rzp):
    assert hook(client, secret="guess").status_code == 401


def test_cancelling_the_trial_keeps_the_day_and_drops_the_grace(client, rzp):
    auth = login(client)
    buy(client, auth, rzp)
    out = client.post("/v1/me/subscription/cancel", headers=auth).json()
    assert out["premium"] and not out["auto_renewing"]
    assert 23 < hours_left(client) <= 24
    assert client.post("/v1/me/subscription/cancel", headers=auth).status_code == 404


def test_cancelling_a_paid_month_stops_at_its_end(client, rzp):
    auth = login(client)
    buy(client, auth, rzp)
    rzp.entity.update(status="active", paid_count=1, current_end=int((utc_now() + timedelta(days=30)).timestamp()))
    hook(client)
    client.post("/v1/me/subscription/cancel", headers=auth)
    assert rzp.calls[-1][2] == {"cancel_at_cycle_end": True}
    hook(client)  # Razorpay still says active until the period ends
    assert not row(client).auto_renewing and hours_left(client) <= 30 * 24


def test_deleting_the_account_stops_auto_pay_first(client, rzp):
    auth = login(client)
    buy(client, auth, rzp)
    rzp.down = True
    assert client.delete("/v1/me", headers=auth).status_code == 503
    rzp.down = False
    assert client.delete("/v1/me", headers=auth).status_code == 204
    assert rzp.entity["status"] == "cancelled"


def test_a_mandate_without_an_account_is_cancelled(client, rzp):
    buy(client, login(client), rzp)
    with client.session_factory() as db:
        db.delete(db.query(User).one())
        db.commit()
    assert hook(client).status_code == 204
    assert rzp.entity["status"] == "cancelled"


def test_nothing_new_is_sold_once_switched_back_to_play(client, rzp, monkeypatch):
    auth = login(client)
    monkeypatch.setenv("BILLING_PROVIDER", "google")
    get_settings.cache_clear()
    assert start(client, auth).status_code == 503


@pytest.fixture
def testers(rzp, monkeypatch):
    """Play sells to everyone; one listed account tries Razorpay with the test keys."""
    for name, value in {"BILLING_PROVIDER": "google", "RAZORPAY_TEST_USERS": " Asha@example.com ",
                        "RAZORPAY_TEST_KEY_ID": "rzp_test_t", "RAZORPAY_TEST_KEY_SECRET": "tsecret",
                        "RAZORPAY_TEST_WEBHOOK_SECRET": "thook", "RAZORPAY_TEST_PLAN_ID_MONTHLY": "plan_t"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    return rzp


def test_only_listed_test_users_get_razorpay_with_the_test_keys(client, testers):
    tester, other = login(client, "asha"), login(client, "ravi")
    assert client.get("/v1/plans?gateways=razorpay", headers=tester).json()["provider"] == "razorpay"
    assert client.get("/v1/plans?gateways=razorpay", headers=other).json()["provider"] != "razorpay"
    assert client.get("/v1/plans?gateways=razorpay").json()["provider"] != "razorpay"
    assert client.get("/v1/plans", headers={"Authorization": "Bearer old"}).status_code == 401
    assert start(client, other).status_code == 503
    out = start(client, tester).json()
    assert out["key_id"] == "rzp_test_t" and testers.calls[-1][2]["plan_id"] == "plan_t"


def test_a_test_purchase_stays_on_the_test_keys(client, testers):
    auth = login(client, "asha")
    start(client, auth)
    forged = {"purchase_token": token(secret="secret")}  # the live secret does not prove a test payment
    assert client.post("/v1/me/subscription", headers=auth, json=forged).status_code == 422
    testers.entity["status"] = "authenticated"
    out = client.post("/v1/me/subscription", headers=auth, json={"purchase_token": token(secret="tsecret")}).json()
    assert out["premium"] and out["source"] == "razorpay"
    assert row(client).source == "rzp_test"
    assert hook(client, secret="thook").status_code == 204
    assert client.post("/v1/me/subscription/cancel", headers=auth).status_code == 200
