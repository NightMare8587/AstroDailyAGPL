import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Place
from ..places.normalize import normalize
from ..places.search import MIN_QUERY_LENGTH, search_places, similar_places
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
    db: Session = Depends(get_db),
) -> PlaceSearchOut:
    found = search_places(db, q, limit_)
    similar = False
    if not found and len(normalize(q)) >= MIN_QUERY_LENGTH:
        found = similar_places(db, q, limit_)
        similar = bool(found)
        # Only the outcome, to count them. A warning, because the server does not print anything below that.
        _log.warning("Place search without a match: %s", "similar" if similar else "none")
    return PlaceSearchOut(results=[PlaceOut.from_place(p) for p in found], similar=similar)


@router.get("/{place_id}", response_model=PlaceOut)
def get_place(place_id: int, db: Session = Depends(get_db)) -> PlaceOut:
    place = db.get(Place, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Place not found")
    return PlaceOut.from_place(place)
