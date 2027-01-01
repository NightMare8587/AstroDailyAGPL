"""Plans, buying with the fake store, and what a free account does not get."""
from datetime import date, timedelta, timezone, datetime

import pytest

from astrodaily.billing import service
from astrodaily.billing.verify import FakeVerifier, InvalidPurchase
from astrodaily.config import get_settings
from astrodaily.horoscope import service as horoscope
from astrodaily.models import Place, Subscription, User
from test_daily_text import login, profile  # the signed-in user and birth profile helpers

TOKEN = "fake:monthly:paid:abc12345"


@pytest.fixture
def api(client):
    with client.session_factory() as db:
        db.add(Place(id=1273294, name="Delhi", name_hi="दिल्ली", state="Delhi", district="Central Delhi",
                     country_code="IN", latitude=28.65195, longitude=77.23149, population=11034555,
                     timezone="Asia/Kolkata"))
        db.commit()
    return client


@pytest.fixture
def paywall(monkeypatch):
    """The real free limits (the other tests run with everything free)."""
    monkeypatch.setenv("DAILY_HOROSCOPE_REQUIRES_PREMIUM", "true")
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "5")
    monkeypatch.setenv("FREE_CALENDAR_DAYS_AHEAD", "1")
    get_settings.cache_clear()


@pytest.fixture
def fake_store(monkeypatch):
    monkeypatch.setenv("BILLING_PROVIDER", "fake")
    get_settings.cache_clear()


def buy(api, h, product="monthly", token=TOKEN):
    return api.post("/v1/me/subscription", headers=h, json={"product_id": product, "purchase_token": token})


def today():
    return horoscope.today_in("Asia/Kolkata")


# ---------------------------------------------------------------- plans and buying

def test_plans_are_public_and_say_which_store_is_on(api):
    r = api.get("/v1/plans")
    assert r.status_code == 200 and r.json()["provider"] == "none"
    assert {p["id"]: (p["price_inr"], p["trial_days"]) for p in r.json()["plans"]} == {"monthly": (49, 7), "yearly": (399, 7)}


def test_the_prices_and_trial_days_are_settings(api, monkeypatch):
    monkeypatch.setenv("PLAN_MONTHLY_PRICE_INR", "59")
    monkeypatch.setenv("PLAN_YEARLY_PRICE_INR", "499")
    monkeypatch.setenv("PLAN_TRIAL_DAYS", "0")
    get_settings.cache_clear()
    plans = {p["id"]: (p["price_inr"], p["trial_days"]) for p in api.get("/v1/plans").json()["plans"]}
    assert plans == {"monthly": (59, 0), "yearly": (499, 0)}


def test_nothing_can_be_bought_without_a_store(api):
    h = login(api)
    assert buy(api, h).status_code == 503
    assert api.get("/v1/me/subscription", headers=h).json() == {
        "premium": False, "plan": None, "expires_at": None, "auto_renewing": False, "trial": False, "source": None,
        "provider": "none", "renewal_price": None}
    assert api.post("/v1/me/subscription/fake/cancel", headers=h).status_code == 404  # test-only calls do not exist
    assert api.post("/v1/me/subscription/fake/expire", headers=h).status_code == 404


def test_buying_needs_login(api, fake_store):
    assert api.get("/v1/me/subscription").status_code == 401
    assert api.post("/v1/me/subscription", json={"product_id": "monthly", "purchase_token": TOKEN}).status_code == 401


