import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from ..billing import paywall
from ..models import Place, User, primary_profile
from ..places.countries import COUNTRIES


class PlaceOut(BaseModel):
    id: int
    name: str
    name_hi: str | None
    state: str | None
    district: str | None
    country_code: str
    country_name: str | None = None
    country_name_hi: str | None = None
    latitude: float
    longitude: float
    population: int
    timezone: str

    @classmethod
    def from_place(cls, p: Place) -> "PlaceOut":
        country, country_hi = COUNTRIES.get(p.country_code, (None, None))
        return cls(id=p.id, name=p.name, name_hi=p.name_hi, state=p.state, district=p.district,
                   country_code=p.country_code, country_name=country, country_name_hi=country_hi,
                   latitude=p.latitude, longitude=p.longitude,
                   population=p.population, timezone=p.timezone)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    first_name: str | None = None
    last_name: str | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    # True once the setup page is done: names, date of birth and a birth profile (gender is optional).
    onboarded: bool = False
    picture_url: str | None
    language: str
    consent_version: str | None
    home_place: PlaceOut | None = None
    # Only the country or state of birth is known, so there is no rising sign and no houses.
    birth_place_approximate: bool = False
    astrology_known: str | None = None  # vedic | western | not_sure; null when never answered
    # The hard paywall for new accounts: whether it applies to this account, and whether it is locked right now.
    hard_paywall: bool = False
    locked: bool = False
    open_start: bool = False
    early_paywall: bool = False

    @classmethod
    def from_user(cls, user: User) -> "UserOut":
        own = primary_profile(user)
        return cls(id=user.id, email=user.email, name=user.name, first_name=user.first_name,
                   last_name=user.last_name, date_of_birth=user.date_of_birth, gender=user.gender,
                   onboarded=bool(user.first_name and user.last_name and user.date_of_birth and user.profiles),
                   picture_url=user.picture_url,
                   language=user.language, consent_version=user.consent_version,
                   home_place=PlaceOut.from_place(user.home_place) if user.home_place else None,
                   birth_place_approximate=own is not None and own.birth_place_approximate,
                   astrology_known=user.astrology_known,
                   hard_paywall=paywall.applies(user), locked=paywall.is_locked(user),
                   open_start=paywall.open_start(user), early_paywall=paywall.early_paywall(user))


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut
