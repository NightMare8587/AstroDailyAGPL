import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Place
from ..places.countries import COUNTRIES, HOME
from ..places.normalize import normalize
from ..places.search import MIN_QUERY_LENGTH, search_places, similar_places, with_big_city_abroad
from ..places.stand_in import country_stand_ins, state_stand_ins
from ..ratelimit import limit
from .schemas import PlaceOut

_log = logging.getLogger(__name__)

SEARCH_PATH = "/v1/places/search"


class _HideTypedPlace(logging.Filter):
    """Cuts the query off this search's lines in uvicorn's access log: a birth place somebody typed is personal data."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(SEARCH_PATH if isinstance(a, str) and a.startswith((SEARCH_PATH + "?", SEARCH_PATH + "/")) else a
                                for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_HideTypedPlace())

router = APIRouter(prefix="/v1/places", tags=["places"],
                   dependencies=[Depends(limit("places", "rate_limit_default_per_minute"))])

ATTRIBUTION = "Place data from GeoNames (https://www.geonames.org), licensed CC BY 4.0"


class PlaceSearchOut(BaseModel):
    results: list[PlaceOut]
    similar: bool = False  # nothing starts with what was typed; these are places spelled almost like it
    attribution: str = ATTRIBUTION


@router.get("/search", response_model=PlaceSearchOut)
def search(
    q: str = Query(..., max_length=100, description=f"Start of a place name, English or Hindi (min {MIN_QUERY_LENGTH} letters)"),
    limit_: int = Query(10, alias="limit", ge=1, le=20),
    country: str | None = Query(None, pattern="^[A-Za-z]{2}$", description=(
        "The person's country (ISO code): searches the whole world, that country first. Without it, only India.")),
    db: Session = Depends(get_db),
) -> PlaceSearchOut:
    country = country.upper() if country else None
    found = search_places(db, q, limit_, country)
    similar = False
    # Places abroad must not hide the suggestions from India that somebody in India gets when nothing there matches.
    only_abroad = country == HOME and bool(found) and found[0].country_code != HOME
    if (not found or only_abroad) and len(normalize(q)) >= MIN_QUERY_LENGTH:
        near = [p for p in similar_places(db, q, limit_, country) if not only_abroad or p.country_code == HOME]
        similar = bool(near)
        found = (near + found)[:limit_]
        # Only the outcome, to count them. A warning, because the server does not print anything below that.
        _log.warning("Place search without a match: %s", "similar" if similar else "abroad" if found else "none")
    if country == HOME:
        found = with_big_city_abroad(db, q, found, limit_)
    return PlaceSearchOut(results=[PlaceOut.from_place(p) for p in found], similar=similar)


class CountryOut(BaseModel):
    code: str
    name: str
    name_hi: str
    place_id: int  # the place that stands in for it when the person knows no more: send it with birth_place_approximate


class CountriesOut(BaseModel):
    results: list[CountryOut]


class StateOut(BaseModel):
    name: str
    place_id: int


class StatesOut(BaseModel):
    results: list[StateOut]


@router.get("/countries", response_model=CountriesOut)
def countries(db: Session = Depends(get_db)) -> CountriesOut:
    """For someone who does not know where they were born: the countries we have places in, by English name."""
    ids = country_stand_ins(db)
    return CountriesOut(results=[CountryOut(code=c, name=en, name_hi=hi, place_id=ids[c])
                                 for c, (en, hi) in sorted(COUNTRIES.items(), key=lambda x: normalize(x[1][0])) if c in ids])


@router.get("/states", response_model=StatesOut)
def country_states(country: str = Query(pattern="^[A-Za-z]{2}$"), db: Session = Depends(get_db)) -> StatesOut:
    """The states (provinces, emirates) of a country. Empty when it has none (Singapore)."""
    found = state_stand_ins(db, country.upper())
    return StatesOut(results=[StateOut(name=n, place_id=i) for n, i in sorted(found.items(), key=lambda x: normalize(x[0]))])


@router.get("/{place_id}", response_model=PlaceOut)
def get_place(place_id: int, db: Session = Depends(get_db)) -> PlaceOut:
    place = db.get(Place, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Place not found")
    return PlaceOut.from_place(place)
