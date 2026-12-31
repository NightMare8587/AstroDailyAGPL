"""Load GeoNames populated places into the database: one country in full, or every country except India: its towns, and
Nepal and Sri Lanka in full.

    python -m astrodaily.tools.import_geonames --country IN
    python -m astrodaily.tools.import_geonames --world

Data: GeoNames (https://www.geonames.org), licensed CC BY 4.0. Safe to re-run, in one transaction. Downloads go to a temporary folder unless --data-dir already
holds the files (<CC>.zip, alternatenames_<CC>.zip, admin1CodesASCII.txt, admin2Codes.txt; for --world cities1000.zip or
cities1000.txt, NP.zip, LK.zip, admin1CodesASCII.txt, admin2Codes.txt, countryInfo.txt). --world never touches India's places, and --country IN no other's.
Places are updated in place (GeoNames ids are stable), so users' saved home places survive a re-run;
only places that no longer exist in GeoNames are removed.
"""
import argparse
import csv
import io
import re
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

from sqlalchemy import ColumnElement, create_engine, delete, func, insert, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine

from ..config import get_settings
from ..db import normalize_database_url
from ..models import Place, PlaceName
from ..places.aliases import ALIASES
from ..places.countries import COUNTRIES, HOME
from ..places.normalize import normalize

BASE_URL = "https://download.geonames.org/export/dump/"
MAX_NAMES_PER_PLACE = 16
MAX_HINDI_NAMES = 6
BATCH = 5000

_DEVANAGARI = re.compile("[\u0900-\u097f]")
# Letters and endings that Hindi does not use but Marathi (ॅ, ळ, व्ह), Nepali and Sanskrit (ञ्, ङ्, a final virama) do.
_NOT_HINDI = re.compile("[ॅळऍ]|व्ह|[ञङ]्|्$")
# The app reads English and Hindi: names in other scripts would only take room.
_READABLE = re.compile("[\u0020-\u024f\u0900-\u097f\u2019]+")
# Alternate names are kept for every place in the countries the app is offered in, and elsewhere only for bigger places:
# those of small towns there are mostly spellings in other languages, and were a third of the size.
_ALL_NAMES_IN = {"US", "GB", "CA", "AE", "SG", "MY", "NP", "LK"}
_ALL_NAMES_FROM = 15000  # people
# Loaded from their own files, villages included, as many people from there were born in one.
_IN_FULL = ("NP", "LK")
# Their GeoNames names carry transliteration marks nobody writes (Birgañj, Butwāl); the plain name is shown instead.
_PLAIN_NAMES = {"NP", "LK", "BD", "PK", "BT"}


def load_admin_names(lines: Iterable[str], country: str) -> dict[str, str]:
    """admin1CodesASCII.txt / admin2Codes.txt: 'IN.36<TAB>Uttar Pradesh<TAB>...' -> {'IN.36': 'Uttar Pradesh'}."""
    out: dict[str, str] = {}
    prefix = country + "."
    for row in csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) >= 2 and row[0].startswith(prefix):
            out[row[0]] = row[1]
    return out


def load_hindi_names(lines: Iterable[str]) -> dict[int, list[str]]:
    """alternateNames: every Hindi name per place (historic ones skipped), the preferred one first.

    All of them are searchable, because people type different spellings (Mumbai has three in GeoNames)."""
    found: dict[int, list[tuple[bool, int, str]]] = {}
    for n, row in enumerate(csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)):
        if len(row) < 5 or row[2] != "hi" or not row[3] or row[7:8] == ["1"]:  # skip historic
            continue
        try:
            gid = int(row[1])
        except ValueError:
            continue
        found.setdefault(gid, []).append((row[4] != "1", n, row[3]))  # False sorts first: preferred, then file order
    out: dict[int, list[str]] = {}
    for gid, items in found.items():
        names: list[str] = []
        for _, _, name in sorted(items):
            if name not in names:
                names.append(name)
        out[gid] = names[:MAX_HINDI_NAMES]
    return out


