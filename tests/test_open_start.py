"""Build 26 account cohorts, the first answer, and the shared local-day allowance."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from astrodaily.api import chat_routes, decision_routes
from astrodaily.chat import service as chat
from astrodaily.config import get_settings
from astrodaily.models import ChatUsage, Place, Subscription, User
from test_chat import FakeLlm, api, convo, login, profile, say, use_llm  # noqa: F401
from test_dhruv_quiet import started

UTC = timezone.utc
LOCK_FROM = datetime(2026, 12, 29, 14, 52, 18, tzinfo=UTC)
OPEN_FROM = datetime(2026, 12, 31, tzinfo=UTC)
DECISION = "/v1/me/decision"


def switches(monkeypatch, opened=OPEN_FROM, early=True):
    monkeypatch.setenv("HARD_PAYWALL_FROM", LOCK_FROM.isoformat())
    monkeypatch.setenv("OPEN_START_FROM", opened.isoformat() if opened else "")
    monkeypatch.setenv("EARLY_PAYWALL", str(early))
    get_settings.cache_clear()


def account(api, created_at, sub="alice", zone=None, state=None):
    headers = login(api, sub)
    profile(api, headers)
    with api.session_factory() as db:
        user = db.scalar(select(User).where(User.google_sub == sub))
        user.created_at = created_at
        if zone is not None:
            # Home and birth are deliberately different in the New York case.
            home = db.get(Place, 1273294)
            if zone != home.timezone:
                home = Place(id=5128581, name="New York", country_code="US", latitude=40.71, longitude=-74.0,
                             population=8000000, timezone=zone)
                db.add(home)
                db.flush()
            user.home_place = home
        if state is not None:
            expires = datetime.now(UTC) + (timedelta(days=-1) if state == "expired" else timedelta(days=7))
            db.add(Subscription(user_id=user.id, source="fake", product_id="monthly", purchase_token=f"test-{sub}",
                                trial=state in ("trial", "cancelled_trial"), auto_renewing=state != "cancelled_trial",
                                expires_at=expires))
        db.commit()
    return headers


def flags(body):
    return tuple(body[key] for key in ("hard_paywall", "locked", "open_start", "early_paywall"))


def test_switch_off_keeps_legacy_lock_and_rolling_limits(api, monkeypatch):
    switches(monkeypatch, None)
    monkeypatch.setenv("CHAT_FREE_DAILY_MESSAGE_LIMIT", "1")
    monkeypatch.setenv("CHAT_FREE_TOPIC_MESSAGE_LIMIT", "1")
    get_settings.cache_clear()
    old = account(api, LOCK_FROM - timedelta(seconds=1), "old")
    assert flags(api.get("/v1/me", headers=old).json()) == (False, False, False, False)
    assert api.get(DECISION, headers=old).status_code == 404

    newer = account(api, OPEN_FROM, "newer")
    assert flags(api.get("/v1/me", headers=newer).json()) == (True, True, False, False)
    assert api.get(DECISION, headers=newer).json() == {"locked": True, "answer": None}
    assert api.get("/v1/chat/conversations", headers=newer).status_code == 402

    # Ungate with the legacy switch and exercise the old split limits on this same account.
    monkeypatch.delenv("HARD_PAYWALL_FROM")
    get_settings.cache_clear()
    use_llm(FakeLlm())
    main = convo(api, newer)
    topic = convo(api, newer, topic="today")
    with api.session_factory() as db:
        user = db.scalar(select(User).where(User.google_sub == "newer"))
        db.add(ChatUsage(user_id=user.id, created_at=datetime.now(UTC) - timedelta(hours=2), topic=False))
        db.commit()
    blocked = say(api, newer, main)
    assert blocked.status_code == 429 and "limit_kind" not in blocked.json()
    assert say(api, newer, topic).json()["remaining_today"] == 0


def test_enable_unlocks_gated_accounts_and_keeps_separate_cohorts(api, monkeypatch):
    switches(monkeypatch, None)
    before = account(api, LOCK_FROM - timedelta(seconds=1), "before")
    between = account(api, LOCK_FROM, "between")
    after = account(api, OPEN_FROM, "after")
    assert api.get(DECISION, headers=between).status_code == 200
    assert api.get("/v1/chat/conversations", headers=between).status_code == 402
    switches(monkeypatch)
    moment = datetime.now(UTC)
    with api.session_factory() as db:
        users = {user.google_sub: user for user in db.scalars(select(User))}
        assert users["between"].paywall_gated_at is not None
        assert chat.local_allowance(users["before"], moment) is None
        assert chat.local_allowance(users["between"], moment).cap == 1
    for headers in (before, between):
        assert flags(api.get("/v1/me", headers=headers).json()) == (False, False, False, False)
        assert api.get(DECISION, headers=headers).status_code == 404
    assert api.get("/v1/chat/conversations", headers=between).status_code == 200
    assert flags(api.get("/v1/me", headers=after).json()) == (False, False, True, True)
    assert api.get(DECISION, headers=after).json() == {"locked": False, "answer": None}


@pytest.mark.parametrize("state,premium", [(None, False), ("paid", True), ("trial", True), ("cancelled_trial", True),
                                           ("expired", False)])
def test_premium_states_apply_to_both_new_flags_and_chat_allowance(api, monkeypatch, state, premium):
    switches(monkeypatch)
    headers = account(api, OPEN_FROM, state=state)
    assert flags(api.get("/v1/me", headers=headers).json()) == (False, False, True, not premium)
    with api.session_factory() as db:
        user = db.scalar(select(User))
        assert (chat.local_allowance(user, datetime.now(UTC)) is None) is premium
    if premium:
        use_llm(FakeLlm())
        assert say(api, headers, convo(api, headers)).json()["remaining_today"] == 999
        assert say(api, headers, convo(api, headers, topic="today")).json()["remaining_today"] == 999


def test_early_paywall_switch_and_seen_across_phones(api, monkeypatch):
    switches(monkeypatch, early=False)
    first = account(api, OPEN_FROM)
    assert flags(api.get("/v1/me", headers=first).json()) == (False, False, True, False)
    switches(monkeypatch)
    second = api.post("/v1/auth/google", json={"id_token": "good-alice"}).json()
    assert flags(second["user"]) == (False, False, True, True)
    assert api.post("/v1/me/paywall-seen", headers=first).status_code == 204
    headers = {"Authorization": f"Bearer {second['access_token']}"}
    assert flags(api.get("/v1/me", headers=headers).json()) == (False, False, True, False)
    third = api.post("/v1/auth/google", json={"id_token": "good-alice"}).json()
    assert flags(third["user"]) == (False, False, True, False)


def day(day_of_month, rating="good"):
    return decision_routes.DayOut(date=date(2027, 1, day_of_month), rating=rating, windows=[], avoid=[])


def test_preview_first_date_and_count_then_all_dates_for_premium(api, monkeypatch):
    switches(monkeypatch)
    headers = account(api, OPEN_FROM)

    def dates(*args):
        return decision_routes.WhenOut(timezone="Asia/Kolkata", day=None, groups=[
            decision_routes.GroupOut(task="job", days=[day(6), day(7)]),
            decision_routes.GroupOut(task="business", days=[day(4), day(8)])])

    monkeypatch.setattr(decision_routes, "_when", dates)
    response = api.post(DECISION, headers=headers, json={"choice": "job"})
    assert response.status_code == 200, response.text
    answer = response.json()["answer"]
    assert answer["messages"] and answer["more_dates"] == 3
    assert [d["date"] for group in answer["when"]["groups"] for d in group["days"]] == ["2027-01-04"]
    saved = api.get(DECISION, headers=headers).json()["answer"]
    assert datetime.fromisoformat(saved.pop("created_at")) == datetime.fromisoformat(answer.pop("created_at"))
    assert saved == answer
    with api.session_factory() as db:
        user = db.scalar(select(User))
        db.add(Subscription(user_id=user.id, source="fake", product_id="monthly", purchase_token="test-paid",
                            expires_at=datetime.now(UTC) + timedelta(days=1)))
        db.commit()
    paid = api.get(DECISION, headers=headers).json()["answer"]
    assert sum(len(group["days"]) for group in paid["when"]["groups"]) == 4
    assert "more_dates" not in paid


def test_no_good_dates_and_a_requested_good_day():
    when = decision_routes.WhenOut(timezone="Asia/Kolkata", day=day(4, "okay"), groups=[])
    assert decision_routes._first_good_date(when) == 0
    assert when.day is None and when.groups == []
    when.day = day(5)
    assert decision_routes._first_good_date(when) == 0
    assert when.day.date == date(2027, 1, 5)


@pytest.mark.parametrize("zone", ["Asia/Kolkata", "America/New_York"])
def test_local_midnight_limits_are_shared_by_main_topic_and_quick_ask(api, monkeypatch, zone):
    switches(monkeypatch)
    monkeypatch.setattr(get_settings(), "rate_limit_chat_per_minute", 30)
    midnight = datetime.combine(date(2027, 1, 1), time.min, ZoneInfo(zone)).astimezone(UTC)
    clock = [midnight - timedelta(minutes=2)]
    monkeypatch.setattr(chat, "utcnow", lambda: clock[0])
    monkeypatch.setattr(chat_routes, "utcnow", lambda: clock[0])
    headers = account(api, midnight - timedelta(hours=2), zone=zone)
    use_llm(FakeLlm())
    main = convo(api, headers)
    topic = convo(api, headers, topic="today")
    token = api.post("/v1/me/ask-token", headers=headers).json()["token"]
    quick_headers = {"Authorization": f"Bearer {token}"}

    def quick():
        return api.post("/v1/quick-ask", headers=quick_headers, json={"text": "What suits today?"})

    def stream():
        return api.post(f"/v1/chat/conversations/{topic}/messages/stream", headers=headers,
                        json={"text": "What suits today?"})

    assert say(api, headers, main).json()["remaining_today"] == 2
    assert '"remaining_today": 1' in stream().text
    assert quick().json()["limit_kind"] == "first_day"

    def check_limit(response, kind, seconds):
        assert response.status_code == 429, response.text
        assert response.json()["limit_kind"] == kind
        assert response.json()["retry_after_seconds"] == seconds
        assert response.headers["Retry-After"] == str(seconds)

    for response in (say(api, headers, main), stream(), quick()):
        check_limit(response, "first_day", 120)
    clock[0] = midnight
    assert say(api, headers, topic).json()["limit_kind"] == "daily"
    for response in (say(api, headers, main), stream(), quick()):
        check_limit(response, "daily", 86400)
    clock[0] += timedelta(days=1)
    assert quick().status_code == 200


def test_dhruv_started_reply_stays_free_at_the_new_limit(api, monkeypatch):
    switches(monkeypatch)
    headers = account(api, OPEN_FROM)
    llm = use_llm(FakeLlm())
    main = convo(api, headers)
    assert say(api, headers, main).status_code == 200
    cid, _ = started(api)
    assert say(api, headers, cid).status_code == 200
    assert say(api, headers, cid).json()["limit_kind"] == "daily"
    assert len(llm.calls) == 2
