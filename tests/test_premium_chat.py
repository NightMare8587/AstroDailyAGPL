"""Premium and trial accounts have no daily Dhruv limit: only per-minute and per-hour limits against bots."""
from astrodaily.config import Settings, get_settings

from test_billing import api, buy, fake_store, paywall  # noqa: F401
from test_chat import FakeLlm, convo, profile, say, use_llm
from test_notifications import login


def premium(api, monkeypatch, **env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    h = login(api)
    profile(api, h)
    use_llm(FakeLlm())
    buy(api, h)
    return h


def test_premium_is_not_stopped_at_thirty_in_either_chat(api, fake_store, paywall, monkeypatch):
    h = premium(api, monkeypatch, CHAT_DAILY_MESSAGE_LIMIT="30", CHAT_TOPIC_MESSAGE_LIMIT="30",
                RATE_LIMIT_ENABLED="false")  # the old daily settings are ignored
    for cid in (convo(api, h), convo(api, h, topic="today")):
        replies = [say(api, h, cid) for _ in range(35)]
        assert [r.status_code for r in replies] == [200] * 35
        assert {r.json()["remaining_today"] for r in replies} == {999}
        assert all("retry_after_seconds" not in r.json() and "limit_kind" not in r.json() for r in replies)


def test_premium_rate_limits_are_per_account_and_spare_a_person_in_distress(api, fake_store, paywall, monkeypatch):
    h = premium(api, monkeypatch, RATE_LIMIT_ENABLED="true", RATE_LIMIT_CHAT_PER_MINUTE="100",
                RATE_LIMIT_DEFAULT_PER_MINUTE="100", CHAT_PREMIUM_PER_MINUTE="2")
    cid = convo(api, h)
    assert [say(api, h, cid).status_code for _ in range(2)] == [200, 200]
    r = say(api, h, cid)
    # Not a daily limit: the apps show their "slow down" handling, not the "come back tomorrow" card.
    assert r.status_code == 429 and "reason" not in r.json() and int(r.headers["Retry-After"]) <= 61
    assert say(api, h, cid, "I want to die").status_code == 200


def test_premium_hourly_limit(api, fake_store, paywall, monkeypatch):
    h = premium(api, monkeypatch, RATE_LIMIT_ENABLED="true", RATE_LIMIT_CHAT_PER_MINUTE="100",
                RATE_LIMIT_DEFAULT_PER_MINUTE="100", CHAT_PREMIUM_PER_HOUR="3")
    cid = convo(api, h)
    assert [say(api, h, cid).status_code for _ in range(4)] == [200, 200, 200, 429]


def test_default_limits():
    fields = Settings.model_fields
    assert (fields["chat_premium_per_minute"].default, fields["chat_premium_per_hour"].default) == (10, 120)
    assert fields["chat_free_daily_message_limit"].default == 3 and fields["chat_free_topic_message_limit"].default == 3