def _search_names(raw: Iterable[str]) -> list[str]:
    names: list[str] = []
    for n in raw:
        norm = normalize(n)
        if norm and norm not in names:
            names.append(norm)
        if len(names) >= MAX_NAMES_PER_PLACE:
            break
    return names


def parse_places(
    lines: Iterable[str], country: str, admin1: dict[str, str], admin2: dict[str, str],
    hindi: dict[int, list[str]],
) -> Iterator[tuple[dict, list[str]]]:
    """Yield (place row, normalised search names) for populated places (feature class P)."""
    for row in csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) < 18 or row[6] != "P" or row[8] != country:
            continue
        try:
            gid = int(row[0])
            lat, lon = float(row[4]), float(row[5])
            population = int(row[14] or 0)
        except ValueError:
            continue
        a1 = admin1.get(f"{country}.{row[10]}") if row[10] else None
        a2 = admin2.get(f"{country}.{row[10]}.{row[11]}") if row[10] and row[11] else None
        hi_names = list(hindi.get(gid, []))
        alias = ALIASES.get(gid)
        if alias and alias[0] == row[1]:  # applied only when the English name matches the expected one
            hi_names = [*alias[1], *(n for n in hi_names if n not in alias[1])]
        name_hi = hi_names[0] if hi_names else None
        place = {
            "id": gid, "name": row[1], "name_hi": name_hi, "state": a1, "district": a2,
            "country_code": country, "latitude": lat, "longitude": lon,
            "population": population, "timezone": row[17] or "UTC",
        }
        # The Hindi name goes right after the primary names: big cities have hundreds of alternate names and the
        # per-place cap would otherwise cut the Hindi one off (Pune, Delhi and Mumbai were unsearchable in Hindi).
        names = _search_names([row[1], row[2], *hi_names, *(row[3].split(",") if row[3] else [])])
        yield place, names


def load_countries(lines: Iterable[str]) -> set[str]:
    """countryInfo.txt: the country codes, without the comment lines."""
    return {line.split("\t", 1)[0] for line in lines if line.strip() and not line.startswith("#")}


def parse_world(lines: Iterable[str], admin1: dict[str, str], countries: set[str],
                admin2: dict[str, str] | None = None) -> Iterator[tuple[dict, list[str]]]:
    """Like parse_places, for the file with the towns of every country, or the full file of one of them. India is skipped:
    it has its own, fuller data."""
    for row in csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) < 18 or row[6] != "P" or row[8] == HOME or row[8] not in countries or not row[17]:
            continue
        try:
            gid = int(row[0])
            lat, lon = float(row[4]), float(row[5])
            population = int(row[14] or 0)
        except ValueError:
            continue
        if row[8] == "NP" and row[7] == "PPLL" and not population:
            continue  # 78,000 tiny localities; the few with a population are real towns
        others = [n for n in row[3].split(",") if n and len(n) <= 200 and _READABLE.fullmatch(n)]
        hi_names = [n for n in others if _DEVANAGARI.search(n)]
        shown = [n for n in hi_names if not _NOT_HINDI.search(n)]
        alias = ALIASES.get(gid)
        if alias and alias[0] == row[1]:
            hi_names = [*alias[1], *(n for n in hi_names if n not in alias[1])]
            shown = list(alias[1])
        place = {
            "id": gid, "name": row[2] if row[8] in _PLAIN_NAMES and row[2] else row[1], "name_hi": shown[0] if shown else None,
            "state": admin1.get(f"{row[8]}.{row[10]}"), "district": (admin2 or {}).get(f"{row[8]}.{row[10]}.{row[11]}"),
            "country_code": row[8],
            "latitude": lat, "longitude": lon, "population": population, "timezone": row[17],
        }
        if row[8] not in _ALL_NAMES_IN and population < _ALL_NAMES_FROM:
            others = []
        yield place, _search_names([row[1], row[2], *hi_names[:MAX_HINDI_NAMES], *(n for n in others if n not in hi_names)])


