"""People outside India: worldwide places, a birth place that is only approximate, and which astrology they know."""
import time
import zipfile
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from astrodaily.calc import moonsign
from astrodaily.chat.context import build_context
from astrodaily.chat.dhruv import welcome_copy
from astrodaily.horoscope import decision
from astrodaily.models import Place, PlaceName, User, utcnow
from astrodaily.notify import extras
from astrodaily.places import search, stand_in
from astrodaily.places.countries import COUNTRIES
from astrodaily.places.normalize import normalize
from astrodaily.tools import import_geonames as ig
from tests.test_moonsign import find_days
from tests.test_places import row
from tests.test_profiles import BODY, login, make

# id, name, Hindi name, state, country, population, time zone, other names
PLACES = [
    (1, "Delhi", "दिल्ली", "Delhi", "IN", 11034555, "Asia/Kolkata", ()),
    (2, "Londa", None, "Karnataka", "IN", 5000, "Asia/Kolkata", ()),
    (10, "London", "लंदन", "England", "GB", 8961989, "Europe/London", ("londres",)),
    (11, "Glasgow", None, "Scotland", "GB", 626410, "Europe/London", ()),
    (20, "New York City", "न्यूयॉर्क", "New York", "US", 8804190, "America/New_York", ("new york",)),
    (21, "London", None, "Kentucky", "US", 8000, "America/New_York", ()),
    (22, "Londonderry", None, "New Hampshire", "US", 25000, "America/New_York", ()),
    (23, "Los Angeles", None, "California", "US", 3820914, "America/Los_Angeles", ()),
    (24, "London", None, "Ohio", "US", 10000, "America/New_York", ()),
    (25, "Memphis", None, "Tennessee", "US", 600000, "America/Chicago", ()),
    (26, "Nashville", None, "Tennessee", "US", 700000, "America/Chicago", ()),
    (27, "Knoxville", None, "Tennessee", "US", 900000, "America/New_York", ()),
    (30, "Singapore", "सिंगापुर", None, "SG", 5638700, "Asia/Singapore", ()),
]


@pytest.fixture
def api(client):
    with client.session_factory() as db:
        for gid, name, hindi, state, country, people, zone, others in PLACES:
            db.add(Place(id=gid, name=name, name_hi=hindi, state=state, country_code=country, latitude=40.0, longitude=-74.0,
                         population=people, timezone=zone))
            db.flush()
            db.add_all(PlaceName(place_id=gid, name_norm=n) for n in {normalize(name), *others})
        db.commit()
    return client


