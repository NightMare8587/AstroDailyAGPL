"""Planet change alerts: a planet moves into a new sign, or turns retrograde or direct.

The events are the same for everyone; only the house (counted from the person's Moon sign) is personal. A user who
turned the alerts on is told on the morning of the event's local day, once per event.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc import zodiac
from ..calc.transits import STATION_PLANETS, house_from, next_ingress, next_station, sign_at
from ..content import plain
from ..models import NotificationLog, NotificationPrefs, User, primary_profile, utcnow
from .dispatch import RunResult, claim, user_location
from .inbox import record as record_inbox
from .sender import Push, Sender

log = logging.getLogger("astrodaily.notify")

SEND_AT = time(9, 0)  # local time of the morning message
INGRESS_PLANETS = ("Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu")  # Ketu always moves with Rahu
LOOK_BACK = timedelta(hours=26)  # events from yesterday can still be due for people far to the west
LOOK_AHEAD = timedelta(hours=72)  # and tomorrow's for people far to the east (and the heads-up the day before)
HEADS_UP_PLANETS = ("Jupiter", "Saturn", "Rahu")  # their sign changes get a heads-up; so does every turn to retrograde


@dataclass(frozen=True)
class Event:
    kind: str            # "in" (enters a sign), "rx" (turns retrograde), "dr" (turns direct); also the log's tag
    planet: str
    when: datetime       # UTC
    sign: int            # the sign it is in after the event

    @property
    def log_kind(self) -> str:  # NotificationLog.kind is 16 characters at most
        return f"tr:{self.planet[:3]}:{self.kind}"

    @property
    def heads_up_kind(self) -> str:
        return f"th:{self.planet[:3]}:{self.kind}"

    @property
    def has_heads_up(self) -> bool:
        """The big ones get a message the day before as well: every retrograde start, and the slow planets' sign changes."""
        return self.kind == "rx" or (self.kind == "in" and self.planet in HEADS_UP_PLANETS)


def events_between(start: datetime, end: datetime) -> list[Event]:
    """Every sign change and station of the tracked planets from ``start`` to ``end``, oldest first."""
    out: list[Event] = []
    for planet in INGRESS_PLANETS:
        after = start
        while after < end:
            ing = next_ingress(planet, after, (end - after).total_seconds() / 86400)
            if ing is None or ing.when > end:
                break
            out.append(Event("in", planet, ing.when, ing.to_sign))
            after = ing.when + timedelta(seconds=1)
    for planet in STATION_PLANETS:
        st = next_station(planet, start, (end - start).total_seconds() / 86400)
        if st is not None and st.when <= end:
            out.append(Event("rx" if st.retrograde else "dr", planet, st.when, sign_at(planet, st.when)))
    return sorted(out, key=lambda e: e.when)


TAP = {"en": "Tap to see what it may mean for you.", "hi": "आपके लिए इसका क्या मतलब हो सकता है, देखने के लिए टैप करें।"}

TITLE = {
    "in": ("{planet} moves into {sign} today", "{planet} आज {sign} में जाता है"),
    "rx": ("{planet} turns retrograde today", "{planet} आज वक्री होता है"),
    "dr": ("{planet} turns direct today", "{planet} आज मार्गी होता है"),
}
HEADS_UP_TITLE = {
    "in": ("Tomorrow: {planet} moves into {sign}", "कल: {planet} {sign} में जाता है"),
    "rx": ("Tomorrow: {planet} turns retrograde", "कल: {planet} वक्री होता है"),
}
# What it touches, in plain words: the area of life the new sign is (counted from the person's Moon sign).
BODY = {
    "in": ("It touches the part of your life about {area}.", "यह आपके जीवन के उस हिस्से को छूता है जो {area} से जुड़ा है।"),
    "rx": ("A time to slow down and take a second look around {area}.", "धीमे होने और {area} के आसपास दोबारा नज़र डालने का समय।"),
    "dr": ("Things around {area} pick up pace again.", "{area} से जुड़ी बातें फिर रफ़्तार पकड़ती हैं।"),
}


def _words(event: Event, moon_sign: int, lang: str) -> tuple[str, str, str]:
    """(planet, sign, area) in the language."""
    i = 0 if lang == "en" else 1
    return (zodiac.PLANET_NAMES[event.planet][i], zodiac.SIGNS[event.sign - 1][i],
            plain.HOUSE_AREA[house_from(event.sign, moon_sign)][i])


