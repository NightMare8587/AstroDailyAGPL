"""PREMIUM_EMAILS: free Premium by sign-in e-mail. It opens what is paid and is never taken for a purchase."""
import logging
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from astrodaily.billing import razorpay, service
from astrodaily.billing.service import is_premium
from astrodaily.billing.verify import StoreUnavailable, utc_now
from astrodaily.config import FOREVER, Settings, get_settings
from astrodaily.models import RazorpayCheckout, Subscription, User
from astrodaily.notify import offers
from test_daily_text import login
from test_notifications import IST, FakeSender, db, mk  # noqa: F401
from test_razorpay import buy, hook, rzp, start, token  # noqa: F401
from test_razorpay_one_mandate import ManySubscriptions, confirm, tap

ME = "alice@example.com"  # who login() signs in
SUBSCRIPTION = "/v1/me/subscription"


def listed(monkeypatch, value):
    monkeypatch.setenv("PREMIUM_EMAILS", value)
    get_settings.cache_clear()


def person(email=ME, verified=True):
    return User(email=email, email_verified=verified, subscriptions=[])


def status(client, auth):
    return client.get(SUBSCRIPTION, headers=auth).json()


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("PREMIUM_EMAILS", raising=False)
    clean = Settings(_env_file=None)  # neither a local .env nor the environment
    monkeypatch.setattr(service, "get_settings", lambda: clean)
    assert clean.premium_until == {}
    assert not is_premium(person())


@pytest.mark.parametrize("value", [
    f'"{ME}, b@example.com:2027-03-31"', f"'{ME}, b@example.com:2027-03-31'",
    f"“{ME}, b@example.com:2027-03-31”", f"‘{ME}, b@example.com:2027-03-31’",
    f'"{ME}", "b@example.com:2027-03-31"', f"'{ME}' ; “b@example.com”:‘2027-03-31’",
    f' " {ME} " , b@example.com:"2027-03-31" ',
])
def test_quotes_do_not_matter(value):
    until = Settings(premium_emails=value).premium_until
    assert until == {ME: FOREVER, "b@example.com": datetime(2027, 3, 31, 23, 59, 59, 999999, IST)}


@pytest.mark.parametrize("value", ["", '""', "''", " , ; "])
def test_nothing_but_quotes_and_separators_is_off_without_a_warning(monkeypatch, caplog, value):
    monkeypatch.setattr(logging.getLogger("astrodaily.config"), "disabled", False)
    with caplog.at_level(logging.WARNING):
        assert Settings(premium_emails=value).premium_until == {}
    assert "PREMIUM_EMAILS" not in caplog.text


def test_blanks_are_not_counted_in_a_position(monkeypatch, caplog):
    monkeypatch.setattr(logging.getLogger("astrodaily.config"), "disabled", False)
    with caplog.at_level(logging.WARNING):
        Settings(premium_emails=f'{ME},,"", \n bad')
    assert "entry 2 " in caplog.text


@pytest.mark.parametrize("value", [ME, "  ALICE@Example.COM  ", f"b@example.com;\n{ME} ,", f"b@example.com\r\n{ME}"])
def test_a_listed_address_is_premium(monkeypatch, value):
    listed(monkeypatch, value)
    assert is_premium(person()) and is_premium(person("Alice@Example.com"))
    assert not is_premium(person("someone@example.com"))


def test_an_unverified_address_is_not(monkeypatch):
    listed(monkeypatch, ME)
    assert not is_premium(person(verified=False))


def test_a_date_lasts_to_the_end_of_that_day_in_india(monkeypatch):
    listed(monkeypatch, f"{ME} : 2027-03-31")
    midnight = datetime(2027, 4, 1, tzinfo=IST).astimezone(timezone.utc)
    assert is_premium(person(), datetime(2027, 3, 31, 0, 0, tzinfo=IST))
    assert is_premium(person(), midnight - timedelta(seconds=1))
    assert not is_premium(person(), midnight)
    assert not is_premium(person(), midnight + timedelta(seconds=1))


@pytest.mark.parametrize("bad", ["secretname", "secretname@", "@example.com", "secret name@example.com",
                                 "secret@example.com other@example.com", 'sec"ret@example.com',
                                 "secret@example.com:", "secret@example.com:soon", "secret@example.com:2027-02-30",
                                 "secret@example.com:31-03-2027", "secret@example.com:20270331",
                                 "secret@example.com:2027-03-31:x"])
