import logging
import threading
import time
from array import array
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from ..models import Place, PlaceName
from .countries import HOME
from .normalize import normalize

_log = logging.getLogger(__name__)

MIN_QUERY_LENGTH = 2
SIMILAR_MIN_QUERY_LENGTH = 4
SIMILAR_MIN_POPULATION = 1000
SIMILAR_REFRESH_SECONDS = 24 * 3600  # places change only with a re-import (docs/places-data.md)
SIMILAR_RETRY_SECONDS = 5 * 60  # after an error, or when there are no places yet


def search_places(db: Session, query: str, limit: int = 10, country: str | None = None) -> list[Place]:
    """Prefix search over place names (English, alternate and Hindi). Biggest places first. Without ``country`` only
    India's places; with it (the person's own country) the whole world's, that country's places first. For India the
    others only fill the lines that are left."""
    q = normalize(query)
    if len(q) < MIN_QUERY_LENGTH:
        return []
    if country is None:
        return _starting_with(db, q, limit, Place.country_code == HOME)
    own = _starting_with(db, q, limit, Place.country_code == country)
    # Outside India the other countries always get a few lines: a big city abroad must not vanish behind namesakes at home
    # (the United States alone has a dozen Londons).
    kept = 0 if country == HOME else _ABROAD_LINES * limit // 10
    others = _starting_with(db, q, max(limit - len(own), kept), Place.country_code != country)
    return own[:limit - len(others)] + others


_ABROAD_LINES = 3  # of ten


BIG_CITY = 500_000  # people


def with_big_city_abroad(db: Session, query: str, found: list[Place], limit: int) -> list[Place]:
    """For India, whose own places fill the list: when the text is the whole name of a big city abroad ("dubai"), and no
    Indian place of that name is as big, the city takes the last line."""
    q = normalize(query)
    if len(q) < MIN_QUERY_LENGTH:
        return found
    biggest = db.scalar(select(Place).join(PlaceName, PlaceName.place_id == Place.id).where(PlaceName.name_norm == q)
                        .order_by(Place.population.desc(), Place.country_code != HOME, Place.id).limit(1))
    if biggest is None or biggest.country_code == HOME or biggest.population < BIG_CITY or biggest.id in {p.id for p in found}:
        return found
    return found[:limit - 1] + [biggest]


def _starting_with(db: Session, q: str, limit: int, where: ColumnElement[bool]) -> list[Place]:
    if limit < 1:
        return []
    matching = select(PlaceName.place_id).where(PlaceName.name_norm.startswith(q, autoescape=True))
    # Also match the Hindi name kept on the place itself: places imported before the importer fix may lack a Hindi
    # row in place_names (the name cap cut it off for places with many alternate names).
    stmt = (
        select(Place)
        .where(or_(Place.id.in_(matching), Place.name_hi.startswith(q, autoescape=True)), where)
        .order_by(Place.population.desc(), Place.name, Place.id)
        .limit(limit)
    )
    found: list[Place] = []
    offset = 0
    while True:  # once, or again when repeats left lines free
        page = list(db.scalars(stmt.offset(offset)))
        found = _without_repeats(found + page)
        if len(found) >= limit or len(page) < limit:
            return found[:limit]
        offset += limit


def _without_repeats(places: list[Place]) -> list[Place]:
    """Of places that look the same in a list (name, state and district) only the first. India's stay as they are."""
    seen: dict[object, Place] = {}
    for p in places:
        seen.setdefault(p.id if p.country_code == HOME else (p.country_code, p.state, p.district, p.name), p)
    return list(seen.values())


# The names of the bigger places, by length, kept in memory: about 22,000 names of 7,000 places, a few MB. Comparing
# them here takes a few milliseconds and works the same on Postgres and SQLite, without an extension or another index.
# A background thread reads them, at startup and then once a day, so no search ever waits for it.
_Name = tuple[str, int, int, int]  # normalised name, its letters, place id, population
_names: dict[int, list[_Name]] = {}  # India's


@dataclass
class _Row:
    """Names of one length outside India. There are over 200,000, so they are packed: the i-th name is the i-th slice of
    ``text``, and its letters, place, and the place's population and country are the i-th item of each array."""
    text: str = ""
    letters: array = field(default_factory=lambda: array("Q"))
    places: array = field(default_factory=lambda: array("i"))
    populations: array = field(default_factory=lambda: array("i"))
    countries: array = field(default_factory=lambda: array("H"))


_world: dict[int, _Row] = {}
_next_load = 0.0  # time.monotonic() from when they may be read (again)
_loading = False
_lock = threading.Lock()  # for the three above; never held while reading the database


def _letters(text: str) -> int:
    """The letters of a name as bits. One typing mistake takes away at most one and adds at most one, which rules most
    names out."""
    bits = 0
    for ch in text:
        bits |= 1 << (ord(ch) % 64)
    return bits


def _near(a: int, b: int, most: int) -> bool:
    return (a & ~b).bit_count() <= most and (b & ~a).bit_count() <= most