def _read_zip_member(path: Path, member: str) -> io.TextIOWrapper:
    zf = zipfile.ZipFile(path)
    return io.TextIOWrapper(zf.open(member), encoding="utf-8", newline="")


def _download(name: str, dest: Path) -> Path:
    target = dest / name.replace("/", "_")
    with urllib.request.urlopen(BASE_URL + name, timeout=120) as r, open(target, "wb") as f:  # noqa: S310
        while chunk := r.read(1 << 20):
            f.write(chunk)
    return target


def _upsert(engine: Engine):
    """INSERT ... ON CONFLICT (id) DO UPDATE for places, for the engine's SQL dialect."""
    ins = postgresql.insert if engine.dialect.name == "postgresql" else sqlite.insert
    stmt = ins(Place)
    columns = [c.name for c in Place.__table__.columns if c.name != "id"]
    return stmt.on_conflict_do_update(index_elements=[Place.id], set_={c: stmt.excluded[c] for c in columns})


def import_country(engine: Engine, country: str, data_dir: Path) -> tuple[int, int]:
    """Load files from data_dir into the DB. Returns (places, names) processed."""
    admin1 = load_admin_names(open(data_dir / "admin1CodesASCII.txt", encoding="utf-8", newline=""), country)
    admin2 = load_admin_names(open(data_dir / "admin2Codes.txt", encoding="utf-8", newline=""), country)
    hindi = load_hindi_names(_read_zip_member(data_dir / f"alternatenames_{country}.zip", f"{country}.txt"))
    rows = parse_places(
        _read_zip_member(data_dir / f"{country}.zip", f"{country}.txt"), country, admin1, admin2, hindi)
    return _replace(engine, Place.country_code == country, rows)


def import_world(engine: Engine, data_dir: Path) -> tuple[int, int]:
    """Load every country except India: the towns (about 1,000 people or more), and all of Nepal and Sri Lanka. Returns
    (places, names) processed."""
    with open(data_dir / "countryInfo.txt", encoding="utf-8", newline="") as f:
        countries = load_countries(f) & COUNTRIES.keys()
    with open(data_dir / "admin1CodesASCII.txt", encoding="utf-8", newline="") as f:
        admin1 = {row[0]: row[1] for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE) if len(row) >= 2}
    admin2: dict[str, str] = {}
    for country in _IN_FULL:
        with open(data_dir / "admin2Codes.txt", encoding="utf-8", newline="") as f:
            admin2 |= load_admin_names(f, country)

    def rows() -> Iterator[tuple[dict, list[str]]]:
        plain = data_dir / "cities1000.txt"
        with (open(plain, encoding="utf-8", newline="") if plain.exists()
              else _read_zip_member(data_dir / "cities1000.zip", "cities1000.txt")) as f:
            yield from parse_world(f, admin1, countries.difference(_IN_FULL))
        for country in _IN_FULL:
            with _read_zip_member(data_dir / f"{country}.zip", f"{country}.txt") as f:
                yield from parse_world(f, admin1, {country}, admin2)

    return _replace(engine, Place.country_code != HOME, rows(), world=True)