def transit_push(event: Event, moon_sign: int, lang: str) -> Push:
    """The lock screen is public: planet, sign and an area of life only, nothing about the person. A tap opens the Sky page."""
    i = 0 if lang == "en" else 1
    planet, sign, area = _words(event, moon_sign, lang)
    extra = ""
    if event.planet == "Rahu":
        ketu = zodiac.SIGNS[(event.sign + 5) % 12][i]
        extra = f" Ketu moves to {ketu}." if lang == "en" else f" केतु {ketu} में जाता है।"
    body = f"{BODY[event.kind][i].format(area=area)}{extra} {TAP[lang]}"
    return Push(title=TITLE[event.kind][i].format(planet=planet, sign=sign), body=body,
                data={"type": "transit", "planet": event.planet, "event": event.kind, "click_action": "sky"})


def heads_up_push(event: Event, moon_sign: int, lang: str) -> Push:
    """The day before a big event: what is coming and where it lands for this person."""
    i = 0 if lang == "en" else 1
    planet, sign, area = _words(event, moon_sign, lang)
    body = (f"It touches the part of your life about {area}. {TAP[lang]}" if lang == "en"
            else f"यह आपके जीवन के उस हिस्से को छूता है जो {area} से जुड़ा है। {TAP[lang]}")
    return Push(title=HEADS_UP_TITLE[event.kind][i].format(planet=planet, sign=sign), body=body,
                data={"type": "transit_soon", "planet": event.planet, "event": event.kind, "click_action": "sky"})


def run_transit_once(db: Session, sender: Sender, now: datetime | None = None, max_late_minutes: int = 180,
                     dry_run: bool = False) -> RunResult:
    now = now or datetime.now(timezone.utc)
    out = RunResult(sender=sender.name)
    events = events_between(now - LOOK_BACK, now + LOOK_AHEAD)
    users = db.scalars(
        select(User).join(NotificationPrefs, NotificationPrefs.user_id == User.id)
        .where(NotificationPrefs.transit_enabled.is_(True), User.consented_at.is_not(None))
    ).all()
    from ..api.profile_routes import profile_moon  # the one place that works out a Moon sign for a profile
    for user in users:
        out.considered += 1
        profile = primary_profile(user)
        devices = [d for d in user.devices if d.disabled_at is None]
        if profile is None or not devices:
            out.skipped += 1
            continue
        tz = ZoneInfo(user_location(user, profile).timezone)
        local_now = now.astimezone(tz)
        moon_sign = profile_moon(profile)[0]
        if moon_sign is None:
            out.skipped += 1
            continue
        for event in events:
            event_day = event.when.astimezone(tz).date()
            # (log tag, the local day it goes out, the text): the day itself, and for the big ones the day before too.
            sends = [(event.log_kind, event_day, transit_push)]
            if event.has_heads_up:
                sends.append((event.heads_up_kind, event_day - timedelta(days=1), heads_up_push))
            for kind, day, build in sends:
                due = datetime.combine(day, SEND_AT, tzinfo=tz)
                if not timedelta(0) <= local_now - due <= timedelta(minutes=max_late_minutes):
                    continue
                if dry_run:
                    already = db.scalar(select(NotificationLog.id).where(
                        NotificationLog.user_id == user.id, NotificationLog.kind == kind,
                        NotificationLog.local_date == day))
                    out.sent += already is None
                    out.skipped += already is not None
                    continue
                if not claim(db, user, day, kind):
                    out.skipped += 1
                    continue
                db.commit()  # the claim is durable before anything is sent
                ok = False
                try:
                    push = build(event, moon_sign, user.language)
                    outcomes = []
                    for d in devices:
                        oc = sender.send(d.token, push)
                        outcomes.append(oc)
                        if oc == "dead_token":
                            d.disabled_at = utcnow()
                            out.devices_disabled += 1
                    ok = "ok" in outcomes
                    if ok:
                        record_inbox(db, user, push)
                except Exception as exc:  # one bad user must not stop the run
                    out.errors.append(type(exc).__name__)
                    log.exception("transit notification failed")
                row = db.scalar(select(NotificationLog).where(
                    NotificationLog.user_id == user.id, NotificationLog.kind == kind,
                    NotificationLog.local_date == day))
                row.status = "sent" if ok else "failed"
                db.commit()
                out.sent += ok
                out.failed += not ok
    return out
