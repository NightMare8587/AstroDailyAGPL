"""The name UPI apps show for a Razorpay payment: /v1/plans sends it only to people who are offered Razorpay."""
import pytest

from astrodaily.config import get_settings
from test_daily_text import login
from test_razorpay import rzp, testers  # noqa: F401  (fixtures)

NAME = "Asha Verma"


def receiver(client, monkeypatch, name, query="?gateways=razorpay", **kw):
    monkeypatch.setenv("UPI_RECEIVER_NAME", name)
    get_settings.cache_clear()
    r = client.get(f"/v1/plans{query}", **kw)
    assert r.status_code == 200 and "upi_receiver" in r.json()
    return r.json()["provider"], r.json()["upi_receiver"]


@pytest.mark.parametrize("name, sent", [
    (NAME, NAME), (f"  {NAME}\n", NAME), ("x" * 60, "x" * 60),
    ("", None), ("   ", None), ("x" * 61, None), ("Asha\nVerma", None), ("Asha\r\nVerma", None),
])
def test_razorpay_sends_the_name(client, rzp, monkeypatch, name, sent):  # noqa: F811
    assert receiver(client, monkeypatch, name) == ("razorpay", sent)


def test_without_the_setting_there_is_no_name(client, rzp, monkeypatch):  # noqa: F811
    monkeypatch.delenv("UPI_RECEIVER_NAME", raising=False)
    get_settings.cache_clear()
    assert client.get("/v1/plans?gateways=razorpay").json()["upi_receiver"] is None


@pytest.mark.parametrize("name", [NAME, ""])
@pytest.mark.parametrize("provider", ["google", "fake", "none"])
def test_other_providers_never_send_it(client, monkeypatch, provider, name):
    monkeypatch.setenv("BILLING_PROVIDER", provider)
    assert receiver(client, monkeypatch, name) == (provider, None)


def test_an_app_that_cannot_open_razorpay_does_not_get_it(client, rzp, monkeypatch):  # noqa: F811
    assert receiver(client, monkeypatch, NAME, query="") == ("none", None)
    monkeypatch.setenv("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "{}")
    assert receiver(client, monkeypatch, NAME, query="") == ("google", None)


def test_only_the_test_user_gets_it_while_play_sells(client, testers, monkeypatch):  # noqa: F811
    assert receiver(client, monkeypatch, NAME, headers=login(client, "asha")) == ("razorpay", NAME)
    assert receiver(client, monkeypatch, "", headers=login(client, "asha")) == ("razorpay", None)
    assert receiver(client, monkeypatch, NAME, headers=login(client, "ravi")) == ("google", None)