def test_a_bad_entry_is_skipped_and_its_text_never_logged(monkeypatch, caplog, bad):
    monkeypatch.setattr(logging.getLogger("astrodaily.config"), "disabled", False)
    listed(monkeypatch, f"{ME}, {bad}, b@example.com")
    with caplog.at_level(logging.WARNING):
        assert set(get_settings().premium_until) == {ME, "b@example.com"}
    assert "entry 2 " in caplog.text
    assert "secret" not in caplog.text and "example.com" not in caplog.text


def test_the_list_is_not_in_the_settings_printout():
    assert ME not in repr(Settings(premium_emails=ME))


@pytest.mark.parametrize("value,until", [
    (f"{ME}:2027-01-01, {ME}:2027-03-31, {ME}:2027-02-01", datetime(2027, 3, 31, 23, 59, 59, 999999, IST)),
    (f"{ME}, {ME.upper()}:2027-01-01", FOREVER),
    (f"{ME}:2027-01-01, {ME}", FOREVER),
])
def test_the_longest_of_two_entries_wins(value, until):
    assert Settings(premium_emails=value).premium_until == {ME: until}


def test_extreme_dates_do_not_break_anything(monkeypatch):
    listed(monkeypatch, f"{ME}:9999-12-31, b@example.com:0001-01-01")
    assert is_premium(person()) and not is_premium(person("b@example.com"))


def test_a_listed_account_is_unlocked_from_the_hard_paywall_and_locked_again_when_removed(client, monkeypatch):
    monkeypatch.setenv("HARD_PAYWALL_FROM", (utc_now() - timedelta(hours=1)).isoformat())
    listed(monkeypatch, ME)
    auth = login(client)
    assert client.get("/v1/me", headers=auth).json()["locked"] is False
    assert client.get("/v1/me/muhurta?task=job", headers=auth).status_code != 402
    listed(monkeypatch, "")
    assert client.get("/v1/me", headers=auth).json()["locked"] is True
    assert client.get("/v1/me/muhurta?task=job", headers=auth).status_code == 402


def test_the_app_is_told_premium_without_a_purchase(client, monkeypatch):
    auth = login(client)
    plain = {"premium": True, "plan": None, "expires_at": None, "auto_renewing": False, "trial": False, "source": None,
             "provider": "none", "renewal_price": None}
    listed(monkeypatch, ME)
    assert status(client, auth) == plain
    monkeypatch.setattr(service, "utc_now", lambda: datetime(2027, 1, 1, tzinfo=timezone.utc))
    listed(monkeypatch, f"{ME}:2027-03-31")
    out = status(client, auth)
    assert datetime.fromisoformat(out.pop("expires_at")) == datetime(2027, 3, 31, 23, 59, 59, tzinfo=IST)
    plain.pop("expires_at")
    assert out == plain
    monkeypatch.setattr(service, "utc_now", lambda: datetime(2027, 4, 1, tzinfo=IST))
    assert status(client, auth)["premium"] is False


