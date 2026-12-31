"""A place to stand in for a birth place the person does not know: they choose the country and, if they know it, the state.

It is the biggest place in the time zone most people there live in, so the clock is right for as many as possible."""
import logging
import threading
import time
from collections.abc import Callable

from sqlalchemy import and_, func, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from ..models import Place
from .countries import HOME
from .search import SIMILAR_REFRESH_SECONDS, SIMILAR_RETRY_SECONDS

_log = logging.getLogger(__name__)

# (country, state) -> the id of its stand-in; the state is None for the whole country. Kept in memory like the names in
# search.py: working them out reads every place outside India, so it is done at startup and then once a day.
_ids: dict[tuple[str, str | None], int] = {}
_next_load = 0.0  # time.monotonic() from when they may be read again
_lock = threading.Lock()  # held by the one that reads them


def _read(db: Session) -> dict[tuple[str, str | None], int]:
    found: dict[tuple[str, str | None], int] = {}
    # India has half a million villages without a population in our data; a stand-in is never one of them.
    where = (Place.country_code != HOME) | (Place.population > 0)
    for area in ((Place.country_code,), (Place.country_code, Place.state)):
        zones = (select(*area, Place.timezone,
                        func.row_number().over(partition_by=area, order_by=(func.sum(Place.population).desc(), Place.timezone))
                        .label("rank"))
                 .where(where, *(a.is_not(None) for a in area)).group_by(*area, Place.timezone).subquery())
        places = (select(*area, Place.id,
                         func.row_number().over(partition_by=area, order_by=(Place.population.desc(), Place.id)).label("rank"))
                  .join(zones, and_(zones.c.rank == 1, zones.c.timezone == Place.timezone, *(zones.c[a.key] == a for a in area)))
                  .where(where).subquery())
        for *names, place_id in db.execute(select(*(places.c[a.key] for a in area), places.c.id).where(places.c.rank == 1)):
            found[names[0], names[1] if len(names) == 2 else None] = place_id
    return found


def _load(db: Session) -> None:
    global _ids, _next_load
    _ids = _read(db)
    abroad = any(country != HOME for country, _ in _ids)  # else the world is not imported yet: look again soon
    _next_load = time.monotonic() + (SIMILAR_REFRESH_SECONDS if abroad else SIMILAR_RETRY_SECONDS)


def _load_unless_busy(get_bind: Callable[[], Engine | Connection]) -> None:
    global _next_load
    if not _lock.acquire(blocking=False):
        return
    try:
        with Session(get_bind()) as db:
            _load(db)
    except Exception as exc:  # those there were stay
        _log.warning("The stand-in places could not be read: %s", type(exc).__name__)
        _next_load = time.monotonic() + SIMILAR_RETRY_SECONDS
    finally:
        _lock.release()


def load_in_background(get_bind: Callable[[], Engine | Connection]) -> None:
    threading.Thread(target=_load_unless_busy, args=(get_bind,), name="stand-ins", daemon=True).start()


def _all(db: Session) -> dict[tuple[str, str | None], int]:
    if not _ids:  # asked before the first read is done: wait for it
        with _lock:
            if not _ids:
                _load(db)
    elif time.monotonic() >= _next_load:
        bind = db.get_bind()
        load_in_background(lambda: bind)
    return _ids


def country_stand_ins(db: Session) -> dict[str, int]:
    return {country: i for (country, state), i in _all(db).items() if state is None}


def country_stand_in(db: Session, country: str) -> int | None:
    return _all(db).get((country, None))


def state_stand_ins(db: Session, country: str) -> dict[str, int]:
    return {state: i for (its_country, state), i in _all(db).items() if its_country == country and state is not None}
