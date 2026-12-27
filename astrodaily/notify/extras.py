"""The extra messages: birthday, a new life period, Moon days, the Moon in your sign, "ask the guide" after a big planet
change, the Sunday week preview, a bedtime sound nudge and the evening "tomorrow" message.

At most ONE of these goes to a person per local day (the morning daily message and the planet alerts are separate).
Each day the most important one that applies is chosen (the order of ``PLAN``), then sent at its own time. Nothing here
holds birth details: lock screens are public, so a message names only a planet, a day or an area of life.
"""
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..billing.service import is_premium
from ..calc import zodiac
from ..calc.fasts import normalize_fast_kinds
from ..calc.kundli import compute_chart, resolve_birth_moment
from ..calc.panchang import compute_panchang
from ..calc.transits import sign_at
from ..config import get_settings
from ..content import plain
from ..content.apply import localize
from ..content.catalog import Catalog
from ..horoscope import service
from ..models import BirthProfile, NotificationLog, NotificationPrefs, User, primary_profile
from .dispatch import DHRUV_PREFIX, MAX_ATTEMPTS, RunResult, deliver_reminder, user_location
from .message import daily_push
from .offers import WEEK, WEEK_PREVIEW, has_week_delivery, lock_user, offers_enabled
from .sender import Push, Sender
from .transit import events_between

log = logging.getLogger("astrodaily.notify")

