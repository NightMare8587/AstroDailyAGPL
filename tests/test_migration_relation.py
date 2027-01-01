"""Migration 0035 on a Postgres that already has people in it (only runs when TEST_DATABASE_URL is set)."""
import os
import threading
import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from astrodaily.config import get_settings

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs Postgres")
CFG = Config("alembic.ini")

ADD_PROFILE = text("INSERT INTO birth_profiles (id, user_id, label, birth_date, birth_time, latitude, longitude, timezone, "
                   "created_at, updated_at) SELECT gen_random_uuid(), id, :label, '1990-05-15', '10:00', 28.6, 77.2, "
                   "'Asia/Kolkata', now(), now() FROM users")


@pytest.fixture
def old(engine, monkeypatch):
    """The database as it was before 0035, with a person and their profile."""
    if engine.dialect.name != "postgresql":
        pytest.skip("needs Postgres")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    get_settings.cache_clear()
    command.downgrade(CFG, "0034")
    with engine.begin() as c:
        c.execute(text("INSERT INTO users (id, google_sub, email, email_verified, language, created_at) "
                       "VALUES (gen_random_uuid(), 's', 'p@example.com', true, 'en', now())"))
        c.execute(ADD_PROFILE, {"label": "Me"})
    yield engine
    command.upgrade(CFG, "head")


def _rows(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT label, relation FROM birth_profiles ORDER BY 1")).all()


def _version(engine):
    with engine.connect() as c:
        return c.scalar(text("SELECT version_num FROM alembic_version"))


def test_profiles_are_kept_and_old_code_still_works(old):
    command.upgrade(CFG, "head")
    assert _rows(old) == [("Me", None)]
    with old.begin() as c:  # the code from before it does not know the new column
        c.execute(ADD_PROFILE, {"label": "Mom"})
    command.downgrade(CFG, "0034")
    command.upgrade(CFG, "head")
    assert _rows(old) == [("Me", None), ("Mom", None)]


def test_it_waits_for_its_turn_without_blocking_the_others(old):
    done = threading.Event()
    with old.connect() as busy:
        busy.execute(text("SELECT 1 FROM birth_profiles FOR UPDATE"))  # a long transaction on the table
        run = threading.Thread(target=lambda: (command.upgrade(CFG, "0035"), done.set()))
        run.start()
        slowest, end = 0.0, time.monotonic() + 7
        while time.monotonic() < end:
            start = time.monotonic()
            with old.begin() as c:
                c.execute(text("SELECT count(*) FROM birth_profiles"))
            slowest = max(slowest, time.monotonic() - start)
            time.sleep(0.02)
        assert not done.is_set() and _version(old) == "0034" and slowest < 3
    run.join(20)
    assert done.is_set() and _version(old) == "0035"
