"""Checkout's answer when its signature is missing or wrong: a person who paid must not be told the purchase failed, and
nobody else may gain anything. Also how long a new auto-pay runs, and what happens after its last charge."""
import logging
from datetime import timedelta

import pytest

from astrodaily.billing import razorpay
from astrodaily.billing.service import aware
from astrodaily.billing.verify import utc_now
from astrodaily.config import Settings, get_settings
from astrodaily.models import RazorpayCheckout, Subscription
from test_daily_text import login
from test_razorpay import Reply, hook, token
from test_razorpay_one_mandate import ManySubscriptions, tap

GOOD = token(sub="sub_1").split(":")[2]
FAULTS = {"missing": "", "wrong length": "abc", "mismatch": "0" * 64}


def listen(monkeypatch, name):
    """Running the migrations inside the test process (Postgres) switches existing loggers off."""
    monkeypatch.setattr(logging.getLogger(name), "disabled", False)


class TwoModes(ManySubscriptions):
    """Razorpay's API, where each pair of keys sees only the subscriptions made with it."""
    def __init__(self):
        super().__init__()
        self.made_with = {}

    def __call__(self, method, url, json, timeout, auth):
        path = url.removeprefix(razorpay.API)
        if path.startswith("/plans/"):
            return Reply({"item": {"amount": 4900}})
        if path != "/subscriptions" and not self.down and self.made_with.get(path.split("/")[2]) != auth[0]:
            unknown = Reply({})
            unknown.status_code = 400
            return unknown
        reply = super().__call__(method, url, json, timeout, auth)
        if path == "/subscriptions":
            self.made_with[reply.json()["id"]] = auth[0]
        return reply


