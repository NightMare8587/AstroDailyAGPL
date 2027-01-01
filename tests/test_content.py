import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from astrodaily.calc.kundli import compute_chart, resolve_birth_moment
from astrodaily.config import get_settings
from astrodaily.content import catalog as cat
from astrodaily.content.apply import localize
from astrodaily.content.coverage import coverage_gaps
from astrodaily.content.keys import REQUIRED_KEYS, SLOTS, key_for
from astrodaily.content.lint import SnippetData, lint_set, lint_snippet
from astrodaily.content.render import fill, slot_values
from astrodaily.horoscope import NatalContext, build_day_report, natal_from_chart
from astrodaily.models import ContentSnippet
from astrodaily.tools.import_content import main as import_main, read_folder, upsert


def synthetic(status="draft", langs=("en", "hi")):
    """One generated line per content key and language, using every slot the key allows. The real wording
    lives in the private content repo; these tests only need lines that exercise the machinery."""
    out = []
    for i, key in enumerate(REQUIRED_KEYS, start=1):
        slots = " ".join("{%s}" % n for n in sorted(SLOTS[key]))
        out.append(SnippetData(key, "en", "line", 1, f"Test line {i} for {slots} today".replace("  ", " ").strip(), status))
        out.append(SnippetData(key, "hi", "line", 1, f"परीक्षण पंक्ति संख्या {i} है {slots}".replace("  ", " ").strip(), status))
    return [s for s in out if s.lang in langs]


def write_synthetic(folder: Path, **kw):
    folder.mkdir(exist_ok=True)
    rows = [dict(signal=s.signal, lang=s.lang, variant=s.variant, text=s.text, status=s.status)
            for s in synthetic(**kw)]
    (folder / "gen.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return folder


def snip(**over):
    base = dict(signal="amavasya", lang="en", kind="line", variant=1,
                text="A quiet day for rest and reflection.", status="draft")
    base.update(over)
    return SnippetData(**base)


# ------------------------------------------------------------------ lint

def test_clean_snippet_passes():
    assert lint_snippet(snip()) == []


@pytest.mark.parametrize("over,needle", [
    ({"text": "You may face death today."}, "banned"),
    ({"text": "This will definitely work out."}, "banned"),
    ({"text": "An ancient rule says rest."}, "banned"),
    ({"lang": "hi", "text": "आज बीमारी का डर रहेगा।"}, "banned"),
    ({"text": "Short"}, "shorter"),
    ({"text": "x" * 161}, "longer"),
    ({"text": "A quiet {nonsense} day for rest."}, "unknown slot"),
    ({"text": "A quiet {yoga} day for rest."}, "not available"),
    ({"text": "A quiet {day for rest."}, "malformed"),
    ({"signal": "not_a_signal"}, "unknown signal"),
    ({"lang": "fr"}, "lang"),
    ({"status": "approved"}, "status"),
    ({"variant": 0}, "variant"),
    ({"text": " leading space here ok"}, "whitespace"),
    ({"lang": "hi", "text": "A quiet day for rest."}, "Devanagari"),
    ({"text": "शांत दिन विश्राम के लिए है।"}, "Devanagari"),
    ({"lang": "hi", "text": "शांत दिन rest के लिए है।"}, "Latin"),
])
def test_lint_catches(over, needle):
    errs = lint_snippet(snip(**over))
    assert any(needle in e for e in errs), errs


def test_set_lint_catches_duplicates():
    a, b = snip(), snip(signal="rikta_tithi", text="A quiet day for rest and reflection.")
    errs = lint_set([a, snip(variant=1, text="A different quiet day for rest."), b])
    assert any("duplicate variant" in e for e in errs)
    assert any("same text" in e for e in errs)


def test_generated_set_is_clean_and_complete():
    snippets = synthetic()
    assert lint_set(snippets) == []
    assert coverage_gaps(snippets) == []


def test_coverage_reports_gaps():
    gaps = coverage_gaps([snip()])
    assert ("amavasya", "hi", 0) in gaps and ("amavasya", "en", 0) not in gaps
    assert coverage_gaps([snip(status="retired")]) and ("amavasya", "en", 0) in coverage_gaps([snip(status="retired")])


# ------------------------------------------------------------------ keys vs the real engine

def _real_signals():
    """Signals across ~15 months for several Moon signs and three real birth charts (Level A and B)."""
    out = []
    start = date(2025, 1, 1)
    for i in range(0, 460, 5):
        day = start + timedelta(i)
        for rashi in (1, 4, 8, 11):
            rep = build_day_report(day, 28.6139, 77.2090, "Asia/Kolkata", NatalContext(moon_sign=rashi))
            out += rep.signals + ([rep.coming_up] if rep.coming_up else [])
    for bd in (date(1990, 5, 17), date(1985, 11, 2), date(2001, 3, 9)):
        birth = resolve_birth_moment(bd, time(10, 30), "Asia/Kolkata", None)
        for i in range(0, 460, 9):
            day = start + timedelta(i)
            noon = datetime.combine(day, time(12, 0), tzinfo=timezone.utc)
            natal = natal_from_chart(compute_chart(birth, 28.6, 77.2, "mean", noon), as_of=noon)
            rep = build_day_report(day, 28.6139, 77.2090, "Asia/Kolkata", natal)
            out += rep.signals
    return out


@pytest.fixture(scope="module")
def real_signals():
    return _real_signals()


def test_every_engine_signal_has_a_content_key(real_signals):
    ids = {s.id for s in real_signals}
    assert len(ids) > 60
    unknown = {i for i in ids if key_for(i) not in SLOTS}
    assert not unknown, f"engine emits signals the content library does not know: {unknown}"


def test_library_fills_every_real_signal_in_both_languages(real_signals):
    snippets = synthetic()
    c = cat.Catalog([(s.signal, s.lang, s.variant, s.text, s.status, "t") for s in snippets])
    for sig in real_signals:
        params = sig.params
        for lang in ("en", "hi"):
            line = c.pick(sig.id, params, lang, "seed")
            assert line is not None, f"{sig.id}/{lang} could not be filled from {params}"
            assert "{" not in line.text


def test_slots_declared_per_key_are_resolvable(real_signals):
    for sig in real_signals:
        have = set(slot_values(sig.params, "en"))
        need = SLOTS[key_for(sig.id)]
        assert need <= have, f"{sig.id}: slots {need - have} cannot be resolved from params {sorted(sig.params)}"


# ------------------------------------------------------------------ render and catalog

def test_fill_uses_language_and_declines_missing_slots():
    p = {"nakshatra": 4}
    assert fill("{nakshatra} is steady", p, "en") == "Rohini is steady"
    assert fill("{nakshatra} स्थिर है", p, "hi") == "रोहिणी स्थिर है"
    assert fill("{yoga} yoga", p, "en") is None


def test_pick_is_deterministic_and_rotates():
    rows = [("amavasya", "en", v, f"Variant {v} of a quiet new moon day", "reviewed", "t") for v in (1, 2, 3, 4)]
    c = cat.Catalog(rows)
    assert c.pick("amavasya", {}, "en", "s1").text == c.pick("amavasya", {}, "en", "s1").text
    seen = {c.pick("amavasya", {}, "en", f"user:{i}").text for i in range(40)}
    assert len(seen) == 4


def test_pick_skips_variant_it_cannot_fill():
    rows = [("inauspicious_yoga", "en", 1, "{yoga} is in force today", "reviewed", "t"),
            ("inauspicious_yoga", "en", 2, "Double-check details today", "reviewed", "t")]
    c = cat.Catalog(rows)
    for i in range(10):
        assert c.pick("inauspicious_yoga", {}, "en", f"s{i}").text == "Double-check details today"


def test_dasha_ids_share_one_key():
    assert key_for("dasha_moon_saturn") == key_for("dasha_venus_sun") == "dasha"


def _devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def test_localize_uses_engine_hindi_and_keeps_english_fallback():
    card = {"dos": [{"id": "amavasya", "params": {}, "reason": "r"}], "donts": [], "why": [],
            "theme": None, "coming_up": None}
    c = cat.Catalog([("amavasya", "en", 1, "A quiet day for rest and reflection.", "reviewed", "t")])
    out, in_hi = localize(card, c, "hi", "s")
    assert out["dos"][0]["text_lang"] == "hi" and in_hi is True
    assert _devanagari(out["dos"][0]["text"]) and "अमावस्या" in out["dos"][0]["text"]
    assert out["dos"][0]["text"] != "A quiet day for rest and reflection."  # English snippet not shown to Hindi
    out, in_en = localize(card, c, "en", "s")
    assert out["dos"][0]["text"] == "A quiet day for rest and reflection." and in_en is True
    out, none = localize(card, cat.EMPTY, "en", "s")
    assert out["dos"][0]["text"] is None and none is False
    assert "text" not in card["dos"][0]  # the cached core is never mutated


def test_hindi_today_sentences_from_the_screenshot_are_hindi():
    card = {
        "dos": [{"id": "nakshatra_chara", "params": {"nakshatra": 7, "suits": ["travel", "vehicles", "movement"]},
                 "reason": "The Moon's star today is Punarvasu, a moving star. Good for travel, vehicles and movement."}],
        "donts": [{"id": "chandra_bala_poor", "params": {"house": 10},
                   "reason": "The Moon is in the part of your life about career. A day for a measured pace and routine tasks."}],
        "why": [], "theme": None, "coming_up": None,
    }
    out, ok = localize(card, cat.EMPTY, "hi", "s")
    assert ok is True
    dos, donts = out["dos"][0]["text"], out["donts"][0]["text"]
    assert "पुनर्वसु" in dos and "चलता नक्षत्र" in dos and "यात्रा" in dos and "वाहन" in dos
    assert "जल्दी न करें" in donts and "रोज़ के कामों" in donts
    assert "The Moon" not in dos and "The Moon" not in donts and "moving star" not in dos


def test_localize_handles_an_old_cached_core_without_hindi_fields():
    # A cached card built before the Hindi fields existed: no reason_hi, no window Hindi labels.
    old = {
        "dos": [{"id": "chandra_bala_good", "params": {"house": 10}, "reason": "engine English"}],
        "donts": [], "why": [], "theme": None, "coming_up": None,
        "windows": {"best": [{"label": "Amrit", "start": "s", "end": "e", "reason": "A good stretch."}],
                    "avoid": [{"label": "Rahu Kaal", "start": "s", "end": "e", "reason": "An unsettled stretch."}]},
    }
    out, ok = localize(old, cat.EMPTY, "hi", "s")
    assert ok is True and _devanagari(out["dos"][0]["text"])
    assert out["windows"]["best"][0]["label"] == "अमृत" and out["windows"]["best"][0]["reason"] != "A good stretch."
    assert out["windows"]["avoid"][0]["label"] == "राहु काल" and out["windows"]["avoid"][0]["reason"] != "An unsettled stretch."
    assert old["dos"][0]["reason"] == "engine English" and old["windows"]["best"][0]["label"] == "Amrit"  # never mutated
    en, _ = localize(old, cat.EMPTY, "en", "s")
    assert en["windows"]["best"][0]["label"] == "Amrit" and en["windows"]["avoid"][0]["reason"] == "An unsettled stretch."


def test_every_engine_signal_has_hindi_wording(real_signals):
    for sig in real_signals:
        assert sig.reason_hi and _devanagari(sig.reason_hi), (sig.id, sig.reason_hi)
        assert "{" not in sig.reason_hi


# ------------------------------------------------------------------ importer and database

def test_importer_upserts_and_retires(engine, tmp_path):
    from sqlalchemy.orm import Session
    folder = tmp_path / "c"
    folder.mkdir()

    def write(rows):
        (folder / "a.json").write_text(json.dumps(rows), encoding="utf-8")

    a = {"signal": "amavasya", "lang": "en", "variant": 1, "text": "A quiet day for rest and reflection."}
    b = {"signal": "amavasya", "lang": "en", "variant": 2, "text": "A still new moon, good for slowing down."}
    write([a, b])
    with Session(engine) as s, s.begin():
        assert upsert(s, read_folder(folder), "v1") == {"added": 2, "updated": 0, "retired": 0}
    write([{**a, "text": "A quiet new moon day for rest and reflection.", "status": "reviewed"}])
    with Session(engine) as s, s.begin():
        assert upsert(s, read_folder(folder), "v2") == {"added": 0, "updated": 1, "retired": 1}
    with Session(engine) as s:
        rows = {r.variant: r for r in s.scalars(select(ContentSnippet))}
    assert rows[1].status == "reviewed" and rows[1].version == "v2"
    assert rows[2].status == "retired"


def test_import_main_refuses_when_lint_fails(tmp_path, capsys):
    (tmp_path / "bad.json").write_text(json.dumps(
        [{"signal": "amavasya", "lang": "en", "variant": 1, "text": "You may face death."}]), encoding="utf-8")
    assert import_main([str(tmp_path)]) == 1
    assert "Nothing imported" in capsys.readouterr().out
    assert import_main([str(tmp_path), "--check"]) == 1


def test_check_mode_passes_on_a_complete_set(tmp_path, capsys):
    assert import_main([str(write_synthetic(tmp_path / "ok")), "--check"]) == 0
    assert "0 lint problems, 0 coverage gaps" in capsys.readouterr().out


# ------------------------------------------------------------------ API

def _load(client, status="reviewed", only=None):
    with client.session_factory() as db:
        for s in synthetic():
            if only and s.signal not in only:
                continue
            db.add(ContentSnippet(signal_key=s.signal, lang=s.lang, kind=s.kind, variant=s.variant,
                                  text=s.text, status=status, version="t"))
        db.commit()
    cat.reset()


def test_api_without_content_keeps_engine_wording(client):
    r = client.get("/v1/horoscope/rashi/5?date=2025-11-05").json()
    assert all(s["text"] is None for s in r["dos"] + r["donts"])
    assert r["translated"] is False and r["text_language"] == "en" and r["dos"][0]["reason"]


def test_api_serves_reviewed_content_in_hindi(client):
    _load(client, "reviewed")
    r = client.get("/v1/horoscope/rashi/5?date=2025-11-05&lang=hi").json()
    lines = r["dos"] + r["donts"]
    assert r["translated"] is True and r["text_language"] == "hi"
    assert all(s["text_lang"] == "hi" and "{" not in s["text"] for s in lines)
    assert any("ऀ" <= ch <= "ॿ" for ch in lines[0]["text"])
    assert lines[0]["reason"]  # the engine's reason is still there
    en = client.get("/v1/horoscope/rashi/5?date=2025-11-05&lang=en").json()
    assert en["translated"] is True and all(s["text_lang"] == "en" for s in en["dos"])
    again = client.get("/v1/horoscope/rashi/5?date=2025-11-05&lang=hi").json()
    assert [s["text"] for s in again["dos"]] == [s["text"] for s in r["dos"]]  # stable


def test_api_hides_drafts_unless_allowed(client, monkeypatch):
    _load(client, "draft")
    r = client.get("/v1/horoscope/rashi/5?date=2025-11-05").json()
    assert all(s["text"] is None for s in r["dos"] + r["donts"])
    monkeypatch.setenv("CONTENT_ALLOW_DRAFT", "true")
    get_settings.cache_clear()
    try:
        cat.reset()
        r = client.get("/v1/horoscope/rashi/5?date=2025-11-05").json()
        assert all(s["text"] for s in r["dos"] + r["donts"])
    finally:
        monkeypatch.delenv("CONTENT_ALLOW_DRAFT")
        get_settings.cache_clear()
        cat.reset()


def test_api_uses_engine_hindi_when_only_english_snippets_exist(client):
    with client.session_factory() as db:
        for s in synthetic():
            if s.lang == "en":
                db.add(ContentSnippet(signal_key=s.signal, lang="en", kind="line", variant=s.variant,
                                      text=s.text, status="reviewed", version="t"))
        db.commit()
    cat.reset()
    r = client.get("/v1/horoscope/rashi/5?date=2025-11-05&lang=hi").json()
    assert r["translated"] is True and r["text_language"] == "hi"
    assert all(s["text_lang"] == "hi" and "Test line" not in s["text"] for s in r["dos"] + r["donts"])
    assert all(_devanagari(s["text"]) for s in r["dos"] + r["donts"])
