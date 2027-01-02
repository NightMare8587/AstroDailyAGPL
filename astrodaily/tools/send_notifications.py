"""Send due reminders, daily cards, planet alerts and Premium offers.

    python -m astrodaily.tools.send_notifications [--dry-run]

Run it every 5 to 10 minutes (Railway cron). Claims guard repeat sends per local day, or per purchase for a trial
reminder. Without FCM_SERVICE_ACCOUNT_JSON it only logs what it would do.
"""
import argparse
import logging
import sys
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ..config import get_settings
from ..content.catalog import load_catalog
from ..db import normalize_database_url
from ..notify.dispatch import RunResult, run_once
from ..notify.extras import run_extras_once
from ..notify.fasts import run_fasts_once
from ..notify.followups import run_followups_once
from ..notify.offers import run_offers_once
from ..notify.plan import plan_users, run_plan_once
from ..notify.sender import LogSender, Sender, make_sender
from ..notify.transit import run_transit_once
from ..notify.trial_end import run_trial_end_once
from ..notify.worship import run_worship_once


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="claim and build messages but send nothing")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = get_settings()
    if not s.database_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    sender = LogSender() if args.dry_run else make_sender(s.fcm_service_account_json)  # dry-run never sends
    engine = create_engine(normalize_database_url(s.database_url))
    with Session(engine) as db:
        runs = run_all(db, sender, dry_run=args.dry_run)
    for name, run in runs.items():
        print(f"{name}:", run)
    return 1 if any(run.errors for run in runs.values()) else 0


def run_all(db: Session, sender: Sender, now: datetime | None = None, dry_run: bool = False) -> dict[str, RunResult]:
    """Every kind of message, once. With the daily plan on (NOTIFY_PLAN_ENABLED) the accounts it serves are left out of
    the other runs, apart from the trial reminder and Dhruv's follow-ups, which count towards their places."""
    s = get_settings()
    late = s.notify_max_late_minutes
    plan = s.notify_plan_enabled
    only = (~plan_users(),) if plan else ()
    runs: dict[str, RunResult] = {}
    runs["trial end"] = run_trial_end_once(db, sender, now=now, dry_run=dry_run or not s.fcm_service_account_json)
    # First: the follow-ups go ahead of other messages in Dhruv's daily limit.
    runs["follow-ups"] = run_followups_once(db, sender, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    if plan:
        runs["follow-ups (plan)"] = run_followups_once(db, sender, now=now, max_late_minutes=45, dry_run=dry_run,
                                                       only=(plan_users(),), ttl=3600)
    catalog = load_catalog(db)
    runs["daily"] = run_once(db, sender, catalog, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    runs["transit alerts"] = run_transit_once(db, sender, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    runs["extras"] = run_extras_once(db, sender, load_catalog(db), now=now, max_late_minutes=late, dry_run=dry_run,
                                     only=only)
    runs["fasts"] = run_fasts_once(db, sender, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    runs["worship"] = run_worship_once(db, sender, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    runs["offers"] = run_offers_once(db, sender, now=now, max_late_minutes=late, dry_run=dry_run, only=only)
    if plan:
        runs["plan"] = run_plan_once(db, sender, load_catalog(db), now=now, dry_run=dry_run)
    return runs


if __name__ == "__main__":
    raise SystemExit(main())