def test_a_fake_purchase_makes_the_account_premium_until_it_expires(api, fake_store):
    h = login(api)
    r = buy(api, h)
    assert r.status_code == 200
    d = r.json()
    assert d["premium"] and d["plan"] == "monthly" and d["auto_renewing"] and not d["trial"] and d["provider"] == "fake"
    left = datetime.fromisoformat(d["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(days=29) < left <= timedelta(days=30)
    assert api.get("/v1/me/subscription", headers=h).json()["premium"] is True
    assert buy(api, h).json()["premium"]  # the same token again is not a second purchase
    with api.session_factory() as db:
        assert db.query(Subscription).count() == 1


def test_a_trial_lasts_seven_days_and_yearly_a_year(api, fake_store):
    h = login(api)
    d = buy(api, h, "monthly", "fake:monthly:trial:t1111111").json()
    assert d["trial"] and (datetime.fromisoformat(d["expires_at"]) - datetime.now(timezone.utc)) < timedelta(days=7, seconds=5)
    h2 = login(api, "bob")
    y = buy(api, h2, "yearly", "fake:yearly:paid:y1111111").json()
    assert (datetime.fromisoformat(y["expires_at"]) - datetime.now(timezone.utc)) > timedelta(days=364)


@pytest.mark.parametrize("product,token", [
    ("monthly", "not-a-store-token"), ("monthly", "fake:yearly:paid:abc12345"), ("monthly", "fake:monthly:free:abc12345"),
    ("monthly", "real:monthly:paid:abc12345"),
])
def test_a_purchase_the_store_does_not_know_is_refused(api, fake_store, product, token):
    h = login(api)
    assert buy(api, h, product, token).status_code == 422
    assert api.get("/v1/me/subscription", headers=h).json()["premium"] is False


def test_unknown_plan_and_short_token_are_rejected(api, fake_store):
    h = login(api)
    assert api.post("/v1/me/subscription", headers=h, json={"product_id": "lifetime", "purchase_token": TOKEN}).status_code == 422
    assert api.post("/v1/me/subscription", headers=h, json={"product_id": "monthly", "purchase_token": "x"}).status_code == 422


def test_a_token_cannot_be_shared_between_accounts(api, fake_store):
    assert buy(api, login(api, "alice")).status_code == 200
    h2 = login(api, "bob")
    assert buy(api, h2).status_code == 409
    assert api.get("/v1/me/subscription", headers=h2).json()["premium"] is False


def test_cancelling_keeps_access_to_the_end_of_the_period(api, fake_store):
    h = login(api)
    buy(api, h)
    d = api.post("/v1/me/subscription/fake/cancel", headers=h).json()
    assert d["premium"] is True and d["auto_renewing"] is False and d["expires_at"]


def test_cancel_without_a_subscription_is_a_404(api, fake_store):
    assert api.post("/v1/me/subscription/fake/cancel", headers=login(api)).status_code == 404


def test_expiry_ends_premium(api, fake_store):
    h = login(api)
    buy(api, h)
    d = api.post("/v1/me/subscription/fake/expire", headers=h).json()
    assert d["premium"] is False and d["expires_at"] is None


def test_premium_is_decided_by_dates_and_refunds(api):
    with api.session_factory() as db:
        u = User(google_sub="s1", email="s1@example.com")
        db.add(u)
        db.flush()
        now = datetime(2027, 1, 10, tzinfo=timezone.utc)
        db.add(Subscription(user_id=u.id, product_id="monthly", source="fake", purchase_token="fake:monthly:paid:one11111",
                            expires_at=now + timedelta(days=3)))
        db.commit()
        db.refresh(u)
        assert service.is_premium(u, now) and not service.is_premium(u, now + timedelta(days=3, seconds=1))
        u.subscriptions[0].revoked_at = now  # a refund ends it at once
        assert not service.is_premium(u, now)
        assert not service.is_premium(None)


def test_the_fake_store_only_believes_its_own_tokens():
    v = FakeVerifier()
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert v.verify("monthly", "fake:monthly:trial:xx", now).trial
    with pytest.raises(InvalidPurchase):
        v.verify("monthly", "fake:monthly", now)


def test_export_lists_subscriptions_without_the_token(api, fake_store):
    h = login(api)
    buy(api, h)
    exp = api.get("/v1/me/export", headers=h)
    assert TOKEN not in exp.text
    s = exp.json()["subscriptions"]
    assert len(s) == 1 and s[0]["product_id"] == "monthly" and s[0]["source"] == "fake"


def test_deleting_the_account_removes_subscriptions(api, fake_store):
    h = login(api)
    buy(api, h)
    assert api.delete("/v1/me", headers=h).status_code == 204
    with api.session_factory() as db:
        assert db.query(Subscription).count() == 0


# ---------------------------------------------------------------- what free accounts get

def test_chat_limit_is_5_for_free_and_none_for_premium(api, fake_store, paywall):
    h = login(api)
    with api.session_factory() as db:
        user = db.query(User).one()
        assert service.chat_limit(user) == 5
    buy(api, h)
    with api.session_factory() as db:
        user = db.query(User).one()
        assert service.chat_limit(user) is None and service.chat_topic_limit(user) is None


def test_free_account_sees_today_and_tomorrow_but_not_the_days_after(api, paywall):
    h = login(api)
    profile(api, h)
    for d in (today(), today() + timedelta(days=1)):
        assert api.get("/v1/me/horoscope", headers=h, params={"date": d.isoformat()}).status_code == 200
    late = api.get("/v1/me/horoscope", headers=h, params={"date": (today() + timedelta(days=2)).isoformat()})
    assert late.status_code == 402 and late.json()["detail"] == "premium_required"
    past = api.get("/v1/me/horoscope", headers=h, params={"date": (today() - timedelta(days=30)).isoformat()})
    assert past.status_code == 200  # looking back is free


@pytest.mark.parametrize("open_start", [False, True])
def test_free_card_shows_only_rahu_kaal_while_best_time_stays_locked(api, paywall, monkeypatch, open_start):
    if open_start:
        monkeypatch.setenv("OPEN_START_FROM", "2000-01-01T00:00:00Z")
        get_settings.cache_clear()
    h = login(api)
    profile(api, h)
    assert api.get("/v1/me", headers=h).json()["open_start"] is open_start
    c = api.get("/v1/me/horoscope", headers=h, params={"lang": "hi"}).json()
    assert c["score"] and c["dos"] and c["windows_locked"] is True
    assert c["windows"] == {"best": [], "avoid": []}
    assert c["rahu_kaal"].keys() == {"start", "end"}
    assert datetime.fromisoformat(c["rahu_kaal"]["start"]) < datetime.fromisoformat(c["rahu_kaal"]["end"])
    assert all(card["kind"] != "good_time" for card in c["daily_cards"])


def test_premium_card_has_the_times_and_any_day(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    buy(api, h)
    c = api.get("/v1/me/horoscope", headers=h).json()
    assert c["windows_locked"] is False and c["windows"]["best"] and c["windows"]["avoid"]
    rahu = next(w for w in c["windows"]["avoid"] if w["label"] == "Rahu Kaal")
    assert c["rahu_kaal"] == {key: rahu[key] for key in ("start", "end")}
    assert any(w["label"] != "Rahu Kaal" for w in c["windows"]["avoid"])
    assert api.get("/v1/me/horoscope", headers=h,
                   params={"date": (today() + timedelta(days=40)).isoformat()}).status_code == 200


def test_card_without_a_calculated_rahu_kaal_returns_null(api, paywall, monkeypatch):
    from astrodaily.api import horoscope_routes

    h = login(api)
    profile(api, h)
    profile_card = horoscope_routes._profile_card

    def no_avoid_windows(*args):
        card = profile_card(*args)
        return {**card, "windows": {**card["windows"], "avoid": []}}

    monkeypatch.setattr(horoscope_routes, "_profile_card", no_avoid_windows)
    response = api.get("/v1/me/horoscope", headers=h)
    assert response.status_code == 200, response.text
    assert response.json()["rahu_kaal"] is None


def test_the_profile_card_route_has_the_same_limits(api, paywall):
    h = login(api)
    pid = profile(api, h)["id"]
    ok = api.get(f"/v1/profiles/{pid}/horoscope", headers=h)
    assert ok.status_code == 200 and ok.json()["windows_locked"] is True
    far = api.get(f"/v1/profiles/{pid}/horoscope", headers=h, params={"date": (today() + timedelta(days=5)).isoformat()})
    assert far.status_code == 402


LONG_TEXT = ("A steady morning helps you. Money talks stay calm today. Evening favours family. "
             "Keep spending light. Rest well tonight.")


def _with_llm(reply_text):
    from astrodaily.api.daily_text_routes import get_daily_llm_client
    from astrodaily.main import app
    from test_daily_text import FakeLlm
    app.dependency_overrides[get_daily_llm_client] = lambda: FakeLlm(reply_text)
    return lambda: app.dependency_overrides.pop(get_daily_llm_client, None)


def test_a_free_account_gets_only_the_opening_of_the_written_horoscope(api, fake_store, paywall):
    undo = _with_llm(LONG_TEXT)
    try:
        h = login(api)
        profile(api, h)
        r = api.get("/v1/me/horoscope/text", headers=h)
        assert r.status_code == 200 and r.json()["locked"] is True
        assert r.json()["text"] == "A steady morning helps you. Money talks stay calm today."
        assert "Evening" not in r.text  # the rest is never sent
        buy(api, h)
        full = api.get("/v1/me/horoscope/text", headers=h).json()
        assert full["locked"] is False and full["text"] == LONG_TEXT
    finally:
        undo()


def test_the_preview_of_a_short_text_never_gives_all_of_it():
    from astrodaily.horoscope.daily_text import preview
    assert preview("One. Two. Three.") == "One. Two."
    assert preview("One. Two.") == "One."
    assert preview("A single long sentence with quite a few words in it") != "A single long sentence with quite a few words in it"
    assert preview("पहला वाक्य। दूसरा वाक्य। तीसरा वाक्य।") == "पहला वाक्य। दूसरा वाक्य।"


def test_a_free_account_reads_one_planet_card_and_sees_the_others_locked(api, fake_store, paywall):
    from test_planet_cards import reply
    undo = _with_llm(reply())
    try:
        h = login(api)
        profile(api, h)
        r = api.get("/v1/me/horoscope/planets", headers=h)
        assert r.status_code == 200
        cards = {c["area"]: c for c in r.json()["cards"]}
        assert len(cards) == 5
        assert cards["career"]["locked"] is False and cards["career"]["message"] and cards["career"]["planet"] == "Saturn"
        assert cards["relationships"]["locked"] is True  # Love is locked on Today, and here too
        for area, c in cards.items():
            if area != "career":
                assert c["locked"] is True and c["message"] == "" and c["headline"] == "" and c["meaning"] is None
                assert c["planet"] and c["sign"]["number"] and c["score"] == 0
        buy(api, h)
        assert all(not c["locked"] and c["message"] for c in api.get("/v1/me/horoscope/planets", headers=h).json()["cards"])
    finally:
        undo()


def test_a_written_horoscope_saved_during_a_subscription_shows_only_the_opening_after_it_ends(api, fake_store, paywall):
    undo = _with_llm(LONG_TEXT)
    try:
        h = login(api)
        profile(api, h)
        buy(api, h)
        assert api.get("/v1/me/horoscope/text", headers=h).json()["text"] == LONG_TEXT
        api.post("/v1/me/subscription/fake/expire", headers=h)
        r = api.get("/v1/me/horoscope/text", headers=h)
        assert r.status_code == 200 and r.json()["locked"] is True and "Evening" not in r.text
    finally:
        undo()


def test_month_for_a_free_account_locks_the_days_after_tomorrow(api, paywall):
    from astrodaily.horoscope import rules
    h = login(api)
    profile(api, h)
    t = today()
    r = api.get("/v1/me/horoscope/month", headers=h, params={"month": f"{t.year}-{t.month:02d}"}).json()
    by_day = {date.fromisoformat(d["date"]): d for d in r["days"]}
    for day, d in by_day.items():
        expected_special = rules.SPECIAL_TITHI_DAYS[d["tithi"]][0] if d["tithi"] in rules.SPECIAL_TITHI_DAYS else None
        assert d["special"] == expected_special
        if day > t + timedelta(days=1):
            assert d["locked"] is True and d["score"] == 0 and d["tithi"] >= 1 and d["tithi_name"]["en"]
        else:
            assert d["locked"] is False and 1 <= d["score"] <= 5


def test_locked_days_carry_special_tithi_without_score(api, paywall):
    from astrodaily.horoscope import rules
    h = login(api)
    profile(api, h)
    r = api.get("/v1/me/horoscope/month", headers=h, params={"month": "2027-11"}).json()
    days = r["days"]
    assert all(d["locked"] is True and d["score"] == 0 for d in days)
    specials = [d for d in days if d["special"] is not None]
    assert any(d["special"] == "special_ekadashi" for d in specials)
    assert any(d["special"] == "special_purnima" for d in specials)
    for d in days:
        expected = rules.SPECIAL_TITHI_DAYS[d["tithi"]][0] if d["tithi"] in rules.SPECIAL_TITHI_DAYS else None
        assert d["special"] == expected and d["score"] == 0 and d["locked"] is True


def test_month_for_a_premium_account_has_no_locks(api, fake_store, paywall):
    h = login(api)
    profile(api, h)
    buy(api, h)
    t = today()
    r = api.get("/v1/me/horoscope/month", headers=h, params={"month": f"{t.year}-{t.month:02d}"}).json()
    assert not any(d["locked"] for d in r["days"]) and all(1 <= d["score"] <= 5 for d in r["days"])


def test_far_future_month_is_locked_for_free_but_the_festivals_still_show(api, paywall):
    h = login(api)
    profile(api, h)
    r = api.get("/v1/me/horoscope/month", headers=h, params={"month": "2027-11"}).json()
    assert all(d["locked"] for d in r["days"])
    diwali = [d for d in r["days"] if d["festivals"]]
    assert diwali and all(f["en"] and f["hi"] for d in diwali for f in d["festivals"])


def test_widget_and_daily_push_leave_out_the_times_for_free_accounts(api, fake_store, paywall):
    from astrodaily.notify.message import daily_push
    h = login(api)
    profile(api, h)
    w = api.get("/v1/me/horoscope/widget", headers=h).json()
    assert w["best_window"] is None and w["avoid_window"] is None and w["headline"]
    buy(api, h)
    assert api.get("/v1/me/horoscope/widget", headers=h).json()["best_window"] is not None
    card = {"date": date(2026, 11, 28), "score": 4, "location": {"timezone": "Asia/Kolkata"},
            "dos": [{"text": "A steady day.", "reason": ""}],
            "windows": {"best": [{"start": datetime(2026, 11, 28, 4, 45, tzinfo=timezone.utc),
                                  "end": datetime(2026, 11, 28, 5, 30, tzinfo=timezone.utc)}]}}
    at = datetime(2026, 11, 28, 1, 0, tzinfo=timezone.utc)
    assert "Best time" in daily_push(card, "en", now=at).body
    assert daily_push(card, "en", now=at, with_window=False).body == "A steady day."


def test_free_chat_stops_at_the_free_limit_and_premium_goes_on(api, fake_store, paywall, monkeypatch):
    from test_chat import FakeLlm, convo, say, use_llm
    h = login(api)
    profile(api, h)
    use_llm(FakeLlm())
    cid = convo(api, h)
    left = [say(api, h, cid).json()["remaining_today"] for _ in range(5)]
    assert left == [4, 3, 2, 1, 0]
    assert say(api, h, cid).status_code == 429
    buy(api, h)
    assert say(api, h, cid).json()["remaining_today"] == 999  # no daily limit for premium; still a number for old apps