@pytest.fixture
def rzp(client, monkeypatch):
    """Live Razorpay for everyone, and asha@example.com as a test user."""
    listen(monkeypatch, "astrodaily.billing")
    for name, value in {"BILLING_PROVIDER": "razorpay", "RAZORPAY_KEY_ID": "rzp_live_key", "RAZORPAY_KEY_SECRET": "secret",
                        "RAZORPAY_WEBHOOK_SECRET": "hook", "RAZORPAY_PLAN_ID_MONTHLY": "plan_month",
                        "RAZORPAY_PLAN_ID_YEARLY": "plan_year", "RAZORPAY_TEST_USERS": "asha@example.com",
                        "RAZORPAY_TEST_KEY_ID": "rzp_test_key", "RAZORPAY_TEST_KEY_SECRET": "tsecret",
                        "RAZORPAY_TEST_WEBHOOK_SECRET": "thook", "RAZORPAY_TEST_PLAN_ID_MONTHLY": "plan_t"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    fake = TwoModes()
    monkeypatch.setattr(razorpay.requests, "request", fake)
    monkeypatch.setattr(razorpay, "_prices", {})
    return fake


def send(client, auth, sub_id, signature="0" * 64):
    return client.post("/v1/me/subscription", headers=auth, json={"purchase_token": f"rzp:pay_Secret9:{signature}:{sub_id}"})


def rows(client):
    with client.session_factory() as db:
        return [(s.purchase_token, aware(s.expires_at), s.auto_renewing, s.trial, s.source) for s in db.query(Subscription)]


def change(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def in_days(n):
    return int((utc_now() + timedelta(days=n)).timestamp())


# 1. A person who paid

@pytest.mark.parametrize("reason", FAULTS)
@pytest.mark.parametrize("status", ["authenticated", "active"])
def test_a_paid_purchase_is_accepted_on_razorpays_word(client, rzp, caplog, reason, status):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.subs[sub]["status"] = status
    out = send(client, auth, sub, FAULTS[reason])
    assert out.status_code == 200 and out.json()["premium"] and out.json()["auto_renewing"]
    assert [m for m in caplog.messages if "Razorpay" in m] == [
        f"Razorpay purchase accepted: signature {reason}, mode live, subscription {status}"]


@pytest.mark.parametrize("webhook_first", [True, False])
def test_the_webhook_before_or_after_gives_the_same_access(client, rzp, webhook_first):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    steps = [lambda: hook(client, sub=sub).status_code == 204, lambda: send(client, auth, sub).json()["premium"]]
    assert all(step() for step in (steps if webhook_first else reversed(steps)))
    (_, expires, renewing, trial, source), = rows(client)
    assert renewing and trial and source == "razorpay"
    assert expires.timestamp() == rzp.subs[sub]["start_at"] + 24 * 3600


def test_a_cancelled_purchase_is_answered_and_not_renewed(client, rzp):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    client.post("/v1/me/subscription/cancel", headers=auth)
    before = rows(client)
    out = send(client, auth, sub)
    assert out.status_code == 200 and out.json()["premium"] and not out.json()["auto_renewing"]
    assert rows(client) == before


def test_a_recorded_purchase_is_never_extended_without_a_signature(client, rzp):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    before = rows(client)
    rzp.subs[sub].update(status="active", paid_count=1, current_end=in_days(30))
    assert send(client, auth, sub).status_code == 200
    assert rows(client) == before
    hook(client, sub=sub)  # Razorpay's own message does move it on
    assert rows(client) != before


def test_an_ended_purchase_is_answered_without_premium(client, rzp):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    with client.session_factory() as db:
        db.query(Subscription).one().expires_at = utc_now() - timedelta(days=1)
        db.commit()
    out = send(client, auth, sub)
    assert out.status_code == 200 and not out.json()["premium"]


def test_a_purchase_from_before_someone_became_a_test_user_is_still_answered(client, rzp, monkeypatch):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    before = rows(client)
    change(monkeypatch, "RAZORPAY_TEST_USERS", "ravi@example.com")
    assert send(client, auth, sub).status_code == 200
    assert rows(client) == before


def test_a_second_paid_mandate_is_stopped_without_a_signature_too(client, rzp):
    rzp.refuse_unpaid_cancel = True
    auth = login(client, "ravi")
    first, second = (tap(client, auth, plan=p).json()["subscription_id"] for p in ("monthly", "yearly"))
    rzp.pay(first)
    rzp.pay(second)
    assert send(client, auth, first).status_code == 200 and send(client, auth, second).status_code == 200
    assert rzp.standing() == [first]


def test_razorpay_unreachable_is_503_and_later_works(client, rzp, caplog):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    rzp.down = True
    assert send(client, auth, sub).status_code == 503 and rows(client) == []
    assert caplog.messages[-1] == ("Razorpay purchase refused (Razorpay could not be reached): signature mismatch, "
                                   "mode live, subscription not read")
    rzp.down = False
    assert send(client, auth, sub).status_code == 200


# 1. Everyone else

@pytest.mark.parametrize("signature", FAULTS.values())
@pytest.mark.parametrize("status", ["created", "pending", "halted", "paused", "cancelled", "expired", "completed"])
def test_an_unpaid_subscription_of_ones_own_gives_nothing(client, rzp, status, signature):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.subs[sub]["status"] = status
    assert send(client, auth, sub, signature).status_code == 422
    assert rows(client) == []


def test_a_good_signature_still_covers_a_status_that_lags(client, rzp, caplog):
    auth = login(client, "ravi")
    assert tap(client, auth).json()["subscription_id"] == "sub_1"
    signed = {"purchase_token": token(sub="sub_1")}
    assert client.post("/v1/me/subscription", headers=auth, json=signed).json()["premium"]
    assert not [m for m in caplog.messages if "Razorpay purchase" in m]


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize("signature", [*FAULTS.values(), GOOD])
def test_someone_elses_paid_subscription_is_refused(client, rzp, recorded, signature):
    sub = tap(client, login(client, "ravi")).json()["subscription_id"]
    rzp.pay(sub)
    if recorded:
        hook(client, sub=sub)
    before = rows(client)
    thief = login(client, "thief")
    assert send(client, thief, sub, signature).status_code == 422
    assert rows(client) == before
    assert not client.get("/v1/me/subscription", headers=thief).json()["premium"]


def test_an_unknown_subscription_is_refused(client, rzp):
    auth = login(client, "ravi")
    assert send(client, auth, "sub_Nobody1").status_code == 422


@pytest.mark.parametrize("sub_id", ["", "sub_", "plan_1", "sub_1/cancel", "sub_1?x=1", "sub_é", "sub_" + "a" * 100])
def test_a_malformed_id_never_reaches_razorpay(client, rzp, monkeypatch, sub_id):
    auth = login(client, "ravi")
    monkeypatch.setattr(razorpay, "fetch", lambda *a: pytest.fail("asked Razorpay"))
    assert send(client, auth, sub_id).status_code == 422


def test_a_paid_subscription_nobody_owns_is_refused(client, rzp):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    rzp.subs[sub]["notes"] = []
    assert send(client, auth, sub).status_code == 422


def test_a_test_payment_opens_nothing_for_someone_who_is_not_a_test_user(client, rzp, monkeypatch):
    auth = login(client, "asha")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)  # with test money, and not recorded yet
    change(monkeypatch, "RAZORPAY_TEST_USERS", "")
    assert send(client, auth, sub).status_code == 422
    assert rows(client) == []


def test_a_test_user_is_accepted_in_test_mode(client, rzp, caplog):
    auth = login(client, "asha")
    sub = tap(client, auth).json()["subscription_id"]
    assert send(client, auth, sub, "").status_code == 422
    rzp.pay(sub)
    assert send(client, auth, sub, "").json()["premium"]
    assert rows(client)[0][4] == "rzp_test"
    assert caplog.messages[-1] == "Razorpay purchase accepted: signature missing, mode test, subscription authenticated"


# 2. The log

def test_a_refusal_says_why_and_nothing_private(client, rzp, caplog):
    caplog.set_level(logging.WARNING)
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    signature = "f" * 64
    send(client, auth, sub, signature)
    client.post("/v1/me/subscription", headers=auth, json={"purchase_token": "rzp:only:three"})
    assert [m for m in caplog.messages if "Razorpay" in m] == [
        "Razorpay purchase refused (bad signature, and Razorpay does not say it is paid): signature mismatch, mode live, "
        "subscription created",
        "Razorpay purchase refused (not a Razorpay purchase): signature not checked, mode live, subscription not read"]
    for private in (signature, "pay_Secret9", sub, "ravi", "secret", "rzp_live_key"):
        assert private not in caplog.text


# 3. How long an auto-pay runs

@pytest.mark.parametrize("monthly, yearly, expected, warnings", [
    (None, None, (12, 2), 0), ("", " ", (12, 2), 0), ("1", "1", (1, 1), 0), ("120", "10", (120, 10), 0),
    ("0", "0", (12, 2), 2), ("121", "11", (12, 2), 2), ("-5", "2.5", (12, 2), 2), ("ten", "x", (12, 2), 2)])
def test_cycles_setting(monkeypatch, caplog, monthly, yearly, expected, warnings):
    listen(monkeypatch, "astrodaily.config")
    for name, value in (("RAZORPAY_MONTHLY_CYCLES", monthly), ("RAZORPAY_YEARLY_CYCLES", yearly)):
        monkeypatch.delenv(name, raising=False) if value is None else monkeypatch.setenv(name, value)
    s = Settings(_env_file=None)
    assert (s.razorpay_monthly_cycles, s.razorpay_yearly_cycles) == expected
    assert len([m for m in caplog.messages if "CYCLES" in m]) == warnings


def test_a_new_auto_pay_is_made_with_the_setting(client, rzp, monkeypatch):
    auth = login(client, "ravi")
    assert rzp.subs[tap(client, auth).json()["subscription_id"]]["total_count"] == 12
    assert rzp.subs[tap(client, auth, plan="yearly").json()["subscription_id"]]["total_count"] == 2
    change(monkeypatch, "RAZORPAY_MONTHLY_CYCLES", "6")
    assert rzp.subs[tap(client, auth).json()["subscription_id"]]["total_count"] == 6


def test_an_open_checkout_of_another_length_is_not_used_again(client, rzp, monkeypatch):
    auth = login(client, "ravi")
    change(monkeypatch, "RAZORPAY_MONTHLY_CYCLES", "120")
    old = tap(client, auth).json()["subscription_id"]
    change(monkeypatch, "RAZORPAY_MONTHLY_CYCLES", "12")
    new = tap(client, auth).json()["subscription_id"]
    assert new != old and rzp.subs[old]["status"] == "cancelled" and rzp.subs[new]["total_count"] == 12
    assert tap(client, auth).json()["subscription_id"] == new


def test_a_standing_auto_pay_keeps_its_length(client, rzp, monkeypatch):
    auth = login(client, "ravi")
    change(monkeypatch, "RAZORPAY_MONTHLY_CYCLES", "120")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    change(monkeypatch, "RAZORPAY_MONTHLY_CYCLES", "12")
    assert tap(client, auth).status_code == 409
    assert rzp.standing() == [sub] and rzp.subs[sub]["total_count"] == 120


def test_after_the_last_charge_the_period_is_kept_and_then_sold_again_without_a_trial(client, rzp):
    auth = login(client, "ravi")
    sub = tap(client, auth).json()["subscription_id"]
    rzp.pay(sub)
    hook(client, sub=sub)
    end = in_days(20)
    rzp.subs[sub].update(status="completed", paid_count=12, current_end=end)
    assert hook(client, sub=sub).status_code == 204
    me = client.get("/v1/me/subscription", headers=auth).json()
    assert me["premium"] and not me["auto_renewing"] and rows(client)[0][1].timestamp() == end
    assert tap(client, auth, trial=False).status_code == 409  # still paid for

    with client.session_factory() as db:
        db.query(Subscription).one().expires_at = utc_now() - timedelta(minutes=1)
        db.commit()
    assert client.get("/v1/me/razorpay/offer", headers=auth).json()["plans"]["monthly"]["trial_days"] is None
    assert tap(client, auth, trial=True).status_code == 409
    again = tap(client, auth, trial=False)
    assert again.status_code == 200
    new = again.json()["subscription_id"]
    assert rzp.subs[new]["start_at"] is None and rzp.subs[new]["notes"]["trial"] == "0"
    rzp.subs[new].update(status="active", paid_count=1, current_end=in_days(30))
    assert send(client, auth, new).json()["auto_renewing"]
    assert rzp.standing() == [new]


def test_an_auto_pay_of_one_charge_is_not_lost_when_nobody_reported_it(client, rzp):
    """It is completed the moment it is paid, which must not look like a checkout that died."""
    auth = login(client, "ravi")
    sub = tap(client, auth, trial=False).json()["subscription_id"]
    rzp.subs[sub].update(status="completed", paid_count=1, current_end=in_days(30))
    assert tap(client, auth, trial=False).status_code == 409
    assert client.get("/v1/me/subscription", headers=auth).json()["premium"]
    with client.session_factory() as db:
        assert db.query(RazorpayCheckout).count() == 0
