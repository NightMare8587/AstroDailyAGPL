"""The daily notification plan: up to six messages a day in six places (docs/notifications.md, "The daily plan").

Off unless NOTIFY_PLAN_ENABLED. It serves only accounts with a phone whose app can open every target it sends
(``DeviceToken.plan``); everyone else keeps the messages of the other modules, which leave these accounts out.

Each run works out, for every person whose local time is inside a place right now, whether something true is left for that
place, and sends at most one pool message. Worship, fast and trial-end messages always go out and use up a place. Every
send is claimed in ``notification_log`` (one row per person, place and local day), so a run can be repeated or retried.
"""
import logging
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from functools import cached_property, lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..api.planet_card_routes import FREE_CARD_AREA
from ..billing import paywall
from ..billing.service import aware, is_premium
from ..calc import daily_rules, yogas, zodiac
from ..calc.fasts import FAST_KINDS, normalize_fast_kinds, upcoming_fasts
from ..calc.festivals import festival_days
from ..calc.kundli import compute_chart, resolve_birth_moment
from ..calc.muhurta import DIRECTIONS, DISHA_SHOOL
from ..calc.panchang import daily_panchang
from ..calc.transits import sign_at
from ..chat import followups
from ..chat.service import local_allowance, messages_today
from ..config import get_settings
from ..content import yoga_text
from ..content.apply import localize
from ..content.catalog import Catalog
from ..horoscope import service
from ..models import (BirthProfile, ChatUsage, DeviceToken, FeatureOpen, NotificationLog, NotificationPrefs, User,
                      primary_profile, utcnow)
from ..sky import events as sky_events
from . import extras, offers, plan_sky
from .dispatch import DHRUV_PREFIX, MAX_ATTEMPTS, RunResult, pending_followups, user_location
from .inbox import record as record_inbox
from .message import AREA_PLANET, daily_push
from .plan_texts import TEXTS, Text
from .sender import Push, Sender
from .transit import events_between, heads_up_push, transit_push

log = logging.getLogger("astrodaily.notify")

PLAN_VERSION = 1      # the lowest DeviceToken.plan the plan writes to
PREFIX = "p:"         # every log kind of the plan (16 characters at most)
QUIET_FROM, QUIET_UNTIL = time(22), time(7)  # nothing at all between them, local time
LATE = timedelta(minutes=45)
GAP = 90              # minutes between two messages
SKY_GAP = 60          # ... after a sky message that had to wait for the sunset or for another message
TTL = 3600            # seconds the push service keeps a message for a phone that is offline
SLOTS = ("m1", "m2", "e1", "e2", "n1", "n2")
# A lower daily number closes places from the end of this: 4 = no 10:00 and no 21:45, 2 = planets and sky.
PRIORITY = ("m1", "n1", "e2", "e1", "m2", "n2")
AT = {"m2": time(10), "e1": time(17), "e2": time(18, 45), "n1": time(20, 15), "n2": time(21, 45)}
WORSHIP_AT, TRIAL_AT, FAST_AT = time(7), time(10), time(19)
M1_DEFAULT, M1_LATEST = time(7, 30), time(21)
CHANNEL = {"m1": "morning", "m2": "morning", "e1": "evening", "e2": "evening", "n1": "night", "n2": "night"}
FAST_CHANNEL, OFFER_CHANNEL = "fasts_worship", "offers"
SENT = ("sending", "sent")
HISTORY_DAYS = 30
TEXT_REPEAT_DAYS = 14
REST_AFTER, REST_DAYS = 3, 14  # a feature ignored three times rests
DAILY_FEATURES = ("planets", "solar")  # the two that come every day and never rest
TEXT_BY_ID = {t.id: t for t in TEXTS}
# What the app calls its screens, as the plan's feature names.
APP_FEATURES = {"planet_story": "planets", "calendar": "festival", "day": "festival", "chart_meaning": "chart",
                "dhruv_voice": "ask", "dhruv_photo": "ask", "all_times": "best_time"}
FEATURES = frozenset({t.feature for t in TEXTS} | {"worship"})
# Log templates that are not a pool text: which feature each one shows.
OTHER_TEMPLATES = {"day": "your_day", "week": "week", "worship": "worship", "fast": "fasts", "period": "dasha",
                   "transit": "sky", "transit_soon": "sky", "moon": "sky", "ekadashi": "fasts"}
TARGET = {"colour": "today:colour", "food": "today:food", "travel": "today:travel", "haircut": "today:hair",
          "your_day": "today", "rahu": "today:rahu", "horoscope": "today:horoscope", "best_time": "today:best_time",
          "festival": "calendar"}
STAR_TEXTS = {"67": "lubdhak", "68": "rohini", "69": "krittika", "70": "ardra", "71": "dhruv"}
_BRACES = re.compile(r"\{([^}]*)\}")


def plan_users():
    """SQL: the accounts the plan writes to."""
    return User.devices.any(and_(DeviceToken.plan >= PLAN_VERSION, DeviceToken.disabled_at.is_(None)))


def feature_of(template: str | None) -> str | None:
    text = TEXT_BY_ID.get(template or "")
    return text.feature if text else OTHER_TEMPLATES.get(template or "")


def target_of(feature: str) -> str:
    return TARGET.get(feature, feature)


def zone_of(user: User, profile: BirthProfile | None) -> str:
    if profile is not None:
        return user_location(user, profile).timezone
    return user.home_place.timezone if user.home_place else "Asia/Kolkata"