def find(api, q, **params):
    r = api.get("/v1/places/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return [p["id"] for p in r.json()["results"]], r.json()["similar"]


# ---------------------------------------------------------------- import

ADMIN1 = "US.CA\tCalifornia\tCalifornia\t1\nNP.3\tBagmati Province\tBagmati Province\t2\nIN.36\tUttar Pradesh\tUttar Pradesh\t3\n"
WORLD = [
    row(100, "Delhi", cc="IN", pop="5"),
    row(101, "Los Angeles", "LAX,Лос-Анджелес,लॉस एंजेल्स,ロサンゼルス", cc="US", a1="CA", pop="3820914", tz="America/Los_Angeles"),
    row(102, "Birgañj", "वीरगञ्ज,विरगंज", cc="NP", a1="3", pop="268273", tz="Asia/Kathmandu").replace("Birgañj\tBirgañj", "Birgañj\tBirganj"),
    row(103, "Smallville", "Petiteville", cc="FR", a1="99", pop="1200", tz="Europe/Paris"),
    row(104, "Some River", cc="US", cls="H", tz="America/New_York"),
    row(105, "Atlantis", cc="QQ", tz="Europe/Paris"),
]


def write_world(folder, rows=WORLD):
    (folder / "cities1000.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (folder / "admin1CodesASCII.txt").write_text(ADMIN1, encoding="utf-8")
    (folder / "countryInfo.txt").write_text("# comment\n" + "".join(f"{c}\tx\n" for c in ("IN", "US", "NP", "FR", "QQ")), encoding="utf-8")
    write_full(folder, NEPAL[:1], [])
    return folder


ADMIN2 = "NP.3.27\tKathmandu District\tKathmandu District\t9\nLK.36.11\tColombo District\tColombo District\t8\nIN.36.1\tAgra\tAgra\t7\n"
NEPAL = [row(102, "Birgañj", "वीरगञ्ज,विरगंज", cc="NP", a1="3", a2="27", pop="268273", tz="Asia/Kathmandu").replace("Birgañj\tBirgañj", "Birgañj\tBirganj"),
         row(110, "Gaun", cc="NP", a1="3", a2="27", tz="Asia/Kathmandu"),
         row(111, "Tole", code="PPLL", cc="NP", a1="3", tz="Asia/Kathmandu"),
         row(112, "Inaruwa", code="PPLL", cc="NP", a1="3", a2="99", pop="70093", tz="Asia/Kathmandu")]
LANKA = [row(120, "Colombo", cc="LK", a1="36", a2="11", pop="648034", tz="Asia/Colombo"), row(121, "Gama", code="PPLL", cc="LK", tz="Asia/Colombo")]


def write_full(folder, nepal=NEPAL, lanka=LANKA):
    (folder / "admin2Codes.txt").write_text(ADMIN2, encoding="utf-8")
    for country, rows in (("NP", nepal), ("LK", lanka)):
        with zipfile.ZipFile(folder / f"{country}.zip", "w") as z:
            z.writestr(f"{country}.txt", "".join(r + "\n" for r in rows))


def test_nepal_and_sri_lanka_come_in_full_and_stay(engine, tmp_path):
    write_world(tmp_path, [*WORLD, row(130, "Only In Cities", cc="NP", pop="5000", tz="Asia/Kathmandu")])
    write_full(tmp_path)
    with Session(engine) as db:  # as an earlier import of the towns alone left it
        db.add(Place(id=102, name="Birganj", country_code="NP", latitude=1, longitude=1, population=5, timezone="Asia/Kathmandu"))
        db.commit()
    for _ in range(2):
        ig.import_world(engine, tmp_path)
        with Session(engine) as db:
            abroad = {p.id: p for p in db.scalars(select(Place).where(Place.country_code.in_(["NP", "LK"])))}
            assert set(abroad) == {102, 110, 112, 120, 121}  # not the tiny locality, nor the row of the other file
            assert (abroad[110].name, abroad[110].district, abroad[110].population) == ("Gaun", "Kathmandu District", 0)
            assert abroad[112].district is None and abroad[120].district == "Colombo District"
    write_full(tmp_path, nepal=NEPAL[:1])
    with pytest.raises(ValueError, match="lack 2 of the 3 places there are in NP. Nothing was changed"):
        ig.import_world(engine, tmp_path)
    with Session(engine) as db:
        assert db.get(Place, 110) is not None and db.scalar(select(func.count()).select_from(PlaceName).where(PlaceName.place_id == 110))


def test_villages_come_after_towns_and_repeats_are_shown_once(api):
    with api.session_factory() as db:
        for i, name, district, country, people in [
                (600, "Rampur", "Palpa", "NP", 0), (601, "Rampur", "Palpa", "NP", 0), (602, "Rampur", "Palpa", "NP", 0),
                (603, "Rampur", "Chitwan", "NP", 0), (604, "Rampur Bazar", "Palpa", "NP", 900), (605, "Rampura", "Palpa", "NP", 0),
                (610, "Rampur", "Agra", "IN", 0), (611, "Rampur", "Agra", "IN", 0)]:
            db.add(Place(id=i, name=name, state="S", district=district, country_code=country, latitude=1, longitude=1,
                         population=people, timezone="Asia/Kathmandu"))
            db.flush()
            db.add(PlaceName(place_id=i, name_norm=normalize(name)))
        db.commit()
    assert find(api, "rampur", country="NP") == ([604, 600, 603, 605, 610, 611], False)
    assert find(api, "rampur", country="NP", limit=2) == ([604, 600], False)
    assert find(api, "rampur", country="NP", limit=3) == ([604, 600, 603], False)  # the line of a repeat goes to the next
    assert find(api, "rampur") == ([610, 611], False)  # India as before


def test_the_world_import_leaves_india_alone_and_can_run_again(engine, tmp_path):
    with Session(engine) as db:
        db.add_all([Place(id=1, name="Delhi", country_code="IN", latitude=1, longitude=1, population=9, timezone="Asia/Kolkata"),
                    Place(id=103, name="Kept", country_code="IN", latitude=1, longitude=1, population=9, timezone="Asia/Kolkata")])
        db.flush()
        db.add(PlaceName(place_id=1, name_norm="delhi"))
        db.commit()
    for _ in range(2):
        assert ig.import_world(engine, write_world(tmp_path)) == (2, 6)
        with Session(engine) as db:
            assert set(db.scalars(select(Place.id))) == {1, 101, 102, 103}
            assert db.scalar(select(func.count()).select_from(PlaceName)) == 7
            assert db.get(Place, 103).name == "Kept"  # an id India uses is not taken over
    with Session(engine) as db:
        la, birganj = db.get(Place, 101), db.get(Place, 102)
        assert (la.state, la.country_code, la.name_hi) == ("California", "US", "लॉस एंजेल्स")
        assert (birganj.name, birganj.name_hi, birganj.state) == ("Birganj", "विरगंज", "Bagmati Province")  # not the Nepali spelling
        assert set(db.scalars(select(PlaceName.name_norm).where(PlaceName.place_id == 101))) == {
            "los angeles", "lax", "लॉस एंजेल्स"}  # only the scripts the app reads


def test_small_towns_elsewhere_keep_only_their_own_names():
    rows = [(p["id"], names) for p, names in ig.parse_world(WORLD, {}, {"FR", "US"})]
    assert rows[1] == (103, ["smallville"])


def test_a_place_that_is_gone_clears_a_home_city_but_a_cut_file_changes_nothing(api, engine, tmp_path):
    rows = [row(i, f"Town{i}", cc="US", pop="2000", tz="America/New_York") for i in range(200, 210)]
    with api.session_factory() as db:
        db.query(Place).filter(Place.country_code != "IN").delete()
        db.commit()
    ig.import_world(engine, write_world(tmp_path, rows))
    h = login(api)
    api.patch("/v1/me", headers=h, json={"home_place_id": 209})
    with pytest.raises(ValueError, match="Nothing was changed"):
        ig.import_world(engine, write_world(tmp_path, rows[:3]))
    ig.import_world(engine, write_world(tmp_path, rows))
    assert api.get("/v1/me", headers=h).json()["home_place"]["id"] == 209
    ig.import_world(engine, write_world(tmp_path, rows[:9]))
    assert api.get("/v1/me", headers=h).json()["home_place"] is None


def test_the_import_command(engine, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ig, "create_engine", lambda *a, **k: engine)
    assert ig.main(["--world", "--data-dir", str(write_world(tmp_path)), "--database-url", "sqlite://"]) == 0
    assert "Imported 3 places and 7 search names for the world except India" in capsys.readouterr().out


def test_every_country_has_both_names():
    assert len(COUNTRIES) == 246
    assert all(en and any("\u0900" <= ch <= "\u097f" for ch in hi) for en, hi in COUNTRIES.values())


# ---------------------------------------------------------------- search

def test_without_a_country_only_india_is_searched(api):
    assert find(api, "lond") == ([2], False)
    assert find(api, "new york") == ([], False)
    assert find(api, "लंदन") == ([], False)


def test_with_a_country_the_world_is_searched_and_that_country_comes_first(api):
    assert find(api, "lond", country="US") == ([22, 24, 21, 10, 2], False)
    assert find(api, "lond", country="gb") == ([10, 22, 24, 21, 2], False)
    assert find(api, "lond", country="NP") == ([10, 22, 24, 21, 2], False)  # nothing at home: the biggest first
    assert find(api, "लंदन", country="US") == ([10], False)
    assert find(api, "delhi", country="AE") == ([1], False)
    for bad in ("USA", "1", ""):
        assert api.get("/v1/places/search", params={"q": "lond", "country": bad}).status_code == 422


def test_a_big_city_abroad_is_not_pushed_out_by_namesakes(api):
    assert find(api, "lond", country="US", limit=3) == ([22, 24, 21], False)  # too short for one from abroad
    assert find(api, "lond", country="US", limit=4) == ([22, 24, 21, 10], False)
    with api.session_factory() as db:
        for i in range(300, 312):
            db.add(Place(id=i, name="London", state=f"State {i}", country_code="US", latitude=1, longitude=1, population=9000, timezone="America/New_York"))
            db.flush()
            db.add(PlaceName(place_id=i, name_norm="london"))
        db.commit()
    for limit in (4, 8, 10):
        found, _ = find(api, "london", country="US", limit=limit)
        assert len(found) == limit and 10 in found and found[0] == 22


def test_the_country_name_comes_with_every_place(api):
    r = api.get("/v1/places/search", params={"q": "london", "country": "GB"}).json()["results"][0]
    assert (r["country_code"], r["country_name"], r["country_name_hi"]) == ("GB", "United Kingdom", "यूनाइटेड किंगडम")
    r = api.get("/v1/places/1").json()
    assert (r["country_name"], r["country_name_hi"]) == ("India", "भारत")


def test_misspelled_names_work_worldwide_and_stay_indian_without_a_country(api, engine):
    search.load_names(lambda: engine)
    assert find(api, "Glasgwo") == ([], False)
    assert find(api, "Glasgwo", country="US") == ([11], True)
    assert find(api, "Singapoor", country="MY") == ([30], True)
    assert find(api, "Lonodn", country="US") == ([24, 21, 10], True)  # equally close: at home first, then the biggest
    assert find(api, "Lonodn", country="GB") == ([10, 24, 21], True)
    assert find(api, "Dehli", country="US") == ([1], True)
    assert find(api, "Dehli") == ([1], True)


def test_for_india_the_list_fills_with_indian_places_first(api, engine):
    assert find(api, "lond", country="IN") == ([2, 10, 22, 24, 21], False)
    with api.session_factory() as db:
        for i in range(400, 412):
            db.add(Place(id=i, name=f"Londa {i}", country_code="IN", latitude=1, longitude=1, population=i, timezone="Asia/Kolkata"))
            db.flush()
            db.add(PlaceName(place_id=i, name_norm=f"londa {i}"))
        db.commit()
    for limit in (3, 10):
        assert find(api, "lond", country="IN", limit=limit) == find(api, "lond", limit=limit)
    assert find(api, "lond", country="IN", limit=15)[0] == find(api, "lond", limit=15)[0] + [10, 22]


def test_for_india_a_big_city_abroad_typed_in_full_takes_the_last_line(api, engine):
    def add(i, name, country, people, *others):
        db.add(Place(id=i, name=name, country_code=country, latitude=1, longitude=1, population=people, timezone="Asia/Kolkata"))
        db.flush()
        db.add_all(PlaceName(place_id=i, name_norm=normalize(n)) for n in (name, *others))
    with api.session_factory() as db:
        for i in range(12):
            add(700 + i, "Dubai" if i < 6 else f"Dubaiya {i}", "IN", 100 - i, "दुबई" if i < 6 else f"दुबईया {i}")
            add(720 + i, f"Hyderabad {i}", "IN", 0)
            add(740 + i, f"Parisar {i}", "IN", 0)
            add(760 + i, f"Tokya {i}", "IN", 0)
        add(800, "Dubai", "AE", 3790000, "दुबई", "dubayy")
        add(801, "Dubai", "US", 600000)  # big too, but only the biggest gets a line
        add(810, "Hyderabad", "IN", 6809970)
        add(811, "Hyderabad", "PK", 1732693)
        add(820, "Paris", "FR", 499999)  # not big enough
        add(830, "Tokyo", "JP", 8336599)
        add(831, "Tokyi", "IN", 5000)
        db.commit()
    for text in ("dubai", "Dubai ", "दुबई"):
        for limit in (4, 10):
            assert find(api, text, country="IN", limit=limit) == ([*range(700, 699 + limit), 800], False)
            assert find(api, text, limit=limit) == ([*range(700, 700 + limit)], False)  # without a country as before
    assert find(api, "dubai", country="IN", limit=20)[0] == [*range(700, 712), 800, 801]  # free lines: there once
    assert find(api, "dubayy", country="IN") == ([800], False)
    for text in ("duba", "du", "hyderabad", "paris"):
        for limit in (4, 10):
            assert find(api, text, country="IN", limit=limit) == find(api, text, limit=limit)
    assert find(api, "dubai", country="AE", limit=4)[0][0] == 800
    # No Indian place starts with it, so the similar Indian ones come first: the city still has the last line.
    search.load_names(lambda: engine)
    assert find(api, "tokyo", country="IN", limit=1) == ([830], True)
    assert find(api, "tokyo", country="IN", limit=2) == ([831, 830], True)
    assert find(api, "tokyu", country="IN", limit=1) == ([831], True)  # misspelled: no line kept


def test_for_india_a_place_abroad_never_pushes_out_an_indian_suggestion(api, engine):
    with api.session_factory() as db:
        for i, name, country in ((500, "Bengaluru", "IN"), (501, "Bengalore", "US"), (502, "Bangalur", "GB"), (503, "Bangalurtown", "US")):
            db.add(Place(id=i, name=name, country_code=country, latitude=1, longitude=1, population=200000, timezone="Asia/Kolkata"))
            db.flush()
            db.add(PlaceName(place_id=i, name_norm=normalize(name)))
        db.commit()
    search.load_names(lambda: engine)
    # Two mistakes from the Indian name, one from the American: the Indian one is still first, and kept when there is one line.
    assert find(api, "Bengaloru") == ([500], True)
    assert find(api, "Bengaloru", country="IN")[0][0] == 500
    assert find(api, "Bengalorr") == ([500], True)
    assert find(api, "Bengalorr", country="IN") == ([500, 501], True)
    assert find(api, "Bengalorr", country="IN", limit=1) == ([500], True)
    assert find(api, "Bengalorr", country="US")[0][0] == 501
    # Places abroad start with what was typed: without a country Bengaluru is suggested, so with India it is too.
    assert find(api, "Bangalur") == ([500], True)
    assert find(api, "Bangalur", country="IN") == ([500, 502, 503], True)
    assert find(api, "Bangalur", country="IN", limit=1) == ([500], True)
    assert find(api, "Bangalur", country="GB") == ([502, 503], False)
    assert find(api, "glasgow", country="IN") == ([11], False)  # nothing like it in India


def test_the_suggestions_for_india_survive_a_failed_read_of_the_world(api, engine, monkeypatch):
    def fail(_):
        raise RuntimeError
    monkeypatch.setattr(search, "_world", {})
    monkeypatch.setattr(search, "_read_world", fail)
    search.load_names(lambda: engine)
    assert find(api, "Dehli") == ([1], True)
    assert search._next_load - time.monotonic() <= search.SIMILAR_RETRY_SECONDS  # tried again soon


# ---------------------------------------------------------------- an unknown birth place

def test_countries_and_states_with_their_stand_ins(api):
    r = api.get("/v1/places/countries").json()["results"]
    assert [(c["code"], c["place_id"]) for c in r] == [("IN", 1), ("SG", 30), ("GB", 10), ("US", 20)]  # by English name
    assert r[2] == {"code": "GB", "name": "United Kingdom", "name_hi": "यूनाइटेड किंगडम", "place_id": 10}
    # Tennessee: more people live on Central time, though its biggest place here is on Eastern time.
    states = api.get("/v1/places/states", params={"country": "us"}).json()["results"]
    assert [(s["name"], s["place_id"]) for s in states] == [
        ("California", 23), ("Kentucky", 21), ("New Hampshire", 22), ("New York", 20), ("Ohio", 24), ("Tennessee", 26)]
    assert api.get("/v1/places/states", params={"country": "SG"}).json() == {"results": []}
    assert api.get("/v1/places/states").status_code == 422


def test_the_stand_ins_are_kept_in_memory(api, engine, monkeypatch, caplog):
    reads = []
    real = stand_in._read
    monkeypatch.setattr(stand_in, "_read", lambda db: reads.append(1) or real(db))
    h = login(api)
    for _ in range(2):
        api.get("/v1/places/countries")
        api.get("/v1/places/states", params={"country": "US"})
        assert make(api, h, place_id=23, birth_place_approximate=True)["place_name"] == "California, United States"
        assert make(api, h, place_id=1, birth_place_approximate=True)["place_name"] == "India"
    assert len(reads) == 1
    # A day later they are read again in the background; the old ones serve meanwhile, and stay when that fails.
    started = []
    monkeypatch.setattr(stand_in, "load_in_background", started.append)
    monkeypatch.setattr(stand_in, "_next_load", 0.0)
    before = stand_in.country_stand_ins(api.session_factory())
    assert len(started) == 1 and before["US"] == 20

    def fail(_):
        raise RuntimeError
    monkeypatch.setattr(stand_in, "_read", fail)
    monkeypatch.setattr(stand_in._log, "disabled", False)  # the Alembic run of the Postgres tests switches loggers off
    stand_in._load_unless_busy(started[0])
    assert "could not be read: RuntimeError" in caplog.text and stand_in._ids and stand_in._next_load > time.monotonic()
    with api.session_factory() as db:
        assert stand_in.country_stand_ins(db) == before
        db.query(Place).filter(Place.id == 20).delete()
        db.commit()
    monkeypatch.setattr(stand_in, "_read", real)
    stand_in._load_unless_busy(started[0])
    assert stand_in.country_stand_ins(api.session_factory())["US"] != 20


SETUP = {"first_name": "Asha", "last_name": "Rao", "date_of_birth": "1990-05-15", "birth_time": "10:00", "consent_version": "2026-11"}


def test_sign_up_with_only_the_state_or_the_country(api):
    h = login(api, consent=False)
    r = api.post("/v1/me/setup", headers=h, json={**SETUP, "birth_place_id": 23, "birth_place_approximate": True})
    assert r.status_code == 200 and r.json()["onboarded"] and r.json()["birth_place_approximate"] is True
    p = api.get("/v1/profiles", headers=h).json()[0]
    assert p["birth_place_approximate"] and p["place_name"] == "California, United States"
    assert p["timezone"] == "America/Los_Angeles" and p["time_known"] and p["moon_sign"]
    assert p["nakshatra"] is None and p["pada"] is None
    api.post("/v1/me/setup", headers=h, json={**SETUP, "birth_place_id": 20, "birth_place_approximate": True})
    assert api.get("/v1/profiles", headers=h).json()[0]["place_name"] == "United States"
    unknown_time = {**SETUP, "birth_time": None, "date_of_birth": find_days()[0][0].isoformat()}
    sub = login(api, "bob", consent=False)
    r = api.post("/v1/me/setup", headers=sub, json={**unknown_time, "birth_place_id": 30, "birth_place_approximate": True})
    assert r.status_code == 200, r.text
    assert api.get("/v1/profiles", headers=sub).json()[0]["place_name"] == "Singapore"
    # The town itself, sent the way every app does: exact again.
    r = api.post("/v1/me/setup", headers=h, json={**SETUP, "birth_place_id": 20})
    p = api.get("/v1/profiles", headers=h).json()[0]
    assert r.json()["birth_place_approximate"] is False and p["place_name"] == "New York City, New York" and p["nakshatra"]


def test_what_needs_the_exact_place_is_hidden_and_comes_back_with_the_city(api):
    h = login(api)
    p = make(api, h, place_id=23, birth_place_approximate=True)
    other = make(api, h, label="Mom", place_id=1)
    paths = [f"/v1/profiles/{p['id']}/kundli", f"/v1/profiles/{p['id']}/chart/navamsa", f"/v1/me/match/{other['id']}",
             "/v1/me/horoscope/planets", "/v1/me/reading/love"]
    assert [api.get(x, headers=h).status_code for x in paths] == [409] * 5
    card = api.get("/v1/me/horoscope", headers=h, params={"place_id": 20}).json()
    assert card["level"] == "A" and card["subject"]["rashi"] == p["moon_sign"]
    # An older app adds a birth time: the place stays approximate. A city makes it exact.
    assert api.patch(f"/v1/profiles/{p['id']}", headers=h, json={"birth_time": "11:00"}).json()["birth_place_approximate"]
    fixed = api.patch(f"/v1/profiles/{p['id']}", headers=h, json={"place_id": 23, "birth_place_approximate": False}).json()
    assert fixed["birth_place_approximate"] is False and fixed["nakshatra"]
    assert [api.get(x, headers=h).status_code for x in paths[:3]] == [200] * 3
    assert api.get("/v1/me/horoscope", headers=h, params={"place_id": 20}).json()["level"] == "B"


def test_the_flag_needs_a_place(api):
    h = login(api)
    body = {**BODY, "place_id": None, "lat": 1.0, "lon": 1.0, "birth_place_approximate": True}
    assert api.post("/v1/profiles", headers=h, json=body).status_code == 422
    p = make(api, h, place_id=1)
    assert api.patch(f"/v1/profiles/{p['id']}", headers=h, json={"birth_place_approximate": True}).status_code == 422


def test_saving_the_same_place_again_keeps_it_approximate(api):
    h = login(api)
    p = make(api, h, place_id=23, birth_place_approximate=True)

    def patch(**body):
        r = api.patch(f"/v1/profiles/{p['id']}", headers=h, json=body)
        assert r.status_code == 200, r.text
        return r.json()["birth_place_approximate"], r.json()["place_name"]
    assert patch(place_id=23, label="Me again") == (True, "California, United States")
    assert patch(place_id=20) == (False, "New York City, New York")
    assert patch(place_id=20) == (False, "New York City, New York")
    assert patch(place_id=23, birth_place_approximate=True)[0] is True
    assert patch(place_id=23, birth_place_approximate=False) == (False, "Los Angeles, California")


def test_dhruv_and_the_messages_do_not_use_what_is_not_known(api):
    h = login(api)
    make(api, h, place_id=23, birth_place_approximate=True)
    make(api, h, label="Mom", place_id=1)
    make(api, h, label="Dad", place_id=1, birth_time=None, birth_date=find_days()[0][0].isoformat())
    with api.session_factory() as db:
        user = db.scalar(select(User))
        me, mom, dad = user.profiles
        text = build_context(user, me, date(2025, 11, 5))
        assert "birth city unknown" in text and "ascendant (lagna)" not in text and "HOUSES" not in text and "birth star (nak" not in text
        assert "because your own birth city is missing" in text
        text = build_context(user, mom, date(2025, 11, 5))
        assert "because their birth city is missing" in text and "because their birth time is missing" in text and "HOUSES" in text
        assert "birth star mean" not in " ".join(welcome_copy(me, "en")[1])
        assert extras.life_period(type("C", (), {"profile": me})()) is None
        answer = decision.compose("job", "Asha", me, utcnow())["messages"][0]
        assert "Without your birth city I read" in answer["en"] and "जन्म का शहर न होने से" in answer["hi"]
        answer = decision.compose("marriage", "Asha", mom, utcnow(), partner=me)["messages"][1]
        assert "Without both birth cities" in answer["en"] and "दोनों का जन्म का शहर न होने से" in answer["hi"]
        answer = decision.compose("marriage", "Asha", me, utcnow(), partner=dad)["messages"][1]
        assert "Without both birth times" in answer["en"]


def test_moon_sign_of_an_approximate_place(api):
    h = login(api)
    body = {"birth_date": "1990-05-15", "place_id": 23, "birth_place_approximate": True}
    r = api.post("/v1/moon-sign", headers=h, json={**body, "birth_time": "10:00"}).json()
    assert r["moon_sign"] and r["needs_choice"] is False and r["nakshatra"] is None
    assert api.post("/v1/moon-sign", headers=h, json=body).status_code == 200


# ---------------------------------------------------------------- the name hint, and which astrology

def test_the_name_hint_is_only_for_births_in_india(api):
    h = login(api)

    def hint(day, place):
        return api.post("/v1/moon-sign", headers=h, json={"birth_date": day.isoformat(), "place_id": place, "first_name": name}).json()

    # A first name that points to one of the two signs, on a day with two signs both in India and in England.
    from astrodaily.calc import namesyl
    for i in range(400):
        day = date.fromordinal(date(1996, 1, 1).toordinal() + i)
        cands = moonsign.candidate_signs(day, "Asia/Kolkata", None)
        name = next((n for n in ("Asha", "Rahul", "Priya", "Deepak", "Mohan") if namesyl.hint(n, cands)), None)
        if len(cands) == 2 and cands == moonsign.candidate_signs(day, "Europe/London", None) and name:
            break
    assert hint(day, 1)["name_hint"] is not None
    abroad = hint(day, 10)
    assert abroad["needs_choice"] and abroad["name_hint"] is None


def test_which_astrology_is_saved_exported_and_deleted(api):
    h = login(api, consent=False)
    assert api.get("/v1/me", headers=h).json()["astrology_known"] is None
    r = api.post("/v1/me/setup", headers=h, json={**SETUP, "birth_place_id": 10, "astrology_known": "western"})
    assert r.json()["astrology_known"] == "western"
    # An older app saves the page again without the answer: it stays.
    assert api.post("/v1/me/setup", headers=h, json={**SETUP, "birth_place_id": 10}).json()["astrology_known"] == "western"
    assert api.patch("/v1/me", headers=h, json={"astrology_known": "not_sure"}).json()["astrology_known"] == "not_sure"
    assert api.patch("/v1/me", headers=h, json={"astrology_known": "chinese"}).status_code == 422
    export = api.get("/v1/me/export", headers=h).json()
    assert export["account"]["astrology_known"] == "not_sure" and export["profiles"][0]["birth_place_approximate"] is False
    assert api.delete("/v1/me", headers=h).status_code == 204
    with api.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0