def _replace(engine: Engine, scope: ColumnElement[bool], rows: Iterable[tuple[dict, list[str]]],
             world: bool = False) -> tuple[int, int]:
    """Bring the places in ``scope`` in line with ``rows``, in one transaction. For the world a file that lost more than
    half of the places there were (cut short, say) is refused and changes nothing; so is one of Nepal or Sri Lanka."""
    upsert = _upsert(engine)
    places = names = 0
    seen: set[int] = set()
    with engine.begin() as conn:
        existing = {i: country for i, country in conn.execute(select(Place.id, Place.country_code).where(scope))}
        # Search names carry no references, so they are simply rebuilt.
        conn.execute(delete(PlaceName).where(PlaceName.place_id.in_(select(Place.id).where(scope))))
        place_batch: dict[int, dict] = {}
        name_batch: list[dict] = []

        def flush() -> None:
            nonlocal places, names
            if world and place_batch:  # an id that India's own data already uses stays India's
                taken = set(conn.scalars(select(Place.id).where(Place.id.in_(place_batch), ~scope)))
                for gid in taken:
                    del place_batch[gid]
                name_batch[:] = [n for n in name_batch if n["place_id"] not in taken]
            if place_batch:
                conn.execute(upsert, list(place_batch.values()))
            if name_batch:
                conn.execute(insert(PlaceName), name_batch)
            places += len(place_batch)
            names += len(name_batch)
            place_batch.clear()
            name_batch.clear()

        for place, norms in rows:
            if place["id"] in seen:
                continue
            seen.add(place["id"])
            place_batch[place["id"]] = place
            name_batch.extend({"place_id": place["id"], "name_norm": n} for n in norms)
            if len(place_batch) >= BATCH:
                flush()
        flush()
        # Places GeoNames no longer lists. Users who had one as home city get it cleared (ON DELETE SET NULL).
        gone = sorted(existing.keys() - seen)
        for part in (set(existing.values()), *({c} for c in _IN_FULL)) if world else ():
            had, lost = (sum(existing[i] in part for i in ids) for ids in (existing, gone))
            if lost * 2 > had:
                raise ValueError(f"The files lack {lost} of the {had} places there are in {', '.join(sorted(part)[:3])}"
                                 f"{' and so on' if len(part) > 3 else ''}. Nothing was changed.")
        for i in range(0, len(gone), 1000):
            conn.execute(delete(Place).where(Place.id.in_(gone[i:i + 1000])))
    return places, names


def table_sizes(engine: Engine) -> str:
    """The size of the two tables with their indexes, for the log (Postgres only)."""
    if engine.dialect.name != "postgresql":
        return ""
    with engine.connect() as conn:
        sizes = {t: conn.scalar(select(func.pg_total_relation_size(t))) / 1e6 for t in ("places", "place_names")}
    return ", ".join(f"{t} {mb:.0f} MB" for t, mb in sizes.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--country", default="IN", help="ISO country code (default IN)")
    ap.add_argument("--world", action="store_true", help="every country except India, instead of one country")
    ap.add_argument("--data-dir", type=Path, help="folder that already holds the GeoNames files")
    ap.add_argument("--database-url", help="override DATABASE_URL")
    args = ap.parse_args(argv)

    url = args.database_url or get_settings().database_url
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    engine = create_engine(normalize_database_url(url), pool_pre_ping=True)
    country = args.country.upper()

    def run(data_dir: Path) -> None:
        p, n = import_world(engine, data_dir) if args.world else import_country(engine, country, data_dir)
        print(f"Imported {p} places and {n} search names for {'the world except India' if args.world else country}")
        if sizes := table_sizes(engine):
            print(f"Tables now, with indexes: {sizes}")

    if args.data_dir:
        run(args.data_dir)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            files = [(n, n) for n in (
                "cities1000.zip", *(f"{c}.zip" for c in _IN_FULL), "admin1CodesASCII.txt", "admin2Codes.txt", "countryInfo.txt")] if args.world else [
                (f"{country}.zip", f"{country}.zip"),
                (f"alternatenames/{country}.zip", f"alternatenames_{country}.zip"),
                ("admin1CodesASCII.txt", "admin1CodesASCII.txt"),
                ("admin2Codes.txt", "admin2Codes.txt"),
            ]
            for name, saved in files:
                print("Downloading", name, file=sys.stderr)
                path = _download(name, d)
                path.rename(d / saved)
            run(d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