def chosen_level(prefs: NotificationPrefs | None) -> str | None:
    """What the setting shows: all, fewer, off, or None for someone still on Dhruv's old "important only"."""
    if prefs is None:
        return "all"
    if prefs.push_level:
        return prefs.push_level
    return {"off": "off", "important": None}.get(prefs.dhruv_frequency, "all")


def _level(prefs: NotificationPrefs) -> str:
    return chosen_level(prefs) or "important"


def record_open(user: User, now: datetime) -> None:
    """The app was opened. The opening of an earlier day is kept too: the quiet rule ends "the next day"."""
    zone = ZoneInfo(zone_of(user, primary_profile(user)))
    last = user.app_opened_at
    if last is not None and aware(last).astimezone(zone).date() < now.astimezone(zone).date():
        user.app_opened_before = last
    user.app_opened_at = now


def days_without_opening(user: User, day: date, zone: ZoneInfo) -> int:
    """Full days without opening the app, as it stood when this day began."""
    def local(at: datetime) -> date:
        return aware(at).astimezone(zone).date()

    last = user.app_opened_at
    if last is None:  # never reported: count from the last time a phone of theirs registered
        seen = [d.last_seen_at for d in user.devices if d.plan >= PLAN_VERSION and d.last_seen_at]
        last = max(seen, key=aware) if seen else None
    elif local(last) >= day:
        last = user.app_opened_before
    return max(0, (day - local(last)).days - 1) if last is not None else 0


def quiet_number(days: int) -> int | str:
    """How many a day after this long without opening the app; "week": one a week, Sunday at 17:00."""
    if days <= 1:
        return 6
    if days <= 3:
        return 4
    if days <= 6:
        return 2
    return "week" if days <= 29 else 0


def open_places(level: str, quiet: int | str, cap: int, day: date) -> frozenset[str]:
    """The places a person may get a message in today, before the messages that always go out take theirs."""
    mine = {"all": 6, "fewer": 2}.get(level, 0)
    if quiet == "week":
        return frozenset({"e1"}) if day.weekday() == 6 and mine and cap else frozenset()
    return frozenset(PRIORITY[:min(mine, quiet, cap)])


def pool_places(places: frozenset[str], must_homes: list[str]) -> frozenset[str]:
    """What is left for pool messages: a must takes its own place, and if that still makes too many, the last ones go."""
    pool = [p for p in PRIORITY if p in places and p not in must_homes]
    while pool and len(pool) + len(must_homes) > len(places):
        pool.pop()
    return frozenset(pool)


def _clock(value: datetime, zone: ZoneInfo) -> str:
    return value.astimezone(zone).strftime("%H:%M")


def _day_month(day: date) -> tuple[str, str]:
    return (f"{day.day} {daily_rules.MONTHS_EN[day.month - 1]}", f"{day.day} {daily_rules.MONTHS_HI[day.month - 1]}")


def _weekday(day: date) -> tuple[str, str]:
    return extras.WEEKDAYS["en"][day.weekday()], extras.WEEKDAYS["hi"][day.weekday()]


@lru_cache(maxsize=4096)
def _natal(birth_date: date, birth_time: time, lat: float, lon: float, tz: str, offset: int | None, month: date):
    """(yogas as (key, kind), main life periods as (start, end, lord)) of an exact birth. Sade Sati moves, so by month."""
    birth = resolve_birth_moment(birth_date, birth_time, tz, offset)
    moment = datetime.combine(month, time(12), tzinfo=timezone.utc)
    chart = compute_chart(birth, lat, lon, "mean", moment)
    found = tuple((y["key"], y["kind"]) for y in yogas.detect(chart, moment))
    periods = tuple((m["start"], m["end"], m["lord"]) for m in (chart.get("dasha") or {}).get("mahadashas") or [])
    return found, periods


@lru_cache(maxsize=512)
def _fasts(first: date, last: date, lat: float, lon: float, tz: str, kinds: tuple[str, ...]):
    return tuple(upcoming_fasts(first, last, lat, lon, tz, list(kinds)))


@lru_cache(maxsize=512)
def _festivals(first: date, last: date, lat: float, lon: float, tz: str):
    return festival_days(first, last, lat, lon, tz)


@lru_cache(maxsize=256)
def _moon_and_moves(hour: datetime):
    return tuple(sky_events.upcoming(hour, 45))


