import logging
import threading
import time
from collections.abc import Callable

from sqlalchemy import or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from ..models import Place, PlaceName
from .normalize import normalize

_log = logging.getLogger(__name__)

MIN_QUERY_LENGTH = 2
SIMILAR_MIN_QUERY_LENGTH = 4
SIMILAR_MIN_POPULATION = 1000
SIMILAR_REFRESH_SECONDS = 24 * 3600  # places change only with a re-import (docs/places-data.md)
SIMILAR_RETRY_SECONDS = 5 * 60  # after an error, or when there are no places yet


def search_places(db: Session, query: str, limit: int = 10) -> list[Place]:
    """Prefix search over place names (English, alternate and Hindi). Biggest places first."""
    q = normalize(query)
    if len(q) < MIN_QUERY_LENGTH:
        return []
    matching = select(PlaceName.place_id).where(PlaceName.name_norm.startswith(q, autoescape=True))
    # Also match the Hindi name kept on the place itself: places imported before the importer fix may lack a Hindi
    # row in place_names (the name cap cut it off for places with many alternate names).
    stmt = (
        select(Place)
        .where(or_(Place.id.in_(matching), Place.name_hi.startswith(q, autoescape=True)))
        .order_by(Place.population.desc(), Place.name, Place.id)
        .limit(limit)
    )
    return list(db.scalars(stmt))


# The names of the bigger places, by length, kept in memory: about 22,000 names of 7,000 places, a few MB. Comparing
# them here takes a few milliseconds and works the same on Postgres and SQLite, without an extension or another index.
# A background thread reads them, at startup and then once a day, so no search ever waits for it.
_Name = tuple[str, int, int, int]  # normalised name, its letters, place id, population
_names: dict[int, list[_Name]] = {}
_next_load = 0.0  # time.monotonic() from when they may be read (again)
_loading = False
_lock = threading.Lock()  # for the three above; never held while reading the database


def _letters(text: str) -> int:
    """The letters of a name as bits. One typing mistake changes at most two of them, which rules most names out."""
    bits = 0
    for ch in text:
        bits |= 1 << (ord(ch) % 64)
    return bits


def _read_names(bind: Engine | Connection) -> dict[int, list[_Name]]:
    with Session(bind) as db:
        rows = db.execute(select(PlaceName.name_norm, Place.name_hi, Place.id, Place.population)
                          .join(Place, Place.id == PlaceName.place_id)
                          .where(Place.population >= SIMILAR_MIN_POPULATION)).all()
    found = {(name, place_id, population)
             for name_norm, name_hi, place_id, population in rows
             for name in (name_norm, normalize(name_hi or "")) if name}
    by_length: dict[int, list[_Name]] = {}
    for name, place_id, population in found:
        by_length.setdefault(len(name), []).append((name, _letters(name), place_id, population))
    return by_length


def load_names(get_bind: Callable[[], Engine | Connection]) -> None:
    """Reads the names if it is time and nobody else is reading them. Never raises: after an error, or with no places
    imported yet, the names there were stay and it is tried again in a few minutes."""
    global _names, _next_load, _loading
    with _lock:
        if _loading or time.monotonic() < _next_load:
            return
        _loading = True
    found: dict[int, list[_Name]] = {}
    try:
        found = _read_names(get_bind())
    except Exception as exc:
        _log.warning("The place names could not be read: %s", type(exc).__name__)
    finally:
        with _lock:
            _names = found or _names
            _next_load = time.monotonic() + (SIMILAR_REFRESH_SECONDS if found else SIMILAR_RETRY_SECONDS)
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


def similar_places(db: Session, query: str, limit: int = 10) -> list[Place]:
    """Places whose name is spelled almost like the query, for when the prefix search finds nothing. The closest first,
    then the biggest. One mistake is allowed, two in a name of 8 letters or more. Finds nothing until the names
    have been read."""
    q = normalize(query)
    if len(q) < SIMILAR_MIN_QUERY_LENGTH:
        return []
    most, letters = (2 if len(q) >= 8 else 1), _letters(q)
    bind = db.get_bind()
    load_names_in_background(lambda: bind)  # only if it is time; this search uses the names there are now
    names = _names
    best: dict[int, tuple[int, int, int]] = {}  # place id -> what it is ordered by
    for length in range(len(q) - most, len(q) + most + 1):
        for name, its_letters, place_id, population in names.get(length, ()):
            if (letters ^ its_letters).bit_count() > 2 * most:
                continue
            n = _mistakes(q, name, most)
            if n <= most and (place_id not in best or n < best[place_id][0]):
                best[place_id] = (n, -population, place_id)
    ids = sorted(best, key=best.__getitem__)[:limit]
    if not ids:
        return []
    places = {p.id: p for p in db.scalars(select(Place).where(Place.id.in_(ids)))}
    return [places[i] for i in ids if i in places]