def test_a_listed_person_who_pays_already_sees_it_and_can_cancel(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    assert buy(client, auth, rzp).status_code == 200
    paid = status(client, auth)
    listed(monkeypatch, ME)
    assert status(client, auth) == paid  # it renews, so it is shown as before
    out = client.post("/v1/me/subscription/cancel", headers=auth)
    assert out.status_code == 200 and rzp.entity["status"] == "cancelled"
    # nothing renews any more and the list lasts longer: no end date is announced
    assert out.json()["premium"] and out.json()["expires_at"] is None and out.json()["source"] is None
    listed(monkeypatch, f"{ME}:2000-01-01")
    assert status(client, auth)["source"] == "razorpay"


def test_a_cancelled_purchase_that_outlasts_the_list_is_shown(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    buy(client, auth, rzp)
    with client.session_factory() as s:
        row = s.scalar(select(Subscription))
        row.expires_at, row.auto_renewing = utc_now() + timedelta(days=400), False
        s.commit()
    listed(monkeypatch, f"{ME}:{(utc_now() + timedelta(days=30)).date()}")
    assert status(client, auth)["source"] == "razorpay" and status(client, auth)["plan"] == "monthly"


def test_checkout_is_refused_and_no_mandate_is_cancelled(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    buy(client, auth, rzp)
    with client.session_factory() as s:
        s.scalar(select(Subscription)).expires_at = utc_now() - timedelta(days=1)  # a mandate that stopped paying
        s.commit()
    listed(monkeypatch, ME)
    calls = len(rzp.calls)
    assert start(client, auth, trial=False).status_code == 409
    with client.session_factory() as s:
        with pytest.raises(razorpay.AlreadyPaid):  # also past the route's own check
            razorpay.open_checkout(s, s.scalar(select(User)), "monthly", False, utc_now(), False)
        assert s.scalar(select(Subscription)).auto_renewing
        assert s.scalar(select(RazorpayCheckout)) is None
    assert len(rzp.calls) == calls


def test_a_payment_that_could_not_be_finished_still_fails_for_a_listed_person(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    assert start(client, auth).status_code == 200
    rzp.entity["status"] = "authenticated"
    listed(monkeypatch, ME)

    def down(*args, **kwargs):
        raise StoreUnavailable("down")

    monkeypatch.setattr(razorpay, "apply", down)
    r = client.post(SUBSCRIPTION, headers=auth, json={"purchase_token": token()})
    assert r.status_code == 503


def test_a_recorded_purchase_is_confirmed_though_the_second_mandate_still_stands(client, monkeypatch):
    for name, value in {"BILLING_PROVIDER": "razorpay", "RAZORPAY_KEY_ID": "rzp_test_key", "RAZORPAY_KEY_SECRET": "secret",
                        "RAZORPAY_PLAN_ID_MONTHLY": "plan_month", "RAZORPAY_PLAN_ID_YEARLY": "plan_year"}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    fake = ManySubscriptions()
    fake.refuse_unpaid_cancel = True
    monkeypatch.setattr(razorpay.requests, "request", fake)
    auth = login(client)
    first, second = (tap(client, auth, plan=p).json()["subscription_id"] for p in ("monthly", "yearly"))
    fake.pay(first)
    fake.pay(second)
    assert confirm(client, auth, first).status_code == 200
    listed(monkeypatch, ME)
    fake.refuse_cancel = True  # the second one cannot be stopped just now
    assert confirm(client, auth, second).status_code == 200
    assert fake.standing() == [first, second]
    with client.session_factory() as s:
        assert {r.purchase_token for r in s.scalars(select(Subscription))} == {first, second}


def test_a_renewal_of_a_listed_person_is_still_recorded(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    buy(client, auth, rzp)
    listed(monkeypatch, ME)

    def expires():
        with client.session_factory() as s:
            return service.aware(s.scalar(select(Subscription)).expires_at)

    before = expires()
    end = (utc_now() + timedelta(days=31)).replace(microsecond=0)
    rzp.entity.update(status="active", paid_count=1, current_end=int(end.timestamp()))
    assert hook(client).status_code == 204
    assert expires() == end + timedelta(hours=get_settings().razorpay_grace_hours) and expires() > before


def test_being_listed_does_not_use_up_the_trial(client, rzp, monkeypatch):  # noqa: F811
    auth = login(client)
    listed(monkeypatch, ME)
    assert status(client, auth)["premium"] is True
    assert start(client, auth).status_code == 409
    listed(monkeypatch, "")
    assert status(client, auth)["premium"] is False
    assert client.get("/v1/me/razorpay/offer", headers=auth).json()["plans"]["monthly"]["trial_days"] == 1
    out = buy(client, auth, rzp)  # a trial checkout, paid and confirmed
    assert out.status_code == 200 and out.json()["premium"] and out.json()["trial"]
    assert rzp.entity["notes"]["trial"] == "1"


def test_a_listed_person_gets_no_offers(db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OFFERS_LIVE", "true")
    user = mk(db)
    user.email_verified = True
    sunday = datetime(2025, 11, 9, 18, 5, tzinfo=IST)
    user.created_at = sunday - timedelta(days=10)
    db.commit()
    listed(monkeypatch, user.email)
    sender = FakeSender()
    assert offers.run_offers_once(db, sender, now=sunday).sent == 0 and not sender.calls
    listed(monkeypatch, "")
    assert offers.run_offers_once(db, sender, now=sunday).sent == 1