@dataclass
class Person:
    """One person at one moment: where they are, what time it is there, and (worked out only when asked) the facts that
    go into a text."""
    db: Session
    user: User
    profile: BirthProfile | None
    catalog: Catalog
    now: datetime

    def __post_init__(self):
        self.prefs = self.user.notification_prefs
        if self.profile is not None:
            loc = user_location(self.user, self.profile)
            self.lat, self.lon, self.tz = loc.latitude, loc.longitude, loc.timezone
        else:
            self.lat = self.lon = None
            self.tz = zone_of(self.user, None)
        self.zone = ZoneInfo(self.tz)
        self.local = self.now.astimezone(self.zone)
        self.day = self.local.date()
        self.lang = "hi" if self.user.language == "hi" else "en"

    @property
    def i(self) -> int:
        return 0 if self.lang == "en" else 1

    def at(self, clock: time) -> datetime:
        return datetime.combine(self.day, clock, tzinfo=self.zone)

    def due(self, slot: str) -> datetime:
        if slot == "m1":
            return self.at(min(max(self.prefs.daily_time or M1_DEFAULT, QUIET_UNTIL), M1_LATEST))
        due = self.at(AT[slot])
        if slot == "n1" and self.lat is not None:
            try:
                sunset = plan_sky.sunset(self.day, self.lat, self.lon, self.tz)
            except Exception:
                log.exception("sunset could not be worked out")
                sunset = None
            if sunset is not None:
                due = max(due, (sunset + timedelta(minutes=45)).replace(second=0, microsecond=0))
        return due

    def in_window(self, due: datetime) -> bool:
        return timedelta(0) <= self.local - due <= LATE

    @cached_property
    def premium(self) -> bool:
        return is_premium(self.user, self.now)

    @cached_property
    def full(self) -> bool:
        """Sees everything a paying person sees."""
        return self.premium or not get_settings().daily_horoscope_requires_premium

    @property
    def exact(self) -> bool:
        return self.profile is not None and self.profile.exact

    @cached_property
    def moon_sign(self) -> int | None:
        return extras._profile_moon(self.profile) if self.profile is not None else None

    def card(self, offset: int = 0) -> dict:
        return service.personal_card_core(self.profile, self.day + timedelta(days=offset), self.lat, self.lon, self.tz)

    @cached_property
    def daily(self) -> dict:
        """The "For today" cards by kind, with the sign's colour."""
        return {c["kind"]: c for c in service.daily_cards(self.day, self.lat, self.lon, self.tz, self.moon_sign)}

    @cached_property
    def natal(self):
        p = self.profile
        return _natal(p.birth_date, p.birth_time, p.latitude, p.longitude, p.timezone, p.utc_offset_minutes,
                      self.day.replace(day=1))

    @cached_property
    def up(self) -> dict[str, str]:
        return plan_sky.planets_up(self.now, self.lat, self.lon)

    def context(self, fast_notified: set[str]) -> extras.Ctx:
        return extras.Ctx(self.user, self.profile, self.lat, self.lon, self.tz, self.day, self.lang, self.moon_sign,
                          self.catalog, self.premium, fast_notified=fast_notified, now=self.now)

    def area(self) -> tuple[str, dict]:
        """The planet card the message speaks of: the best area of the day, or the one a free account can read."""
        areas = {a["key"]: a for a in self.card()["areas"] if a["key"] in AREA_PLANET}
        if not self.full:
            return FREE_CARD_AREA, areas[FREE_CARD_AREA]
        best = max(a["score"] for a in areas.values())
        top = [k for k in AREA_PLANET if k in areas and areas[k]["score"] == best]
        key = top[self.day.toordinal() % len(top)]
        return key, areas[key]

    def question_left(self) -> bool:
        if self.premium:
            return True
        allowance = local_allowance(self.user, self.now)
        if allowance is not None:
            return allowance.remaining(self.db, self.user) > 0
        return messages_today(self.db, self.user, self.now) < get_settings().chat_free_daily_message_limit


# ------------------------------------------------------------------ filling a text with true facts

Values = dict[str, tuple[str, str]]  # placeholder: (English, Hindi)


