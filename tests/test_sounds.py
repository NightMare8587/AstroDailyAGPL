"""The Sounds library: what a free account is shown, and what may be imported."""
import pytest

from astrodaily.models import SoundTrack, Subscription
from astrodaily.tools import import_sounds
from test_billing import paywall  # noqa: F401  (the real free limits)
from test_daily_text import login


def track(slug, premium, **kw):
    base = dict(slug=slug, scene="calm", art="nature", title_en=slug.title(), title_hi="हिन्दी", url=f"https://audio.example/{slug}.mp3", premium=premium,
                licence="CC0", source_url="https://freesound.org/x", credit=None, sort=0, status="live")
    base.update(kw)
    return SoundTrack(**base)


@pytest.fixture
def library(client):
    with client.session_factory() as db:
        db.add_all([track("rain", False, sort=1), track("ocean", True, sort=2, credit="Ocean by Sam (CC BY 4.0)"),
                    track("old", True, status="retired")])
        db.commit()
    return client


def test_a_free_account_gets_the_free_track_and_no_address_for_premium_ones(library, paywall):  # noqa: F811
    h = login(library)
    r = library.get("/v1/sounds", headers=h)
    assert r.status_code == 200
    t = {x["title"]["en"]: x for x in r.json()["tracks"]}
    assert list(t) == ["Rain", "Ocean"]  # in order; the retired one is not listed
    assert t["Rain"]["locked"] is False and t["Rain"]["url"] == "https://audio.example/rain.mp3"
    assert t["Ocean"]["premium"] is True and t["Ocean"]["locked"] is True and t["Ocean"]["url"] is None
    assert "ocean.mp3" not in r.text
    assert t["Ocean"]["title"]["hi"] == "हिन्दी"
    assert t["Rain"]["art"] == "nature"


def test_a_paying_account_gets_every_address_and_the_credit(library, paywall):  # noqa: F811
    h = login(library)
    from datetime import datetime, timedelta, timezone
    from astrodaily.models import User
    with library.session_factory() as db:
        u = db.query(User).one()
        db.add(Subscription(user_id=u.id, product_id="monthly", source="fake", purchase_token="t1",
                            expires_at=datetime.now(timezone.utc) + timedelta(days=5)))
        db.commit()
    t = {x["title"]["en"]: x for x in library.get("/v1/sounds", headers=h).json()["tracks"]}
    assert t["Ocean"]["locked"] is False and t["Ocean"]["url"].endswith("ocean.mp3")
    assert t["Ocean"]["credit"] == "Ocean by Sam (CC BY 4.0)"


def test_with_the_paywall_off_everything_is_open(library):
    h = login(library)
    assert all(not x["locked"] for x in library.get("/v1/sounds", headers=h).json()["tracks"])


def test_sounds_need_a_signed_in_account(library):
    assert library.get("/v1/sounds").status_code in (401, 403)


GOOD = dict(slug="rain", scene="calm", art="nature", title_en="Rain", title_hi="बारिश", url="https://a.example/r.mp3", premium=False,
            licence="CC0", source_url="https://freesound.org/s/1")


def test_import_accepts_only_licences_a_paid_app_may_use():
    assert import_sounds.check([GOOD]) == []
    assert any("not allowed" in p for p in import_sounds.check([{**GOOD, "licence": "CC-BY-NC-4.0"}]))
    assert any("not allowed" in p for p in import_sounds.check([{**GOOD, "licence": "free for personal use"}]))
    assert any("needs a credit" in p for p in import_sounds.check([{**GOOD, "licence": "CC-BY-4.0"}]))
    assert import_sounds.check([{**GOOD, "licence": "CC-BY-4.0", "credit": "x by y"}]) == []


def test_import_checks_the_picture_type():
    assert import_sounds.check([{**GOOD, "art": "fire"}]) == []
    assert any("art" in p for p in import_sounds.check([{**GOOD, "art": "volcano"}]))


def test_import_rejects_bad_rows():
    assert any("scene" in p for p in import_sounds.check([{**GOOD, "scene": "party"}]))
    assert any("https" in p for p in import_sounds.check([{**GOOD, "url": "http://a.example/r.mp3"}]))
    assert any("missing" in p for p in import_sounds.check([{k: v for k, v in GOOD.items() if k != "source_url"}]))
    assert any("twice" in p for p in import_sounds.check([GOOD, GOOD]))
    assert any("true or false" in p for p in import_sounds.check([{**GOOD, "premium": "yes"}]))


def test_import_adds_updates_and_retires(client):
    other = {**GOOD, "slug": "ocean", "title_en": "Ocean", "premium": True}
    with client.session_factory() as db:
        assert import_sounds.upsert(db, [GOOD, other]) == {"added": 2, "updated": 0, "retired": 0}
        db.commit()
        assert import_sounds.upsert(db, [GOOD, other]) == {"added": 0, "updated": 0, "retired": 0}
        assert import_sounds.upsert(db, [{**GOOD, "title_en": "Soft rain"}]) == {"added": 0, "updated": 1, "retired": 1}
        db.commit()
        status = {t.slug: t.status for t in db.query(SoundTrack)}
    assert status == {"rain": "live", "ocean": "retired"}


def test_import_reads_an_https_address(monkeypatch):
    import io
    import json

    seen = []

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(url, timeout):
        seen.append(url)
        return Reply(json.dumps([GOOD]).encode())

    monkeypatch.setattr(import_sounds.urllib.request, "urlopen", fake_open)
    assert import_sounds.check(json.loads(import_sounds.read_source("https://x.example/s.json"))) == []
    assert seen == ["https://x.example/s.json"]
