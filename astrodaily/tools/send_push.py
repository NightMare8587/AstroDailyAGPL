"""Send one hand-written push message.

    python -m astrodaily.tools.send_push --title "Hello" --body "Test" --click-action sounds --email me@example.com
    python -m astrodaily.tools.send_push --title ... --body ... --token <fcm token>
    python -m astrodaily.tools.send_push --title ... --body ... --everyone --yes

Add --dry-run to count the devices without sending. It runs against the configured database, so on Railway it
must be started inside the service (see docs/notifications.md for the HTTP way, which works from anywhere).
"""
import argparse
import sys

from ..config import get_settings
from ..db import get_engine
from ..notify.custom import CLICK_ACTIONS, CustomPushError, send_custom, valid_click_action
from ..notify.sender import LogSender, make_sender
from sqlalchemy.orm import Session


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--title", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--click-action", type=lambda v: v if valid_click_action(v) else ap.error("click-action must be one of: " + ", ".join(CLICK_ACTIONS) + ", planet:<career|money|relationships|health|mind>"), help="the screen a tap opens, or planet:<area> (default: just open the app)")
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--email", help="every active phone of this account")
    target.add_argument("--token", help="one FCM token")
    target.add_argument("--everyone", action="store_true", help="every active phone (needs --yes)")
    ap.add_argument("--yes", action="store_true", help="confirm --everyone")
    ap.add_argument("--dry-run", action="store_true", help="count the devices, send nothing")
    args = ap.parse_args(argv)
    if args.everyone and not args.yes and not args.dry_run:
        print("--everyone sends to every user: add --yes to confirm (or --dry-run to count)", file=sys.stderr)
        return 2

    s = get_settings()
    sender = LogSender() if args.dry_run else make_sender(s.fcm_service_account_json)
    if not s.database_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    with Session(get_engine()) as db:
        try:
            res = send_custom(db, sender, title=args.title, body=args.body, click_action=args.click_action,
                              email=args.email, token=args.token, everyone=args.everyone, dry_run=args.dry_run)
        except CustomPushError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    print(f"sender={res.sender} devices={res.devices} sent={res.sent} dead={res.dead} failed={res.failed}"
          + (" (dry run)" if res.dry_run else ""))
    if res.sender == "log" and not args.dry_run:
        print("note: no FCM credentials here, nothing was really sent", file=sys.stderr)
    return 0 if res.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
