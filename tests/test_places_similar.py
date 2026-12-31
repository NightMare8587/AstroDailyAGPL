"""Suggestions for a misspelled place: only when the normal search finds nothing."""
import logging
import random
import threading
import time
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from astrodaily.api.places_routes import _HideTypedPlace
from astrodaily.models import Place, PlaceName
from astrodaily.places import search
from astrodaily.places.normalize import normalize

load_in_background = search.load_names_in_background  # conftest switches it off for each test

CITIES = [
    (1, "Bengaluru", "बेंगलुरु", 8443675, ["bangalore"]), (2, "Kanpur", "कानपुर", 2823249, []),
    (3, "Lucknow", "लखनऊ", 2817105, []), (4, "Hyderabad", "हैदराबाद", 6809970, []),
    (5, "Ahmedabad", "अहमदाबाद", 5570585, []), (6, "Chandigarh", "चंडीगढ़", 960787, []),
    (7, "Mangaluru", "मंगलुरु", 417387, ["mangalore"]), (8, "Kanpuri", None, 999, []), (9, "Kanpura", None, 1000, []),
    (10, "Kanpurd", None, 5000, []),
]


def add(db, gid, name, hindi, population, others=()):
    db.add(Place(id=gid, name=name, name_hi=hindi, state="X", country_code="IN", latitude=1.0, longitude=1.0,
                 population=population, timezone="Asia/Kolkata"))
    db.flush()
    db.add_all(PlaceName(place_id=gid, name_norm=n) for n in {normalize(name), *others})


@pytest.fixture
def cold(client):
    """The places are there, but their names have not been read yet."""
    with client.session_factory() as db:
        for city in CITIES:
            add(db, *city)
        db.commit()
    return client


@pytest.fixture
def api(cold, engine):
    search.load_names(lambda: engine)
    return cold


def ask(api, q, **params):
    r = api.get("/v1/places/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return [p["name"] for p in r.json()["results"]], r.json()["similar"]


@pytest.mark.parametrize("typed, city", [
    ("Banglore", "Bengaluru"), ("Kanpurr", "Kanpur"), ("Luckhnow", "Lucknow"), ("Hydrabad", "Hyderabad"),
    ("Ahemdabad", "Ahmedabad"), ("Chandigrah", "Chandigarh"), ("लखनउ", "Lucknow"), ("हैदराबद", "Hyderabad"),
])
def test_a_misspelled_city_is_suggested_first(api, typed, city):
    names, similar = ask(api, typed)
    assert names[0] == city and similar


def test_the_start_of_a_known_spelling_is_still_a_normal_result(api):
    assert ask(api, "Bangalor") == (["Bengaluru"], False)
    assert ask(api, "kanpur") == (["Kanpur", "Kanpurd", "Kanpura", "Kanpuri"], False)  # no population limit here


def test_closest_first_then_biggest_and_at_most_the_limit(api):
    assert ask(api, "Banglore") == (["Bengaluru", "Mangaluru"], True)  # one mistake, then two
    assert ask(api, "Kanpurr") == (["Kanpur", "Kanpurd", "Kanpura"], True)  # one each; 999 people is too small
    assert ask(api, "Kanpurr", limit=2) == (["Kanpur", "Kanpurd"], True)


@pytest.mark.parametrize("typed", ["qwrtzx", "lkn", "लखव", "x" * 100, "%%%%", "9999"])
def test_nonsense_and_short_text_find_nothing(api, typed):
    assert ask(api, typed) == ([], False)


def test_the_outcome_is_logged_but_never_the_text(api, caplog, monkeypatch):
    # The Postgres fixture runs the migrations in this process, and Alembic's log setup turns other loggers off.
    monkeypatch.setattr(logging.getLogger("astrodaily.api.places_routes"), "disabled", False)
    with caplog.at_level(logging.DEBUG, logger="astrodaily"):
        for q in ("Kanpurr", "qwrtzx", "kanpur", "k"):  # one letter is not a search
            ask(api, q)
    assert [r.getMessage() for r in caplog.records] == [
        "Place search without a match: similar", "Place search without a match: none"]


def test_the_access_log_does_not_show_the_text():
    def line(path):
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                   ("1.2.3.4:5", "GET", path, "1.1", 200), None)
        assert _HideTypedPlace().filter(record)
        return record.getMessage()
    assert line("/v1/places/search?q=Kanpurr&limit=4") == '1.2.3.4:5 - "GET /v1/places/search HTTP/1.1" 200'
    for path in ("/v1/places/search/?q=Kanpurr", "/v1/places/search/Kanpurr?limit=4", "/v1/places/search?q=%E0%A4%AA"):
        assert line(path) == line("/v1/places/search")
    assert "/v1/places/1275339 " in line("/v1/places/1275339")
    assert "date=2026-01-01" in line("/v1/panchang?date=2026-01-01")
    assert any(isinstance(f, _HideTypedPlace) for f in logging.getLogger("uvicorn.access").filters)


class Reader:
    """Stands in for reading the database: counts, and answers only once ``go`` is set."""
    def __init__(self, monkeypatch, answer):
        self.answer, self.count, self.go = answer, 0, threading.Event()
        monkeypatch.setattr(search, "_read_names", self)
        monkeypatch.setattr(search, "load_names_in_background", load_in_background)

    def __call__(self, bind):
        self.count += 1
        assert self.go.wait(10)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def finish(self):
        self.go.set()
        until = time.monotonic() + 10
        while search._loading or any(t.name == "place-names" for t in threading.enumerate()):
            assert time.monotonic() < until
            time.sleep(0.005)


