"""How the messages Dhruv starts are doing: totals only, no personal data, and nothing is written.

    python -m astrodaily.tools.dhruv_stats [--days 14]

Per message type: sent, seen, answered within 24 hours, and answered with a chip. "Seen" is only known for apps that report it
(and for anyone who wrote back). Then the accounts with a phone that shows Dhruv, by frequency setting and by quiet state.
"""
import argparse
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import normalize_database_url
from ..models import DeviceToken, NotificationLog, NotificationPrefs, User
from ..notify.dispatch import DHRUV_PREFIX, IGNORED_PAUSED, IGNORED_WEEKLY, ignored_filter

QUIET_STATES = ("normal", "weekly", "paused", "not reported")


@dataclass
class Row:
    sent: int = 0
    seen: int = 0
    replied_24h: int = 0
    chip: int = 0


@dataclass
class Stats:
    types: dict[str, Row] = field(default_factory=dict)
    frequency: Counter = field(default_factory=Counter)
    quiet: Counter = field(default_factory=Counter)


def collect(db: Session, days: int, now: datetime | None = None) -> Stats:
    out = Stats()
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    rows = db.execute(select(NotificationLog.kind, NotificationLog.template, NotificationLog.seen_at, NotificationLog.replied_at,
                             NotificationLog.chip_reply, NotificationLog.created_at).where(
        NotificationLog.kind.startswith(DHRUV_PREFIX), NotificationLog.status == "sent", NotificationLog.created_at >= since)
        .execution_options(yield_per=1000))
    for kind, template, seen_at, replied_at, chip, created_at in rows:
        # Messages from before the wordings had names are listed under their log tag.
        name = template.partition(":")[0] if template else kind.removeprefix(DHRUV_PREFIX)
        row = out.types.setdefault(name, Row())
        row.sent += 1
        row.seen += seen_at is not None
        row.replied_24h += replied_at is not None and replied_at - created_at <= timedelta(hours=24)
        row.chip += bool(chip)

    shows_dhruv = User.id.in_(select(DeviceToken.user_id).where(DeviceToken.dhruv.is_(True), DeviceToken.disabled_at.is_(None)))
    setting = func.coalesce(NotificationPrefs.dhruv_frequency, "daily")
    for name, n in db.execute(select(setting, func.count(User.id)).select_from(User).outerjoin(
            NotificationPrefs, NotificationPrefs.user_id == User.id).where(shows_dhruv).group_by(setting)):
        out.frequency[name] = n
    ignored = select(NotificationLog.user_id, func.count(NotificationLog.id).label("n")).where(
        *ignored_filter()).group_by(NotificationLog.user_id).subquery()
    for reports, n in db.execute(select(User.dhruv_seen_at.is_not(None), func.coalesce(ignored.c.n, 0)).select_from(User)
                                 .outerjoin(ignored, ignored.c.user_id == User.id).where(shows_dhruv)):
        out.quiet["not reported" if not reports else "paused" if n >= IGNORED_PAUSED
                  else "weekly" if n >= IGNORED_WEEKLY else "normal"] += 1
    return out


def render(s: Stats, days: int) -> str:
    lines = [f"Messages Dhruv started, last {days} days",
             f"{'type':<18}{'sent':>8}{'seen':>8}{'replied 24h':>13}{'by chip':>9}"]
    lines += [f"{name:<18}{r.sent:>8}{r.seen:>8}{r.replied_24h:>13}{r.chip:>9}"
              for name, r in sorted(s.types.items(), key=lambda x: (-x[1].sent, x[0]))]
    total = [sum(getattr(r, f) for r in s.types.values()) for f in ("sent", "seen", "replied_24h", "chip")]
    lines += [f"{'all':<18}{total[0]:>8}{total[1]:>8}{total[2]:>13}{total[3]:>9}", "", "Accounts by frequency setting"]
    lines += [f"{name:<18}{s.frequency[name]:>8}" for name in ("daily", "important", "off")]
    lines += ["", "Accounts by quiet state"] + [f"{name:<18}{s.quiet[name]:>8}" for name in QUIET_STATES]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=14, help="how far back to count messages (default 14)")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("--days must be at least 1")
    url = get_settings().database_url
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with Session(create_engine(normalize_database_url(url))) as db:
        print(render(collect(db, args.days), args.days))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