PREFIX = "x:"  # every kind this module claims starts with this, so "one extra per day" is one lookup
WEEKDAYS = {"en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]}


@dataclass(frozen=True)
class Plan:
    kind: str   # the log tag, 16 characters at most
    at: time    # local time it goes out
    push: Push


@dataclass
class Ctx:
    user: User
    profile: BirthProfile
    lat: float
    lon: float
    tz: str
    day: date
    lang: str
    moon_sign: int | None
    catalog: Catalog
    premium: bool
    fast_notified: set[str] = field(default_factory=set)

    @property
    def i(self) -> int:
        return 0 if self.lang == "en" else 1


def _t(en: str, hi: str, ctx: Ctx, **kw) -> str:
    return (en, hi)[ctx.i].format(**kw)


# ------------------------------------------------------------------ birthday

def birthday(c: Ctx) -> Plan | None:
    b = c.profile.birth_date
    is_day = (b.month, b.day) == (c.day.month, c.day.day) or (
        (b.month, b.day) == (2, 29) and (c.day.month, c.day.day) == (2, 28) and c.day.year % 4 != 0)
    if not is_day:
        return None
    return Plan("x:birthday", time(10, 0), Push(
        _t("Happy birthday!", "जन्मदिन मुबारक!", c),
        _t("Wishing you a good year ahead. Tap to see how your day looks.",
           "आने वाला साल अच्छा रहे। आज आपका दिन कैसा है, देखने के लिए टैप करें।", c),
        {"type": "birthday", "click_action": "today"},
        dhruv_body=_t("Happy birthday! I hope the year ahead brings you moments worth savouring.",
                      "जन्मदिन मुबारक! मेरी कामना है कि आने वाला साल आपको कई ख़ुशनुमा पल दे।", c)))


# ------------------------------------------------------------------ a new life period (dasha)

@lru_cache(maxsize=2048)
def _period_starts(birth_date: date, birth_time: time, lat: float, lon: float, tz: str,
                   offset: int | None) -> tuple[tuple[datetime, str, str], ...]:
    """(start, "main" or "short", lord) for every main life period and every period inside it, from the birth chart."""
    birth = resolve_birth_moment(birth_date, birth_time, tz, offset)
    chart = compute_chart(birth, lat, lon, "mean", datetime.now(timezone.utc))
    out: list[tuple[datetime, str, str]] = []
    for maha in (chart.get("dasha") or {}).get("mahadashas") or []:
        out.append((maha["start"], "main", maha["lord"]))
        out += [(a["start"], "short", a["lord"]) for a in maha.get("antardashas", ())]
    return tuple(out)


def life_period(c: Ctx) -> Plan | None:
    p = c.profile
    if p.birth_time is None:
        return None
    try:
        starts = _period_starts(p.birth_date, p.birth_time, p.latitude, p.longitude, p.timezone, p.utc_offset_minutes)
    except (ValueError, OverflowError, KeyError):
        return None
    tz = ZoneInfo(c.tz)
    # the period running at birth started before it; only starts after the birth date are changes
    today = [s for s in starts if s[0].astimezone(tz).date() == c.day and s[0].date() > p.birth_date]
    if not today:
        return None
    _, kind, lord = sorted(today, key=lambda s: s[1] != "main")[0]  # a new main period wins over a shorter one
    name, hint = zodiac.PLANET_NAMES[lord][c.i], plain.PLANET_HINT[lord][c.i]
    if kind == "main":
        title = _t("A new main life period begins today", "आज आपका नया मुख्य दौर शुरू होता है", c)
        body = _t("Your {n} period starts today. {n} is about {h}. Tap to read more in your chart.",
                  "आपका {n} का दौर आज शुरू होता है। {n} का मतलब है {h}। चार्ट में और पढ़ने के लिए टैप करें।", c, n=name, h=hint)
    else:
        title = _t("A new shorter period begins today", "आज एक नया छोटा दौर शुरू होता है", c)
        body = _t("A {n} stretch starts inside your main period. {n} is about {h}. Tap to see your chart.",
                  "आपके मुख्य दौर के भीतर {n} का छोटा दौर शुरू होता है। {n} का मतलब है {h}। चार्ट देखने के लिए टैप करें।",
                  c, n=name, h=hint)
    note = _t("I noticed a new {n} period in your chart. We can explore its themes around {h} together.",
              "मैंने आपकी कुंडली में {n} का नया दौर देखा। चलिए समझते हैं कि यह {h} से कैसे जुड़ा है।", c, n=name, h=hint)
    return Plan("x:period", time(10, 0), Push(title, body, {"type": "period", "click_action": "chart"}, dhruv_body=note))


# ------------------------------------------------------------------ Moon days

@lru_cache(maxsize=2048)
def _tithi_number(day: date, lat: float, lon: float, tz: str) -> int:
    return compute_panchang(day, lat, lon, tz)["tithi"].number


def moon_day(c: Ctx) -> Plan | None:
    n = _tithi_number(c.day, c.lat, c.lon, c.tz)
    kept = set(normalize_fast_kinds(c.user.notification_prefs.fasts if c.user.notification_prefs else ""))
    click_action = "today"
    if n == 15:
        if "purnima" in kept or "purnima" in c.fast_notified:
            return None
        title, body = (_t("Full Moon today", "आज पूर्णिमा है", c),
                       _t("A good day to finish things and slow down. Tap to see your day.",
                          "काम पूरे करने और धीमे होने का अच्छा दिन। अपना दिन देखने के लिए टैप करें।", c))
        note = _t("It’s a full Moon today. I like to use it as a moment to pause and notice what feels complete.",
                  "आज पूर्णिमा है। मुझे लगता है, थोड़ा ठहरकर देख सकते हैं कि क्या पूरा हो गया है।", c)
    elif n == 30:
        title, body = (_t("New Moon today", "आज अमावस्या है", c),
                       _t("A quiet day for fresh intentions. Keep plans simple. Tap to see your day.",
                          "नई नीयत तय करने का शांत दिन। योजनाएँ सरल रखें। अपना दिन देखने के लिए टैप करें।", c))
        note = _t("It’s a new Moon today. I’d keep it simple and make room for one fresh intention.",
                  "आज अमावस्या है। मेरी सलाह है कि दिन सरल रखें और एक नई शुरुआत के लिए जगह बनाएँ।", c)
    elif n in (11, 26):
        if "ekadashi" in kept or "ekadashi" in c.fast_notified:
            return None
        click_action = "fasts"
        title, body = (_t("Ekadashi today", "आज एकादशी है", c),
                       _t("Many people keep a light meal or a fast today. Tap to see the day.",
                          "बहुत लोग आज हल्का भोजन या व्रत रखते हैं। दिन देखने के लिए टैप करें।", c))
        note = _t("It’s Ekadashi today. I can tell you a little about the traditions around it.",
                  "आज एकादशी है। मैं इससे जुड़ी परंपराओं के बारे में थोड़ा बता सकता हूँ।", c)
    else:
        return None
    return Plan("x:moonday", time(8, 30), Push(title, body, {"type": "moon_day", "click_action": click_action}, dhruv_body=note))


# ------------------------------------------------------------------ the Moon in your own sign

def moon_in_your_sign(c: Ctx) -> Plan | None:
    if c.moon_sign is None:
        return None
    noon = datetime.combine(c.day, time(12, 0), tzinfo=ZoneInfo(c.tz))
    if sign_at("Moon", noon) != c.moon_sign or sign_at("Moon", noon - timedelta(days=1)) == c.moon_sign:
        return None  # only the first day of each visit
    return Plan("x:moonsign", time(10, 0), Push(
        _t("The Moon is in your sign today", "आज चंद्रमा आपकी राशि में है", c),
        _t("Feelings can feel stronger on these days. Go gently and look after yourself. Tap to see your day.",
           "इन दिनों भावनाएँ ज़्यादा गहरी लग सकती हैं। नरमी से चलें और अपना ख़याल रखें। अपना दिन देखने के लिए टैप करें।", c),
        {"type": "moon_sign", "click_action": "today"},
        dhruv_body=_t("I noticed the Moon has returned to your sign today. It may be a good moment to check in with yourself.",
                      "मैंने देखा कि चंद्रमा आज आपकी राशि में लौटा है। थोड़ा ठहरकर अपनी भावनाओं पर ध्यान दे सकते हैं।", c)))


# ------------------------------------------------------------------ ask the guide after a big planet change

@lru_cache(maxsize=64)
def _big_events(start: datetime) -> tuple:
    """The planet changes in the 24 hours from ``start`` that get a heads-up (the big ones). Cached: it is the same for
    everyone in a time zone, and the run repeats every few minutes."""
    return tuple(e for e in events_between(start, start + timedelta(days=1)) if e.has_heads_up)


def ask_the_guide(c: Ctx) -> Plan | None:
    tz = ZoneInfo(c.tz)
    start = datetime.combine(c.day, time(0, 0), tzinfo=tz)
    for e in _big_events(start):
        if e.when.astimezone(tz).date() == c.day:
            planet = zodiac.PLANET_NAMES[e.planet][c.i]
            return Plan("x:askguide", time(18, 0), Push(
                _t("Wondering what {p}'s change means for you?", "सोच रहे हैं कि {p} के बदलाव का आपके लिए क्या मतलब है?",
                   c, p=planet),
                _t("Ask Dhruv in plain words. Tap to ask.", "ध्रुव से आसान शब्दों में पूछिए। पूछने के लिए टैप करें।", c),
                {"type": "ask_guide", "planet": e.planet, "click_action": "ask"},
                dhruv_body=_t("I can help you explore what today’s change for {p} may mean in your chart.",
                              "आज {p} के बदलाव का आपकी कुंडली में क्या मतलब हो सकता है, मैं समझा सकता हूँ।", c, p=planet)))
    return None


# ------------------------------------------------------------------ Sunday week preview

def week_ahead(c: Ctx) -> Plan | None:
    if c.day.weekday() != 6:  # Sunday
        return None
    title = _t("Your week ahead", "आपका आने वाला हफ़्ता", c)
    body = _t("Your week is ready. Tap to see which days suit you.",
              "आपका हफ़्ता तैयार है। कौन से दिन आपके लिए अच्छे हैं, देखने के लिए टैप करें।", c)
    note = _t("I’ve looked ahead at your chart for the coming week. We can talk through the themes that stand out.",
              "मैंने आने वाले हफ़्ते की आपकी कुंडली देखी है। चलिए, साथ देखें कि कौन सी बातें उभरती हैं।", c)
    if c.premium:  # the day-by-day scores are for paying users, so the message names days only for them
        days = [c.day + timedelta(days=n) for n in range(1, 8)]
        scores = [(service.personal_card_core(c.profile, d, c.lat, c.lon, c.tz)["score"], d) for d in days]
        best = max(scores, key=lambda s: (s[0], -s[1].toordinal()))  # the earliest day among equals
        slow = min(scores, key=lambda s: (s[0], s[1].toordinal()))
        if best[0] != slow[0]:
            wd = WEEKDAYS[c.lang]
            body = _t("{b} looks best for you this week. Take {s} slowly. Tap to see all seven days.",
                      "इस हफ़्ते {b} आपके लिए सबसे अच्छा दिखता है। {s} को धीरे लें। सातों दिन देखने के लिए टैप करें।", c,
                      b=wd[best[1].weekday()], s=wd[slow[1].weekday()])
            note = _t("Looking at your chart, I’d give {b} a little more room for plans and take {s} gently.",
                      "आपकी कुंडली देखकर मेरी सलाह है कि {b} को योजनाओं के लिए रखें और {s} को थोड़ा आराम से लें।",
                      c, b=wd[best[1].weekday()], s=wd[slow[1].weekday()])
    return Plan(WEEK_PREVIEW, time(18, 0), Push(title, body, {"type": "week", "click_action": "week"}, dhruv_body=note))


# ------------------------------------------------------------------ bedtime and tomorrow

def sleep_sounds(c: Ctx) -> Plan | None:
    if c.day.toordinal() % 4 != 0:  # one evening in four the sound nudge takes the place of the "tomorrow" message
        return None
    return Plan("x:sleep", time(21, 30), Push(
        _t("Wind down for the night", "रात के लिए मन को शांत कीजिए", c),
        _t("Try soft rain or ocean sounds to help you rest. Tap to listen.",
           "आराम के लिए हल्की बारिश या समुद्र की आवाज़ें सुनिए। सुनने के लिए टैप करें।", c),
        {"type": "sleep", "click_action": "sounds"},
        dhruv_body=_t("I hope you have a gentle evening. Soft rain or ocean sounds might help you wind down.",
                      "मेरी कामना है कि आपकी शाम सुकून भरी हो। हल्की बारिश या समुद्र की आवाज़ें आराम दे सकती हैं।", c)))


def tomorrow(c: Ctx) -> Plan | None:
    day = c.day + timedelta(days=1)
    loc = service.DayLocation(c.lat, c.lon, c.tz, None, "profile")
    core = service.personal_card_core(c.profile, day, c.lat, c.lon, c.tz)
    card, _ = localize(service.with_location(core, loc), c.catalog, c.lang, f"profile:{c.profile.id}:{day}")
    with_window = c.premium or not get_settings().daily_horoscope_requires_premium
    base = daily_push(card, c.lang, with_window=with_window)
    note = _t("I took a look at tomorrow in your chart.", "मैंने आपकी कुंडली में कल की झलक देखी है।", c)
    if base.body != base.title:
        note = f"{note} {base.body}"
    return Plan("x:evening", time(20, 0), Push(_t("Tomorrow at a glance", "कल एक नज़र में", c), base.body,
                                               {"type": "tomorrow", "date": day.isoformat(), "click_action": "calendar"},
                                               dhruv_body=note))


# Most important first: the first one that applies today is the one message the person gets.
PLAN: tuple[Callable[[Ctx], Plan | None], ...] = (
    birthday, life_period, moon_day, moon_in_your_sign, ask_the_guide, week_ahead, sleep_sounds, tomorrow)


def plan_for(c: Ctx) -> Plan | None:
    for build in PLAN:
        plan = build(c)
        if plan is not None:
            return plan
    return None


def _profile_moon(profile: BirthProfile) -> int | None:
    from ..api.profile_routes import profile_moon  # the one place that works out a Moon sign for a profile
    return profile_moon(profile)[0]


def run_extras_once(db: Session, sender: Sender, catalog: Catalog, now: datetime | None = None,
                    max_late_minutes: int = 180, dry_run: bool = False) -> RunResult:
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    users = db.scalars(
        select(User).join(NotificationPrefs, NotificationPrefs.user_id == User.id)
        .where(NotificationPrefs.extras_enabled.is_(True), User.consented_at.is_not(None))
    ).all()
    # who has had an extra on which local date (one lookup for everyone); a failed one with attempts left can retry
    window = (now.date() - timedelta(days=2), now.date() + timedelta(days=2))
    sent_on = {(r.user_id, r.local_date, r.kind.startswith(DHRUV_PREFIX)) for r in db.scalars(
        select(NotificationLog).where(
            NotificationLog.kind.startswith(PREFIX) | NotificationLog.kind.startswith(DHRUV_PREFIX + PREFIX),
            NotificationLog.local_date.between(*window))).all()
        if not (r.status == "failed" and r.attempts < MAX_ATTEMPTS)}
    fast_sent = {(r.user_id, r.local_date, r.kind.removeprefix(DHRUV_PREFIX).removeprefix("f:")) for r in db.scalars(
        select(NotificationLog).where(
            NotificationLog.kind.startswith("f:") | NotificationLog.kind.startswith(DHRUV_PREFIX + "f:"),
            NotificationLog.local_date.between(*window))).all()
        if r.status != "failed" or r.attempts >= MAX_ATTEMPTS}
    for user in users:
        out.considered += 1
        profile = primary_profile(user)
        devices = [d for d in user.devices if d.disabled_at is None]
        if profile is None or not devices:
            out.skipped += 1
            continue
        loc = user_location(user, profile)
        local_now = now.astimezone(ZoneInfo(loc.timezone))
        day = local_now.date()
        devices = [d for d in devices if (user.id, day, d.dhruv) not in sent_on]
        if not devices:
            out.skipped += 1
            continue
        try:
            fast_notified = {k for uid, d, k in fast_sent if uid == user.id and d == day - timedelta(days=1)}
            ctx = Ctx(user, profile, loc.latitude, loc.longitude, loc.timezone, day, user.language,
                      _profile_moon(profile), catalog, is_premium(user), fast_notified=fast_notified)
            plan = plan_for(ctx)
        except Exception as exc:  # one bad user must not stop the run
            out.errors.append(type(exc).__name__)
            log.exception("extra notification could not be planned")
            continue
        if plan is None:
            out.skipped += 1
            continue
        due = datetime.combine(day, plan.at, tzinfo=ZoneInfo(loc.timezone))
        dhruv_due = due.replace(hour=20, minute=30) if plan.kind == "x:sleep" else due
        max_late = timedelta(minutes=max_late_minutes)
        legacy_ready = timedelta(0) <= local_now - due <= max_late
        dhruv_ready = timedelta(0) <= local_now - dhruv_due <= max_late
        if not legacy_ready and not dhruv_ready:
            out.skipped += 1
            continue
        check_week_offer = plan.kind == WEEK_PREVIEW and not ctx.premium and get_settings().offers_live
        if check_week_offer:
            if not dry_run:
                user = lock_user(db, user.id)
            if user is None or offers_enabled(user) or has_week_delivery(db, user, day, WEEK):
                if not dry_run:
                    db.rollback()
                out.skipped += 1
                continue
        deliver_reminder(db, sender, out, user, profile, devices, plan.kind, local_now, lambda: plan.push,
                         legacy_due=legacy_ready, dhruv_due=dhruv_ready, dry_run=dry_run)
        if check_week_offer and not dry_run and db.in_transaction():
            db.rollback()
    return out
