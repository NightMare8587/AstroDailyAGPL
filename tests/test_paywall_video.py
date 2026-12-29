"""The clip on the hard paywall: its address and captions in /v1/plans, and the file itself."""
import hashlib

import pytest

from astrodaily.billing import paywall_video as pv
from astrodaily.config import get_settings


@pytest.fixture
def api(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "paywall_video", "")
    monkeypatch.setattr(get_settings(), "paywall_video_captions", "")
    return client


def video(api):
    r = api.get("/v1/plans")
    assert r.status_code == 200 and len(r.json()["plans"]) == 2
    return r.json()["paywall_video"]


def test_no_setting_means_no_video(api):
    assert video(api) is None


def test_the_built_in_clip_comes_with_its_captions(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "paywall_video", "builtin")
    v = video(api)
    assert v["url"] == f"/v1/media/paywall-20s-hi.mp4?v={hashlib.sha256(pv.FILE.read_bytes()).hexdigest()[:8]}"
    assert len(v["captions"]) == 9
    assert v["captions"][0] == {"from": 0.3, "to": 2.3, "text": "कोई बड़ा फ़ैसला लेना है?"}
    assert all(c["from"] < c["to"] for c in v["captions"])


def test_a_missing_file_means_no_video(api, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "paywall_video", "builtin")
    monkeypatch.setattr(pv, "FILE", tmp_path / "gone.mp4")
    assert video(api) is None
    assert api.get(pv.PATH).status_code == 404


def test_another_address_and_its_captions(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "paywall_video", "https://cdn.example.com/new.mp4")
    assert video(api) == {"url": "https://cdn.example.com/new.mp4", "captions": []}
    monkeypatch.setattr(get_settings(), "paywall_video_captions", '[{"from": 1, "to": 2, "text": "hi"}]')
    assert video(api)["captions"] == [{"from": 1, "to": 2, "text": "hi"}]


@pytest.mark.parametrize("bad", ["not json", '[{"from": 1}]', "{}"])
def test_bad_captions_only_cost_the_captions(api, monkeypatch, bad):
    monkeypatch.setattr(get_settings(), "paywall_video", "builtin")
    monkeypatch.setattr(get_settings(), "paywall_video_captions", bad)
    v = video(api)
    assert v["url"].startswith(f"{pv.PATH}?v=") and v["captions"] == []


def test_an_insecure_address_is_not_used(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "paywall_video", "http://cdn.example.com/new.mp4")
    assert video(api) is None


def test_the_file_is_public_and_answers_ranges(api):
    size = pv.FILE.stat().st_size
    whole = api.get(pv.PATH)
    assert whole.status_code == 200 and whole.headers["content-type"] == "video/mp4"
    assert len(whole.content) == size and whole.headers["accept-ranges"] == "bytes"
    part = api.get(pv.PATH, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.headers["content-range"] == f"bytes 100-199/{size}"
    assert part.content == whole.content[100:200]
    assert api.head(pv.PATH).headers["content-length"] == str(size)