def _facts(p: Person, t: Text, rng: random.Random) -> tuple[Values, str] | None:
    """The values for the text's { } and where its tap goes, or None when the text is not true (or not readable) now."""
    f, target = t.feature, target_of(t.feature)
    if t.premium and not p.premium:
        return None
    if f in ("planets", "yogas", "dasha", "chart", "love", "match") and not p.exact:
        return None
    if f == "planets":
        key, area = p.area()
        planet = zodiac.PLANET_NAMES[AREA_PLANET[key]]
        name = area["name"]
        return {"planet": planet, "area": (name["en"].lower(), name["hi"]), "n": (str(area["score"]),) * 2,
                "weekday": _weekday(p.day)}, f"planet:{key}"
    if f in ("colour", "food", "travel", "haircut"):
        card = p.daily.get("hair" if f == "haircut" else f)
        if card is None:
            return None
        values: Values = {"weekday": _weekday(p.day)}
        if f in ("colour", "food"):
            values[f] = (card["value"]["en"].lower(), card["value"]["hi"])
        elif f == "travel":
            d = next(d for d in DIRECTIONS if (p.day.weekday() + 1) % 7 in DISHA_SHOOL[d])
            values["direction"] = (d, daily_rules.DIRECTION_HI[d])
        elif t.id == "23":
            nxt = service.day_facts(p.day, p.lat, p.lon, p.tz)["next_hair"]
            if nxt is None:
                return None
            en, hi = _weekday(nxt)
            if (nxt - p.day).days >= 7:
                date_en, date_hi = _day_month(nxt)
                en, hi = f"{en}, {date_en}", f"{hi}, {date_hi}"
            values["next day"] = (en, hi)
        return values, target
    if f in ("your_day", "tomorrow"):
        if p.profile is None:
            return None
        card = p.card(1 if f == "tomorrow" else 0)
        tithi = card["panchang"]["tithi"]
        return {"n": (str(card["score"]),) * 2, "tithi": (tithi["en"], tithi["hi"])}, target
    if f == "rahu":
        span = daily_panchang(p.day, p.lat, p.lon, p.tz)["rahu_kaal"]
        if span is None or span.start <= p.local:
            return None
        return {"start": (_clock(span.start, p.zone),) * 2, "end": (_clock(span.end, p.zone),) * 2}, target
    if f == "best_time":
        later = sorted((w for w in p.card()["windows"]["best"] if w["start"] > p.local), key=lambda w: w["start"])
        if not later:
            return None
        return {"start": (_clock(later[0]["start"], p.zone),) * 2, "end": (_clock(later[0]["end"], p.zone),) * 2}, target
    if f == "fasts":
        if t.id != "37":
            return {}, target
        coming = _fasts(p.day + timedelta(days=1), p.day + timedelta(days=60), p.lat, p.lon, p.tz, FAST_KINDS)
        if not coming:
            return None
        return {"fast": (coming[0].name_en, coming[0].name_hi), "date": _day_month(coming[0].date)}, target
    if f == "festival":
        if t.id != "40":
            return {}, target
        found = _festivals(p.day + timedelta(days=1), p.day + timedelta(days=30), p.lat, p.lon, p.tz)
        if not found:
            return None
        first = min(found)
        return {"festival": (found[first][0].en, found[first][0].hi), "date": _day_month(first)}, target
    if f == "yogas":
        found = p.natal[0]
        good = [key for key, kind in found if kind == "yoga"]
        if t.id == "43" and len(good) < 2 or t.id in ("44", "46") and not good:
            return None
        if t.id == "45" and (not found or found[0][1] != "yoga"):
            return None
        values = {"n": (str(len(good)),) * 2}
        if t.id == "45":
            values["yoga"] = yoga_text.TEXT[found[0][0]]["name"]
        return values, target
    if f == "dasha":
        running = next((m for m in p.natal[1] if m[0] <= p.local < m[1]), None)
        if running is None:
            return None
        _, end, lord = running
        end = end.astimezone(p.zone)
        return {"planet": zodiac.PLANET_NAMES[lord], "month year": (
            f"{daily_rules.MONTHS_EN[end.month - 1]} {end.year}", f"{daily_rules.MONTHS_HI[end.month - 1]} {end.year}")}, target
    if f == "chart":
        if t.id != "54":
            return {}, target
        return ({"sign": zodiac.SIGNS[p.moon_sign - 1]}, target) if p.moon_sign else None
    if f == "ask":
        return ({}, target) if p.question_left() else None
    if f == "solar":
        return _sky_facts(p, t, rng, target)
    if f == "sky":
        if t.id == "84":
            return {}, target
        coming = _moon_and_moves(p.now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0))
        if t.id in ("83", "86"):
            kind = "full_moon" if t.id == "83" else "new_moon"
            event = next((e for e in coming if e.kind == kind and e.when >= p.now), None)
            return ({"date": _day_month(event.when.astimezone(p.zone).date())}, target) if event else None
        event = next((e for e in coming if e.kind == "ingress" and p.now <= e.when <= p.now + timedelta(days=14)), None)
        if event is None:
            return None
        return {"planet": zodiac.PLANET_NAMES[event.planet], "sign": zodiac.SIGNS[event.sign - 1],
                "date": _day_month(event.when.astimezone(p.zone).date())}, target
    return {}, target


def _sky_facts(p: Person, t: Text, rng: random.Random, target: str) -> tuple[Values, str] | None:
    def direction(d: str) -> tuple[str, str]:
        return d, daily_rules.DIRECTION_HI[d]

    if t.id in ("57", "58", "59", "60", *STAR_TEXTS) and p.lat is None:
        return None
    if t.id in ("57", "58"):
        if not p.up:
            return None
        name = rng.choice(sorted(p.up))
        return {"planet": zodiac.PLANET_NAMES[name], "direction": direction(p.up[name])}, target
    if t.id == "59":
        near = plan_sky.near_moon(p.now, p.up)
        return ({"planet": zodiac.PLANET_NAMES[near[0]]}, target) if near else None
    if t.id == "60":
        if len(p.up) < 2:
            return None
        one, two = rng.sample(sorted(p.up), 2)
        return {"planet": zodiac.PLANET_NAMES[one], "planet 2": zodiac.PLANET_NAMES[two]}, target
    if t.id in STAR_TEXTS:
        seen = plan_sky.star_up(STAR_TEXTS[t.id], p.now, p.lat, p.lon)
        return ({"direction": direction(seen)}, target) if seen else None
    if t.id == "65":
        return {"sign": zodiac.SIGNS[sign_at("Moon", p.local) - 1]}, target
    if t.id == "66":
        return {"planet": zodiac.PLANET_NAMES[rng.choice(sorted(plan_sky.PLANETS))]}, target
    return {}, target


def fill(template: str, values: Values, i: int) -> str | None:
    """The sentence with its { } filled, or None when a fact is missing."""
    if any(name not in values for name in _BRACES.findall(template)):
        return None
    out = _BRACES.sub(lambda m: values[m.group(1)][i], template)
    return out[:1].upper() + out[1:]


def render(p: Person, t: Text, rng: random.Random) -> Push | None:
    try:
        facts = _facts(p, t, rng)
        if facts is None:
            return None
        values, target = facts
        title, body = (fill(s, values, p.i) for s in (t.hi if p.lang == "hi" else t.en))
    except Exception:  # a calculation that fails means this text is skipped, never the person or the run
        log.exception("plan text %s could not be filled", t.id)
        return None
    if title is None or body is None:
        return None
    return Push(title, body, {"type": "plan", "click_action": target})


