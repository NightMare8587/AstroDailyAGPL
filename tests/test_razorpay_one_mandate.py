"""One person, one Razorpay mandate: a second tap on buy after a payment nobody told us about (lost connection, late
webhook) must not start a second auto-pay."""
import threading
import time

import pytest

from astrodaily.billing import razorpay
from astrodaily.billing.verify import utc_now
from astrodaily.config import get_settings
from astrodaily.models import RazorpayCheckout, Subscription, User
from test_daily_text import login
from test_razorpay import Reply, hook, token


class ManySubscriptions:
    """Razorpay's API, remembering every subscription. An unpaid one can be made impossible to cancel."""
    def __init__(self):
        self.subs, self.refuse_unpaid_cancel, self.refuse_cancel = {}, False, False
        self.down, self.slow = False, 0

    def __call__(self, method, url, json, timeout, auth):
        import requests
        if self.down:
            raise requests.ConnectionError("down")
        path = url.removeprefix(razorpay.API)
        if path == "/subscriptions":
            time.sleep(self.slow)
            sub = {"id": f"sub_{len(self.subs) + 1}", "status": "created", "paid_count": 0, "current_end": None,
                   "start_at": json.get("start_at"), "notes": json["notes"], "plan_id": json["plan_id"],
                   "expire_by": json["expire_by"], "total_count": json["total_count"]}
            self.subs[sub["id"]] = sub
            return Reply(dict(sub))
        sub = self.subs[path.split("/")[2]]
        if path.endswith("/cancel"):
            if self.refuse_cancel or sub["status"] in razorpay.OVER or (sub["status"] == "created" and self.refuse_unpaid_cancel):
                refused = Reply({})
                refused.status_code = 400
                return refused
            sub["status"] = "cancelled"
        return Reply(dict(sub))

    def pay(self, sub_id):
        self.subs[sub_id]["status"] = "authenticated"

    def standing(self):
        return [i for i, s in self.subs.items() if s["status"] in ("authenticated", "active")]


