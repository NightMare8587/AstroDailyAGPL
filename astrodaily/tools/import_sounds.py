"""Load the Sounds library from a JSON file into the database.

    python -m astrodaily.tools.import_sounds <file.json or https address> [--check]

The file is a JSON list of {"slug", "scene", "title_en", "title_hi", "url", "premium", "licence", "source_url",
"art"(optional, default nature), "credit"(optional), "sort"(optional)}. Only licences that allow use in a paid app are accepted, and a CC-BY
track must carry its credit line. Nothing is written if any row fails. Tracks missing from the file are marked
``retired`` (not deleted). On Railway the start command runs this with $SOUNDS_IMPORT_URL, so pushing
``audio/sounds-import.json`` and redeploying loads the library.
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import normalize_database_url
from ..models import SoundTrack

SCENES = {"sleep", "focus", "calm"}
ARTS = {"rain", "ocean", "forest", "fire", "nature"}  # the pictures the app can draw
# CC BY-NC, CC BY-ND and any custom "free for personal use" licence are not allowed in a paid app.
LICENCES = {"CC0", "CC-BY-3.0", "CC-BY-4.0", "commissioned", "licensed"}
NEEDS_CREDIT = {"CC-BY-3.0", "CC-BY-4.0"}
REQUIRED = ("slug", "scene", "title_en", "title_hi", "url", "premium", "licence", "source_url")


def check(rows: list) -> list[str]:
    problems, seen = [], set()
    for i, r in enumerate(rows):
        where = f"row {i}"
        if not isinstance(r, dict):
            problems.append(f"{where}: not an object")
            continue
        missing = [k for k in REQUIRED if k not in r or (k != "premium" and r[k] in (None, ""))]
        if missing:
            problems.append(f"{where}: missing {missing}")
            continue
        where = f"{r['slug']}"
        if r["slug"] in seen:
            problems.append(f"{where}: slug used twice")
        seen.add(r["slug"])
        if r["scene"] not in SCENES:
            problems.append(f"{where}: scene must be one of {sorted(SCENES)}")
        if r.get("art", "nature") not in ARTS:
            problems.append(f"{where}: art must be one of {sorted(ARTS)}")
        if r["licence"] not in LICENCES:
            problems.append(f"{where}: licence {r['licence']!r} is not allowed (use one of {sorted(LICENCES)})")
        if r["licence"] in NEEDS_CREDIT and not r.get("credit"):
            problems.append(f"{where}: {r['licence']} needs a credit line")
        if not str(r["url"]).startswith("https://"):
            problems.append(f"{where}: url must be https")
        if not isinstance(r["premium"], bool):
            problems.append(f"{where}: premium must be true or false")
    return problems


def upsert(session: Session, rows: list[dict]) -> dict[str, int]:
    existing = {t.slug: t for t in session.scalars(select(SoundTrack))}
    added = updated = retired = 0
    for r in rows:
        fields = dict(scene=r["scene"], art=r.get("art", "nature"), title_en=r["title_en"], title_hi=r["title_hi"], url=r["url"], premium=r["premium"],
                      licence=r["licence"], source_url=r["source_url"], credit=r.get("credit"), sort=r.get("sort", 0), status="live")
        t = existing.get(r["slug"])
        if t is None:
            session.add(SoundTrack(slug=r["slug"], **fields))
            added += 1
        elif any(getattr(t, k) != v for k, v in fields.items()):
            for k, v in fields.items():
                setattr(t, k, v)
            updated += 1
    wanted = {r["slug"] for r in rows}
    for slug, t in existing.items():
        if slug not in wanted and t.status != "retired":
            t.status = "retired"
            retired += 1
    return {"added": added, "updated": updated, "retired": retired}


def read_source(source: str) -> str:
    if source.startswith("https://"):
        with urllib.request.urlopen(source, timeout=20) as r:
            return r.read().decode("utf-8")
    return Path(source).read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="a JSON file, or an https address of one")
    ap.add_argument("--check", action="store_true", help="validate only")
    args = ap.parse_args(argv)
    rows = json.loads(read_source(args.file))
    if not isinstance(rows, list):
        raise SystemExit("expected a JSON list")
    problems = check(rows)
    print(f"{len(rows)} tracks, {len(problems)} problems")
    for p in problems:
        print("PROBLEM", p)
    if problems:
        print("Nothing imported.")
        return 1
    if args.check:
        return 0
    url = get_settings().database_url
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = create_engine(normalize_database_url(url))
    with Session(engine) as session, session.begin():
        print(upsert(session, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