# ------------------------------------------------------------------ the shuffle

@dataclass
class History:
    """What was sent and opened lately, from the log."""
    rows: list[NotificationLog]
    opens: list[FeatureOpen]

    def today(self, day: date) -> list[NotificationLog]:
        """Today's messages that count: sent, or being sent. Offer campaign rows are counted through their place."""
        return [r for r in self.rows if r.local_date == day and r.status in SENT and r.kind not in offers.KINDS]

    def done(self, day: date) -> set[str]:
        return {r.kind for r in self.rows if r.local_date == day
                and (r.status != "failed" or r.attempts >= MAX_ATTEMPTS)}

    def features(self, day: date) -> set[str]:
        return {f for r in self.today(day) if (f := feature_of(r.template))}

    def used_texts(self, day: date) -> set[str]:
        return {r.template for r in self.rows if r.status in SENT and r.template
                and 0 <= (day - r.local_date).days < TEXT_REPEAT_DAYS}

    def opened(self, p: Person) -> tuple[set[str], set[str]]:
        """(ever opened, opened today)."""
        return ({o.feature for o in self.opens},
                {o.feature for o in self.opens if aware(o.opened_at).astimezone(p.zone).date() == p.day})

    def resting(self, day: date) -> set[str]:
        """Features ignored the last three times: not tapped, and not opened in any other way since."""
        sent: dict[str, list[NotificationLog]] = {}
        for r in sorted(self.rows, key=lambda r: (r.local_date, r.id)):
            f = feature_of(r.template)
            if f and f not in DAILY_FEATURES and r.status == "sent" and r.local_date < day and r.kind.startswith(PREFIX):
                sent.setdefault(f, []).append(r)
        opened = {o.feature: aware(o.opened_at) for o in self.opens}
        out = set()
        for f, rows in sent.items():
            last = rows[-REST_AFTER:]
            if (len(last) == REST_AFTER and (day - last[-1].local_date).days < REST_DAYS
                    and all(r.tapped_at is None for r in last)
                    and not (f in opened and opened[f] >= aware(last[0].created_at))):
                out.add(f)
        return out


def choose(p: Person, slot: str, history: History) -> tuple[str, Push] | None:
    """One message from this place's pool that keeps every rule, or None when nothing true is left."""
    rng = random.Random(f"{p.user.id}:{p.day}:{slot}")
    today, yesterday = history.features(p.day), history.features(p.day - timedelta(days=1))
    ever, opened_today = history.opened(p)
    out_of_turn = today | opened_today | history.resting(p.day) | (yesterday - set(DAILY_FEATURES))
    used = history.used_texts(p.day)
    by_feature: dict[str, list[Text]] = {}
    for t in TEXTS:
        if t.slot == slot and t.feature != "week" and t.feature not in out_of_turn and t.id not in used:
            by_feature.setdefault(t.feature, []).append(t)
    features = sorted(by_feature)
    rng.shuffle(features)
    features.sort(key=lambda f: f in ever)  # never opened first; the sort keeps the shuffle within each half
    for f in features:
        texts = by_feature[f]
        rng.shuffle(texts)
        for t in texts:
            push = render(p, t, rng)
            if push is not None:
                return t.id, push
    return None


def morning_without_birth_time(p: Person, history: History) -> tuple[str, Push] | None:
    """"Your day ahead", the 07:30 message of a person whose chart has no planet cards."""
    if p.profile is None or "your_day" in history.opened(p)[1]:
        return None
    core = p.card()
    card, _ = localize(service.with_location(core, user_location(p.user, p.profile)), p.catalog, p.lang,
                       f"profile:{p.profile.id}:{p.day}")
    base = daily_push(card, p.lang, now=p.now, with_window=p.full)
    return "day", Push(base.title, base.body, {"type": "plan", "click_action": "today"})


def event_message(p: Person, history: History, important_only: bool) -> tuple[str, Push] | None:
    """What takes the 10:00 place when it is true today: a new life period, a planet change, a Moon day, a birthday."""
    if p.profile is None:
        return None
    tips, changes = p.prefs.extras_enabled, p.prefs.transit_enabled
    yesterday = p.day - timedelta(days=1)
    fast_notified = {r.kind.removeprefix(PREFIX + "f:") for r in history.rows
                     if r.local_date == yesterday and r.kind.startswith(PREFIX + "f:")}
    ctx = p.context(fast_notified)
    if tips and (plan := extras.life_period(ctx)) is not None:
        return "period", replace(plan.push, data={**plan.push.data, "click_action": "dasha"})
    if changes and p.moon_sign is not None:
        start = p.at(time(0))
        around = events_between(start, start + timedelta(days=2))
        for heads_up, template, build in ((False, "transit", transit_push), (True, "transit_soon", heads_up_push)):
            for e in around:
                if e.when.astimezone(p.zone).date() != p.day + timedelta(days=int(heads_up)):
                    continue
                if (heads_up or important_only) and not e.has_heads_up:
                    continue
                return template, build(e, p.moon_sign, p.lang)
    if tips and not important_only and (plan := extras.moon_day(ctx)) is not None:
        ekadashi = plan.push.data["click_action"] == "fasts"
        return "ekadashi" if ekadashi else "moon", plan.push
    if tips and (plan := extras.birthday(ctx)) is not None:
        return "birthday", plan.push
    return None


