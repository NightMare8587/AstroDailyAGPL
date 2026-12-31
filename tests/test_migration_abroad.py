"""Migration 0034 on a Postgres that already has people in it (only runs when TEST_DATABASE_URL is set)."""
import importlib.util
import os
import threading
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from astrodaily.config import get_settings

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs Postgres")
CFG = Config("alembic.ini")


@pytest.fixture
def old(engine, monkeypatch):
    """The database as it was before 0034, with three people and their profiles."""
    if engine.dialect.name != "postgresql":
        pytest.skip("needs Postgres")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    get_settings.cache_clear()
    command.downgrade(CFG, "0033")
    with engine.begin() as c:
        for n in range(3):
            c.execute(text("INSERT INTO users (id, google_sub, email, email_verified, language, created_at) "
                           "VALUES (gen_random_uuid(), :s, :e, true, 'en', now())"), {"s": f"s{n}", "e": f"p{n}@example.com"})
        c.execute(text("INSERT INTO birth_profiles (id, user_id, label, birth_date, birth_time, latitude, longitude, timezone, "
                       "created_at, updated_at) SELECT gen_random_uuid(), id, 'Me', '1990-05-15', '10:00', 28.6, 77.2, "
                       "'Asia/Kolkata', now(), now() FROM users"))
    yield engine
    command.upgrade(CFG, "head")


def _rows(engine):
    with engine.connect() as c:
        return (c.execute(text("SELECT google_sub, email, astrology_known FROM users ORDER BY 1")).all(),
                c.execute(text("SELECT label, birth_place_approximate FROM birth_profiles")).all())


def _version(engine):
    with engine.connect() as c:
        return c.scalar(text("SELECT version_num FROM alembic_version"))


def test_people_and_profiles_are_kept(old):
    command.upgrade(CFG, "head")
    expected = [(f"s{n}", f"p{n}@example.com", None) for n in range(3)], [("Me", False)] * 3
    assert _rows(old) == expected
    with old.begin() as c:  # the code from before it does not know the new columns
        c.execute(text("INSERT INTO birth_profiles (id, user_id, label, birth_date, birth_time, latitude, longitude, timezone, created_at, "
                       "updated_at) SELECT gen_random_uuid(), id, 'Mom', '1960-01-01', '10:00', 1, 1, 'UTC', now(), now() FROM users LIMIT 1"))
    command.downgrade(CFG, "0033")
    command.upgrade(CFG, "head")
    assert _rows(old)[0] == expected[0]


def test_it_waits_for_its_turn_without_blocking_the_others(old):
    done = threading.Event()
    with old.connect() as busy:
        busy.execute(text("SELECT 1 FROM users FOR UPDATE"))  # a long transaction on the second of the two tables
        run = threading.Thread(target=lambda: (command.upgrade(CFG, "0034"), done.set()))
        run.start()
        slowest, end = 0.0, time.monotonic() + 7
        while time.monotonic() < end:
            start = time.monotonic()
            with old.begin() as c:
                c.execute(text("UPDATE birth_profiles SET label = 'Me'"))
                c.execute(text("SELECT count(*) FROM users"))
            slowest = max(slowest, time.monotonic() - start)
            time.sleep(0.02)
        assert not done.is_set() and _version(old) == "0033" and slowest < 3
    run.join(20)
    assert done.is_set() and _version(old) == "0034"


def test_if_it_never_gets_a_turn_nothing_has_changed(old, monkeypatch):
    path = Path(CFG.get_main_option("script_location") or "alembic") / "versions" / "0034_abroad.py"
    spec = importlib.util.spec_from_file_location("m0034", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    monkeypatch.setattr(module, "TRIES", 1)
    with old.connect() as busy:
        busy.execute(text("SELECT 1 FROM birth_profiles FOR UPDATE"))
        with old.connect() as c, Operations.context(MigrationContext.configure(c)), pytest.raises(OperationalError, match="lock timeout"):
            module.upgrade()
    with old.connect() as c:
        assert not c.scalar(text("SELECT count(*) FROM information_schema.columns WHERE column_name IN "
                                 "('birth_place_approximate', 'astrology_known')"))