def _read_names(bind: Engine | Connection) -> dict[int, list[_Name]]:
    with Session(bind) as db:
        rows = db.execute(select(PlaceName.name_norm, Place.name_hi, Place.id, Place.population)
                          .join(Place, Place.id == PlaceName.place_id)
                          .where(Place.population >= SIMILAR_MIN_POPULATION, Place.country_code == HOME)).all()
    found = {(name, place_id, population)
             for name_norm, name_hi, place_id, population in rows
             for name in (name_norm, normalize(name_hi or "")) if name}
    by_length: dict[int, list[_Name]] = {}
    for name, place_id, population in found:
        by_length.setdefault(len(name), []).append((name, _letters(name), place_id, population))
    return by_length


def _packed(code: str) -> int:
    return ord(code[0]) << 8 | ord(code[1])


def _read_world(bind: Engine | Connection) -> dict[int, _Row]:
    rows: dict[int, _Row] = {}
    texts: dict[int, list[str]] = {}
    with Session(bind) as db:
        for name, place_id, population, country in db.execute(
                select(PlaceName.name_norm, Place.id, Place.population, Place.country_code)
                .join(Place, Place.id == PlaceName.place_id)
                .where(Place.population >= SIMILAR_MIN_POPULATION, Place.country_code != HOME)
                .execution_options(yield_per=5000)):
            row = rows.setdefault(len(name), _Row())
            texts.setdefault(len(name), []).append(name)
            row.letters.append(_letters(name))
            row.places.append(place_id)
            row.populations.append(population)
            row.countries.append(_packed(country))
    for length, row in rows.items():
        row.text = "".join(texts.pop(length))
    return rows


def load_names(get_bind: Callable[[], Engine | Connection]) -> None:
    """Reads the names if it is time and nobody else is reading them. Never raises: after an error, or with no places
    imported yet, the names there were stay and it is tried again in a few minutes."""
    global _names, _world, _next_load, _loading
    with _lock:
        if _loading or time.monotonic() < _next_load:
            return
        _loading = True
    found: dict[int, list[_Name]] = {}
    done = False
    try:
        found = _read_names(get_bind())
        if found:
            _world = _read_world(get_bind())
            done = True
    except Exception as exc:
        _log.warning("The place names could not be read: %s", type(exc).__name__)
    finally:
        with _lock:
            _names = found or _names
            _next_load = time.monotonic() + (SIMILAR_REFRESH_SECONDS if done else SIMILAR_RETRY_SECONDS)
            _loading = False


def load_names_in_background(get_bind: Callable[[], Engine | Connection]) -> None:
    if not _loading and time.monotonic() >= _next_load:
        threading.Thread(target=load_names, args=(get_bind,), name="place-names", daemon=True).start()


def _mistakes(a: str, b: str, most: int) -> int:
    """How many letters must be added, dropped, changed or swapped with their neighbour to turn a into b. Stops
    counting above ``most``."""
    before: list[int] = []
    last = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            n = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                n = min(n, before[j - 2] + 1)
            row.append(n)
        if min(row) > most:
            return most + 1
        before, last = last, row
    return last[-1]


def similar_places(db: Session, query: str, limit: int = 10, country: str | None = None) -> list[Place]:
    """Places whose name is spelled almost like the query, for when the prefix search finds nothing. The closest first,
    then the biggest. One mistake is allowed, two in a name of 8 letters or more. Finds nothing until the names
    have been read. Without ``country`` only India's places; with it the whole world's, of equally close ones that
    country's first. For India all of its own come first."""
    q = normalize(query)
    if len(q) < SIMILAR_MIN_QUERY_LENGTH:
        return []
    most, letters = (2 if len(q) >= 8 else 1), _letters(q)
    bind = db.get_bind()
    load_names_in_background(lambda: bind)  # only if it is time; this search uses the names there are now
    names, world = _names, _world if country else {}
    best: dict[int, tuple[int, bool, int, int]] = {}  # place id -> what it is ordered by

    def compare(name: str, place_id: int, abroad: bool, population: int) -> None:
        n = _mistakes(q, name, most)
        if n <= most and (place_id not in best or n < best[place_id][0]):
            best[place_id] = (n, abroad, -population, place_id)

    for length in range(len(q) - most, len(q) + most + 1):
        for name, its_letters, place_id, population in names.get(length, ()):
            if _near(letters, its_letters, most):
                compare(name, place_id, country not in (None, HOME), population)
        row = world.get(length)
        if row is None:
            continue
        near = [i for i, its_letters in enumerate(row.letters)
                if (letters & ~its_letters).bit_count() <= most and (its_letters & ~letters).bit_count() <= most]
        for i in near:
            compare(row.text[i * length:(i + 1) * length], row.places[i], row.countries[i] != _packed(country), row.populations[i])
    # For India its own places first, however close one abroad is.
    order = (lambda i: (best[i][1], best[i])) if country == HOME else best.__getitem__
    ids = sorted(best, key=order)[:2 * limit]
    if not ids:
        return []
    places = {p.id: p for p in db.scalars(select(Place).where(Place.id.in_(ids)))}
    return _without_repeats([places[i] for i in ids if i in places])[:limit]