def week_message(p: Person) -> tuple[str, Push] | None:
    """Sunday 17:00: the week ahead. Premium's names the best day; a free account gets two wordings in turn."""
    if p.profile is None:
        return None
    if p.premium:
        plan = extras.week_ahead(p.context(set()))
        return "week", replace(plan.push, data={**plan.push.data, "type": "plan"})
    t = TEXT_BY_ID["week1" if p.day.isocalendar().week % 2 else "week2"]
    title, body = t.hi if p.lang == "hi" else t.en
    return t.id, Push(title, body, {"type": "plan", "click_action": "week"})


# ------------------------------------------------------------------ sending

@dataclass(frozen=True)
class Must:
    kind: str
    at: time
    home: str  # the place it uses


def trial_ends_tomorrow(p: Person) -> bool:
    return get_settings().open_start_from is not None and any(
        s.source == "google" and s.trial and s.auto_renewing and s.revoked_at is None
        and aware(s.expires_at).astimezone(p.zone).date() == p.day + timedelta(days=1) for s in p.user.subscriptions)


def musts_of(p: Person) -> list[Must]:
    """The messages that always go out today."""
    out = []
    if p.profile is None:
        return out
    if p.prefs.worship_enabled:
        out.append(Must(PREFIX + "worship", WORSHIP_AT, "m2"))
    if trial_ends_tomorrow(p):
        out.append(Must(PREFIX + "trial", TRIAL_AT, "m2"))  # sent by notify/trial_end.py
    kept = tuple(normalize_fast_kinds(p.prefs.fasts))
    if p.prefs.extras_enabled and kept:
        tomorrow = p.day + timedelta(days=1)
        try:
            out += [Must(f"{PREFIX}f:{f.kind}", FAST_AT, "e2")
                    for f in _fasts(tomorrow, tomorrow, p.lat, p.lon, p.tz, kept)]
        except Exception:
            log.exception("fast reminder calculation failed")
    return out


def claim(db: Session, user: User, day: date, kind: str, template: str, now: datetime) -> NotificationLog | None:
    """Take this place for today. None when it is taken; a failed send may be tried again."""
    row = db.scalar(select(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.kind == kind, NotificationLog.local_date == day))
    if row is None:
        row = NotificationLog(user_id=user.id, kind=kind, local_date=day, status="sending", attempts=1,
                              template=template, created_at=now, updated_at=now)
        try:
            with db.begin_nested():
                db.add(row)
            return row
        except IntegrityError:
            return None
    if row.status != "failed" or row.attempts >= MAX_ATTEMPTS:
        return None
    result = db.execute(update(NotificationLog).where(
        NotificationLog.id == row.id, NotificationLog.status == "failed", NotificationLog.attempts == row.attempts
    ).values(status="sending", attempts=row.attempts + 1, template=template, created_at=now, updated_at=now))
    return row if result.rowcount == 1 else None


def time_to_live(local_now: datetime) -> int:
    """An hour, and never into the quiet hours."""
    until_quiet = datetime.combine(local_now.date(), QUIET_FROM, tzinfo=local_now.tzinfo) - local_now
    return max(60, min(TTL, int(until_quiet.total_seconds())))


def _deliver(db: Session, sender: Sender, out: RunResult, p: Person, kind: str, template: str, push: Push,
             channel: str, dry_run: bool, offer: str | None = None) -> bool:
    if dry_run:
        out.sent += 1
        return True
    row = claim(db, p.user, p.day, kind, template, p.now)
    if row is None:
        db.rollback()
        return False
    campaign = None
    if offer is not None:
        campaign = claim(db, p.user, p.day, offer, offer, p.now)
        if campaign is None:
            db.rollback()
            return False
    db.commit()  # the claim is durable before anything is sent
    push = replace(push, data={**push.data, "nid": str(row.id), "text": template}, channel=channel,
                   ttl=time_to_live(p.local), dhruv=None, data_only=False)
    devices = db.scalars(select(DeviceToken).where(  # again: a token may have moved accounts during the run
        DeviceToken.user_id == p.user.id, DeviceToken.plan >= PLAN_VERSION, DeviceToken.disabled_at.is_(None)
    ).order_by(DeviceToken.created_at).execution_options(populate_existing=True)).all()
    ok = False
    for device in devices:
        try:
            outcome = sender.send(device.token, push)
            ok |= outcome == "ok"
            if outcome == "dead_token":
                device.disabled_at = utcnow()
                out.devices_disabled += 1
        except Exception as exc:
            out.errors.append(type(exc).__name__)
            log.exception("plan message could not be sent to a device")
    status = "sent" if ok else "failed"
    db.execute(update(NotificationLog).where(NotificationLog.id == row.id).values(status=status, updated_at=p.now))
    row.status = status
    if campaign is not None:
        db.execute(update(NotificationLog).where(NotificationLog.id == campaign.id).values(status=status, updated_at=p.now))
        if ok:
            offers._record_delivery(db, p.user, campaign, push, p.now)  # the bell, and the 30-day pause
    elif ok:
        record_inbox(db, p.user, push)
    db.commit()
    out.sent += ok
    out.failed += not ok
    return ok