@pytest.fixture
def rzp(monkeypatch):
    for name, value in {"BILLING_PROVIDER": "razorpay", "RAZORPAY_KEY_ID": "rzp_test_key", "RAZORPAY_KEY_SECRET": "secret",
                        "RAZORPAY_WEBHOOK_SECRET": "hook", "RAZORPAY_PLAN_ID_MONTHLY": "plan_month",
                        "RAZORPAY_PLAN_ID_YEARLY": "plan_year"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    fake = ManySubscriptions()
    monkeypatch.setattr(razorpay.requests, "request", fake)
    return fake


def tap(client, auth, plan="monthly", trial=True):
    return client.post("/v1/me/razorpay/checkout", headers=auth, json={"product_id": plan, "trial": trial})


def confirm(client, auth, sub_id):
    return client.post("/v1/me/subscription", headers=auth, json={"purchase_token": token(sub=sub_id)})


def waiting(client):
    with client.session_factory() as db:
        return db.query(RazorpayCheckout).count()


def test_a_second_tap_after_an_unreported_payment_opens_premium_instead(client, rzp):
    auth = login(client)
    rzp.pay(tap(client, auth).json()["subscription_id"])  # paid; the app lost its connection and no webhook came
    assert tap(client, auth).status_code == 409
    assert len(rzp.subs) == 1
    me = client.get("/v1/me/subscription", headers=auth).json()
    assert me["premium"] and me["trial"] and me["auto_renewing"]
    assert waiting(client) == 0


def test_another_plan_after_an_unreported_payment_is_not_sold_either(client, rzp):
    auth = login(client)
    rzp.pay(tap(client, auth).json()["subscription_id"])
    assert tap(client, auth, plan="yearly").status_code == 409
    assert len(rzp.subs) == 1


def test_an_abandoned_checkout_is_opened_again(client, rzp):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    assert tap(client, auth).json()["subscription_id"] == first
    assert len(rzp.subs) == 1


def test_a_checkout_about_to_die_is_replaced(client, rzp):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    rzp.subs[first]["expire_by"] = int(utc_now().timestamp()) + 60
    assert tap(client, auth).json()["subscription_id"] != first
    assert rzp.subs[first]["status"] == "cancelled" and waiting(client) == 1


def test_changing_plan_cancels_the_unpaid_checkout(client, rzp):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    second = tap(client, auth, plan="yearly").json()["subscription_id"]
    assert rzp.subs[first]["status"] == "cancelled" and rzp.subs[second]["plan_id"] == "plan_year"


def test_two_paid_checkouts_leave_one_mandate(client, rzp):
    rzp.refuse_unpaid_cancel = True
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    second = tap(client, auth, plan="yearly").json()["subscription_id"]
    rzp.pay(first)
    rzp.pay(second)
    assert confirm(client, auth, second).json()["premium"]
    assert confirm(client, auth, first).json()["premium"]
    assert rzp.standing() == [second]  # the first one recorded stands
    with client.session_factory() as db:
        assert {s.purchase_token: s.auto_renewing for s in db.query(Subscription)} == {second: True, first: False}


def test_an_expired_checkout_is_forgotten(client, rzp):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    rzp.subs[first]["status"] = "expired"
    assert tap(client, auth).json()["subscription_id"] != first
    assert waiting(client) == 1


def test_nothing_is_sold_while_razorpay_cannot_say(client, rzp):
    auth = login(client)
    tap(client, auth)
    rzp.down = True
    assert tap(client, auth).status_code == 503


def test_a_used_trial_is_not_sold_again(client, rzp):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    rzp.pay(first)
    rzp.subs[first]["start_at"] = 1  # the trial ran out long ago and the plan was never charged
    assert tap(client, auth).status_code == 409
    assert rzp.standing() == []
    assert tap(client, auth, trial=False).status_code == 200


def test_the_account_can_be_deleted_with_a_checkout_waiting(client, rzp):
    auth = login(client)
    tap(client, auth)
    assert client.delete("/v1/me", headers=auth).status_code == 204
    assert waiting(client) == 0


def two_paid(client, rzp, auth):
    rzp.refuse_unpaid_cancel = True
    ids = [tap(client, auth, plan=plan).json()["subscription_id"] for plan in ("monthly", "yearly")]
    for i in ids:
        rzp.pay(i)
    return ids


def test_deleting_the_account_stops_a_payment_nobody_reported(client, rzp):
    auth = login(client)
    rzp.pay(tap(client, auth).json()["subscription_id"])
    rzp.down = True
    assert client.delete("/v1/me", headers=auth).status_code == 503
    rzp.down = False
    assert client.delete("/v1/me", headers=auth).status_code == 204
    assert rzp.standing() == []


def test_cancelling_stops_a_payment_nobody_reported(client, rzp):
    auth = login(client)
    rzp.pay(tap(client, auth).json()["subscription_id"])
    out = client.post("/v1/me/subscription/cancel", headers=auth)
    assert out.status_code == 200 and not out.json()["auto_renewing"]
    assert rzp.standing() == []


def test_a_tap_after_two_unreported_payments_leaves_one_mandate(client, rzp):
    auth = login(client)
    first, _ = two_paid(client, rzp, auth)
    assert tap(client, auth).status_code == 409
    assert rzp.standing() == [first]


def test_a_second_mandate_that_could_not_be_stopped_is_tried_again(client, rzp):
    auth = login(client)
    first, second = two_paid(client, rzp, auth)
    assert confirm(client, auth, first).status_code == 200
    rzp.refuse_cancel = True
    assert confirm(client, auth, second).json()["premium"]  # the person did pay: no "purchase failed"
    assert hook(client, sub=second).status_code == 503  # so Razorpay sends it again
    rzp.refuse_cancel = False
    assert hook(client, sub=second).status_code == 204
    assert rzp.standing() == [first]


def test_a_confirm_that_lands_during_the_tap_is_noticed(client, rzp, monkeypatch):
    auth = login(client)
    first = tap(client, auth).json()["subscription_id"]
    rzp.pay(first)
    real, done = razorpay._lock, []

    def lock(db, user):  # the app's confirm is saved just before this tap gets its turn
        if not done:
            done.append(1)
            with client.session_factory() as other:
                razorpay.apply(other, other.get(User, user.id), dict(rzp.subs[first]), utc_now(), False)
        real(db, user)
    monkeypatch.setattr(razorpay, "_lock", lock)
    assert tap(client, auth, plan="yearly").status_code == 409
    assert len(rzp.subs) == 1


def test_two_taps_at_the_same_moment_share_one_subscription(client, rzp, engine):
    if engine.dialect.name != "postgresql":
        pytest.skip("needs real row locks")
    auth = login(client)
    rzp.slow = 0.5
    ids = []
    taps = [threading.Thread(target=lambda: ids.append(tap(client, auth).json()["subscription_id"])) for _ in range(2)]
    [t.start() for t in taps]
    [t.join() for t in taps]
    assert len(ids) == 2 and len(set(ids)) == 1 and len(rzp.subs) == 1
