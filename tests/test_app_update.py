import logging

import pytest
from fastapi.testclient import TestClient

from astrodaily.config import Settings, get_settings
from astrodaily.main import app

client = TestClient(app)
_NAMES = ("UPDATE_SOFT_BELOW", "UPDATE_HARD_BELOW", "UPDATE_HARD_BUILDS")


@pytest.fixture(autouse=True)
def _no_update_settings(monkeypatch):
    for name in _NAMES:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()


def _set(monkeypatch, **values):
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def _mode(build, platform="android"):
    r = client.get("/v1/app/update", params={"platform": platform, "build": build})
    assert r.status_code == 200, r.text
    return r.json()["mode"]


def test_off_by_default():
    s = Settings(_env_file=None)
    assert (s.update_soft_below, s.update_hard_below, s.update_hard_build_set) == (None, None, set())
    assert _mode(1) == "none"
    assert _mode(20) == "none"


def test_boundaries(monkeypatch):
    _set(monkeypatch, UPDATE_SOFT_BELOW="25", UPDATE_HARD_BELOW="22")
    assert [_mode(b) for b in (21, 22, 24, 25, 26)] == ["hard", "soft", "soft", "none", "none"]


def test_listed_builds_are_hard_and_hard_wins(monkeypatch):
    _set(monkeypatch, UPDATE_SOFT_BELOW="30", UPDATE_HARD_BUILDS=" 21, 23 ,")
    assert [_mode(b) for b in (20, 21, 22, 23, 30)] == ["soft", "hard", "soft", "hard", "none"]
    _set(monkeypatch, UPDATE_HARD_BUILDS="40")  # listed although it is not below the soft value
    assert _mode(40) == "hard"


def test_only_android(monkeypatch):
    _set(monkeypatch, UPDATE_HARD_BELOW="100")
    assert _mode(20, platform="ios") == "none"


@pytest.mark.parametrize("value", ["", "  ", "abc", "20.5", "-1", "1,000", "\u00b2", "9" * 5000])
def test_bad_values_are_off_and_do_not_stop_the_server(monkeypatch, value):
    _set(monkeypatch, UPDATE_SOFT_BELOW=value, UPDATE_HARD_BELOW=value)
    assert _mode(1) == "none"


@pytest.mark.parametrize("value", ["abc", "21,x", "21;22", "-3"])
def test_a_bad_list_is_off_as_a_whole(monkeypatch, value):
    _set(monkeypatch, UPDATE_HARD_BUILDS=value)
    assert _mode(21) == "none"


def test_bad_values_are_logged(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="astrodaily.config"):
        _set(monkeypatch, UPDATE_SOFT_BELOW="soon", UPDATE_HARD_BUILDS="21,x")
        get_settings()
    assert "UPDATE_SOFT_BELOW" in caplog.text
    assert "UPDATE_HARD_BUILDS" in caplog.text


def test_rate_limited(monkeypatch):
    _set(monkeypatch, RATE_LIMIT_DEFAULT_PER_MINUTE="2")
    assert [client.get("/v1/app/update?platform=android&build=20").status_code for _ in range(3)] == [200, 200, 429]