def _offer(db: Session, p: Person, offered_lately: set, asked_lately: set) -> str | None:
    """The Premium offer that fits tonight, if any: at most one a week, never to a trial or paying person."""
    settings = get_settings()
    if (not settings.offers_live or p.premium or not offers.offers_enabled(p.user) or p.user.id in offered_lately
            or p.user.offers_paused_until is not None and aware(p.user.offers_paused_until) > p.now):
        return None
    seen = p.user.paywall_seen_at
    if seen is not None and aware(seen).astimezone(p.zone).date() + timedelta(days=1) == p.day \
            and not any(aware(s.created_at) >= aware(seen) for s in p.user.subscriptions):
        return offers.ABANDON
    if paywall.enforced(p.user):
        return None
    if (settings.offer_trial_live and not p.user.subscriptions
            and aware(p.user.created_at).astimezone(p.zone).date() + timedelta(days=3) == p.day
            and not db.scalar(select(NotificationLog.id).where(
                NotificationLog.user_id == p.user.id, NotificationLog.kind == offers.TRIAL,
                NotificationLog.status.in_(SENT)).limit(1))):
        return offers.TRIAL
    if p.user.id in asked_lately and offers._quota_due(
            db, p.user, p.local, settings.chat_free_daily_message_limit, timedelta(hours=12)):
        return offers.QUOTA
    return None


