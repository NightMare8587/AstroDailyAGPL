from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from . import __version__
from .api.admin_routes import router as admin_router
from .api.app_routes import router as app_router
from .api.auth_routes import router as auth_router
from .api.billing_routes import router as billing_router
from .api.chat_routes import quick_ask_router, router as chat_router
from .api.daily_text_routes import router as daily_text_router
from .api.decision_routes import router as decision_router
from .api.dhruv_routes import router as dhruv_router
from .api.fast_routes import router as fast_router
from .api.chart_kind_routes import router as chart_kind_router
from .api.love_routes import router as love_router
from .api.muhurta_routes import router as muhurta_router
from .api.match_routes import router as match_router
from .api.planet_card_routes import router as planet_card_router
from .api.sky_routes import router as sky_router
from .api.sound_routes import router as sound_router
from .api.google_billing_routes import router as google_billing_router
from .api.razorpay_routes import router as razorpay_router
from .api.widget_routes import card_router as widget_card_router, token_router as widget_token_router
from .api.horoscope_routes import feedback_router, me_router as horoscope_me_router
from .api.horoscope_routes import profile_router as horoscope_profile_router
from .api.horoscope_routes import router as horoscope_router
from .api.kundli_routes import router as kundli_router
from .api.legal_routes import router as legal_router
from .api.media_routes import router as media_router
from .api.moonsign_routes import router as moonsign_router
from .api.notification_routes import router as notification_router
from .api.places_routes import router as places_router
from .api.profile_routes import export_router, router as profile_router
from .api.routes import router
from .api.user_routes import router as user_router
from .billing.paywall import gate
from .calc import ephem
from .config import get_settings
from .db import get_engine
from .places import search as place_search
from .places import stand_in

settings = get_settings()
ephem.configure(settings.ephemeris_path)

# What an account behind the hard paywall may not use until it subscribes (does nothing while the switch is off).
paid = [Depends(gate)]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if get_settings().database_url:
        place_search.load_names_in_background(get_engine)  # startup does not wait for it, nor fail with it
        stand_in.load_in_background(get_engine)
    yield


app = FastAPI(title="AstroDaily API", version=__version__, lifespan=lifespan)
app.include_router(router)
app.include_router(app_router)
app.include_router(auth_router)
app.include_router(user_router)
app.include_router(export_router)
app.include_router(decision_router)
app.include_router(notification_router)
app.include_router(dhruv_router)
app.include_router(chat_router, dependencies=paid)
app.include_router(quick_ask_router, dependencies=paid)
app.include_router(billing_router)
app.include_router(places_router)
app.include_router(kundli_router)
app.include_router(legal_router)
app.include_router(media_router)
app.include_router(moonsign_router)
app.include_router(profile_router)
app.include_router(horoscope_router, dependencies=paid)
app.include_router(feedback_router)
app.include_router(horoscope_profile_router, dependencies=paid)
app.include_router(daily_text_router, dependencies=paid)
app.include_router(chart_kind_router, dependencies=paid)
app.include_router(love_router, dependencies=paid)
app.include_router(muhurta_router, dependencies=paid)
app.include_router(match_router, dependencies=paid)
app.include_router(planet_card_router, dependencies=paid)
app.include_router(widget_token_router, dependencies=paid)
app.include_router(widget_card_router, dependencies=paid)
app.include_router(horoscope_me_router, dependencies=paid)
app.include_router(sound_router)
app.include_router(google_billing_router)
app.include_router(razorpay_router)
app.include_router(admin_router)
app.include_router(sky_router, dependencies=paid)
app.include_router(fast_router, dependencies=paid)