DOWN = OperationalError("select secret", {}, Exception("down"))


def test_a_cold_search_answers_at_once_and_suggests_later(cold, engine, monkeypatch):
    reader = Reader(monkeypatch, search._read_names(engine))
    assert ask(cold, "Kanpurr") == ([], False)  # the read has not finished: it only does after this
    assert ask(cold, "kanpur")[0][0] == "Kanpur"
    reader.finish()
    assert ask(cold, "Kanpurr")[1] is True
    assert reader.count == 1


def test_two_searches_at_once_read_the_names_once(monkeypatch):
    reader = Reader(monkeypatch, {7: [("kanpura", 0, 1, 1000)]})
    db, together, found = SimpleNamespace(get_bind=lambda: None), threading.Barrier(2), []

    def one():
        together.wait()
        found.append(search.similar_places(db, "Kanpurr"))
    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert found == [[], []]  # both answered while the read was still going on
    reader.finish()
    assert reader.count == 1


def test_the_names_are_read_again_after_a_day_and_the_old_ones_serve_meanwhile(api, monkeypatch):
    old = search._names
    reader = Reader(monkeypatch, {6: [("kanpur", search._letters("kanpur"), 2, 1000)]})
    ask(api, "Kanpurr")
    assert reader.count == 0  # not a day old
    monkeypatch.setattr(search, "_next_load", 0.0)
    assert ask(api, "Luckhnow") == (["Lucknow"], True)
    assert search._names is old
    reader.finish()
    assert reader.count == 1 and search._names is reader.answer


@pytest.mark.parametrize("answer", [DOWN, {}])
def test_a_failed_or_empty_refresh_keeps_the_old_names_and_waits_before_the_next(api, monkeypatch, caplog, answer):
    monkeypatch.setattr(logging.getLogger("astrodaily.places.search"), "disabled", False)  # see the log test above
    reader = Reader(monkeypatch, answer)
    monkeypatch.setattr(search, "_next_load", 0.0)
    for _ in range(3):
        assert ask(api, "Luckhnow") == (["Lucknow"], True)
        reader.finish()
    assert reader.count == 1
    monkeypatch.setattr(search, "_next_load", 0.0)  # the wait is over
    ask(api, "Luckhnow")
    reader.finish()
    assert reader.count == 2
    logged = [r.getMessage() for r in caplog.records if r.name == "astrodaily.places.search"]
    assert logged == (["The place names could not be read: OperationalError"] * 2 if answer else [])


def test_an_empty_table_is_not_read_on_every_search(client, monkeypatch):
    reader = Reader(monkeypatch, {})
    for _ in range(3):
        assert ask(client, "Kanpurr") == ([], False)
        reader.finish()
    assert reader.count == 1


@pytest.fixture
def own_engine():
    from astrodaily.db import get_engine
    get_engine.cache_clear()
    yield
    get_engine.cache_clear()


@pytest.mark.parametrize("url", ["postgresql://nobody@127.0.0.1:1/none", "not a database"])
def test_startup_survives_a_database_error(own_engine, monkeypatch, url):
    from fastapi.testclient import TestClient

    from astrodaily.config import get_settings
    from astrodaily.main import app
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    monkeypatch.setattr(search, "load_names_in_background", load_in_background)
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        until = time.monotonic() + 10
        while search._next_load == 0.0 and time.monotonic() < until:
            time.sleep(0.005)
        assert search._next_load > 0 and search._names == {} and not search._loading
        assert c.get("/health").status_code == 200


def test_startup_and_health_do_not_wait_for_the_names(own_engine, monkeypatch):
    from fastapi.testclient import TestClient

    from astrodaily.config import get_settings
    from astrodaily.main import app
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    get_settings.cache_clear()
    reader = Reader(monkeypatch, {})
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        assert search._names == {} and not reader.go.is_set()  # up and answering, with the read unfinished
        reader.finish()
    assert reader.count == 1


def test_a_search_over_as_many_names_as_production_is_quick(engine):
    letters, rnd = "aaabdeghiiklmnnoprrstuuvy", random.Random(1)
    with Session(engine) as db:
        add(db, 1, "Lucknow", "लखनऊ", 2817105)
        db.flush()
        db.bulk_insert_mappings(Place, [
            {"id": i, "name": f"P{i}", "country_code": "IN", "latitude": 1.0, "longitude": 1.0, "population": 5000,
             "timezone": "Asia/Kolkata"} for i in range(2, 7300)])
        db.bulk_insert_mappings(PlaceName, [
            {"place_id": 2 + n % 7298, "name_norm": "".join(rnd.choices(letters, k=rnd.randint(5, 11)))}
            for n in range(22000)])
        db.commit()
        search.load_names(lambda: engine)
        took = []
        for q in ("Luckhnow", "Kanpurrr", "Banaglur", "qwrtzxyz"):
            start = time.perf_counter()
            search.similar_places(db, q)
            took.append(time.perf_counter() - start)
        assert min(took) < 0.15  # a few ms alone; the others may share the machine with another test run
        assert search.similar_places(db, "Luckhnow")[0].name == "Lucknow"