def _gap_open(p: Person, slot: str, due: datetime, today: list[NotificationLog]) -> bool:
    """Far enough from the message before. The worship message at 07:00 may sit right before 07:30."""
    before = [r for r in today if r.kind != PREFIX + "worship"]
    if not before:
        return True
    last = max(before, key=lambda r: aware(r.created_at))
    sent = aware(last.created_at).astimezone(p.zone)
    gap = SKY_GAP if slot == "n2" and last.kind == PREFIX + "n1" and sent > p.at(AT["n1"]) + timedelta(minutes=5) else GAP
    minutes = lambda at: int(at.timestamp() // 60)
    return minutes(p.local) - minutes(sent) >= gap


def _pool_message(p: Person, slot: str, history: History, quiet: int | str) -> tuple[str, Push] | None:
    """What this place sends when no event or offer takes it, within the person's own switches."""
    if slot == "m1":
        if not p.prefs.daily_enabled:
            return None
        return choose(p, slot, history) if p.exact else morning_without_birth_time(p, history)
    if not p.prefs.extras_enabled or p.profile is None:
        return None
    if slot == "e1" and p.day.weekday() == 6:
        return week_message(p)
    return choose(p, slot, history) if quiet != "week" else None


def _serve(db: Session, sender: Sender, out: RunResult, p: Person, history: History, offered_lately: set,
           asked_lately: set, dry_run: bool) -> None:
    musts = musts_of(p)
    done = history.done(p.day)
    locked = paywall.enforced(p.user)
    for must in musts:
        if locked or must.kind in done or must.kind == PREFIX + "trial" or not p.in_window(p.at(must.at)):
            continue
        if must.kind == PREFIX + "worship":
            from .worship import worship_push
            push, template = worship_push(p.day.weekday(), p.lang), "worship"
        else:
            from .fasts import fast_push
            tomorrow = p.day + timedelta(days=1)
            fast = next(f for f in _fasts(tomorrow, tomorrow, p.lat, p.lon, p.tz,
                                          tuple(normalize_fast_kinds(p.prefs.fasts)))
                        if must.kind == f"{PREFIX}f:{f.kind}")
            push, template = fast_push(fast, p.lang), "fast"
        if _deliver(db, sender, out, p, must.kind, template, push, FAST_CHANNEL, dry_run) and not dry_run:
            history.rows.append(NotificationLog(id=0, kind=must.kind, local_date=p.day, status="sent",
                                                template=template, attempts=1, created_at=p.now))
    done = history.done(p.day)

    follow = pending_followups(db, p.user, p.local) if followups.enabled() else []
    homes = [m.home for m in musts] + ["e2" if s.kind.startswith(followups.ASK) else "m2" for s in follow]
    homes += ["e2" if r.kind.startswith(DHRUV_PREFIX + followups.ASK) else "m2" for r in history.today(p.day)
              if r.kind.startswith((DHRUV_PREFIX + followups.ASK, DHRUV_PREFIX + followups.LUCK))]
    level = _level(p.prefs)
    quiet = quiet_number(days_without_opening(p.user, p.day, p.zone))
    cap = get_settings().notify_plan_daily
    places = open_places(level, quiet, cap, p.day)
    pool = pool_places(places, homes)
    trial = any(m.kind == PREFIX + "trial" for m in musts)
    # "Only important ones" from before: a life period, a birthday or a big planet change, and nothing from the pool.
    important = level == "important" and quiet == 6 and cap > len(homes)
    events_open = not trial and ("m2" in places or important)
    budget = len(places) + (1 if important else 0)

    for slot in SLOTS:
        kind = PREFIX + slot
        if kind in done or not (slot in pool or slot == "m2" and events_open):
            continue
        due = p.due(slot)
        if not p.in_window(due):
            continue
        today = history.today(p.day)
        waiting = sum(m.kind not in done for m in musts) + len(follow)
        if len(today) + waiting >= budget or not _gap_open(p, slot, due, today):
            continue
        try:
            chosen, offer = None, None
            if slot == "m2" and events_open and not locked:
                chosen = event_message(p, history, important)
            if chosen is None and slot in pool:
                if slot == "e2" and (offer := _offer(db, p, offered_lately, asked_lately)) is not None:
                    chosen = offer, offers._push(offer, p.user, get_settings().offer_trial_live)
                elif not locked:
                    chosen = _pool_message(p, slot, history, quiet)
        except Exception as exc:  # one person's bad data must not stop the others
            out.errors.append(type(exc).__name__)
            log.exception("plan message could not be built")
            continue
        if chosen is None:
            continue
        template, push = chosen
        channel = OFFER_CHANNEL if offer else CHANNEL[slot]
        _deliver(db, sender, out, p, kind, template, push, channel, dry_run, offer=offer)
        return  # one pool message per person per run


def _any_window(p: Person) -> bool:
    """Cheap: whether anything could be due now, before any calculation or query."""
    if not QUIET_UNTIL <= p.local.time() < QUIET_FROM:
        return False
    if any(p.in_window(p.at(at)) for at in (WORSHIP_AT, AT["m2"], AT["e1"], AT["e2"], FAST_AT, AT["n2"])):
        return True
    return p.local >= p.at(AT["n1"]) or p.in_window(p.due("m1"))


def run_plan_once(db: Session, sender: Sender, catalog: Catalog, now: datetime | None = None,
                  dry_run: bool = False) -> RunResult:
    out = RunResult(sender=sender.name)
    if not get_settings().notify_plan_enabled:
        return out
    now = aware(now).astimezone(timezone.utc) if now is not None else utcnow()
    expire, db.expire_on_commit = db.expire_on_commit, False  # or every send would load everyone again
    try:
        users = db.scalars(select(User).where(User.consented_at.is_not(None), plan_users()).options(
            selectinload(User.devices), selectinload(User.profiles), selectinload(User.subscriptions),
            selectinload(User.notification_prefs), selectinload(User.home_place))).all()
        people = []
        for user in users:
            out.considered += 1
            if user.notification_prefs is None:
                continue
            try:
                p = Person(db, user, primary_profile(user), catalog, now)
                if _any_window(p):
                    people.append(p)
            except Exception as exc:
                out.errors.append(type(exc).__name__)
                log.exception("plan could not read a person")
        if not people:
            return out
        ids = [p.user.id for p in people]
        since = min(p.day for p in people) - timedelta(days=HISTORY_DAYS)
        rows: dict = {}
        opens: dict = {}
        offered_lately: set = set()
        asked_lately: set = set()
        for chunk in (ids[i:i + 500] for i in range(0, len(ids), 500)):
            for r in db.scalars(select(NotificationLog).where(
                    NotificationLog.user_id.in_(chunk), NotificationLog.local_date >= since)):
                rows.setdefault(r.user_id, []).append(r)
                if r.kind in offers.KINDS and r.status in SENT and aware(r.updated_at) > now - offers.SEVEN_DAYS:
                    offered_lately.add(r.user_id)
            for o in db.scalars(select(FeatureOpen).where(FeatureOpen.user_id.in_(chunk))):
                opens.setdefault(o.user_id, []).append(o)
            if get_settings().offers_live:
                asked_lately.update(db.scalars(select(ChatUsage.user_id).where(
                    ChatUsage.user_id.in_(chunk), ChatUsage.created_at > now - timedelta(hours=48)).distinct()))
        for p in people:
            try:
                history = History(rows.get(p.user.id, []), opens.get(p.user.id, []))
                _serve(db, sender, out, p, history, offered_lately, asked_lately, dry_run)
            except Exception as exc:  # one person must not stop the run
                db.rollback()
                out.errors.append(type(exc).__name__)
                log.exception("plan failed for one person")
    finally:
        db.expire_on_commit = expire
    return out


# ------------------------------------------------------------------ used by the API and hand-written messages

def claim_hand(db: Session, user: User, now: datetime) -> NotificationLog | None:
    """A hand-written message uses the next free place of the day. None: quiet hours, "Off", or the day is full."""
    zone = ZoneInfo(zone_of(user, primary_profile(user)))
    local = now.astimezone(zone)
    level = chosen_level(user.notification_prefs)
    number = min(get_settings().notify_plan_daily, 2 if level == "fewer" else 0 if level == "off" else 6)
    if not QUIET_UNTIL <= local.time() < QUIET_FROM:
        return None
    used = db.scalars(select(NotificationLog.kind).where(
        NotificationLog.user_id == user.id, NotificationLog.local_date == local.date(),
        NotificationLog.status.in_(SENT))).all()
    if sum(k not in offers.KINDS for k in used) >= number:
        return None
    return claim(db, user, local.date(), f"{PREFIX}h{local:%H%M%S}", "hand", now)


def notified_today(db: Session, user: User, now: datetime) -> list[str]:
    """The features already notified today, so Dhruv's bubble does not show one of them again."""
    day = now.astimezone(ZoneInfo(zone_of(user, primary_profile(user)))).date()
    templates = db.scalars(select(NotificationLog.template).where(
        NotificationLog.user_id == user.id, NotificationLog.local_date == day,
        NotificationLog.status.in_(SENT))).all()
    return sorted({f for t in templates if (f := feature_of(t))})


def record_features(db: Session, user: User, names: list[str], now: datetime) -> None:
    """The app says these features were opened. Unknown names are ignored. The caller commits."""
    wanted = {APP_FEATURES.get(n, n) for n in names} & FEATURES
    have = {f.feature: f for f in user.feature_opens}
    for name in sorted(wanted):
        if name in have:
            have[name].opened_at = now
        else:
            user.feature_opens.append(FeatureOpen(user_id=user.id, feature=name, opened_at=now))
