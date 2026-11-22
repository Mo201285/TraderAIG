"""Is this database the running system's own, or somewhere disposable?

The rule lives here rather than inline in `conftest.py` so that it can be tested
directly. A guard that can only be exercised by breaking the suite's isolation is
a guard nobody discovers is broken -- and this one had already broken silently
before anyone wrote a test for it.
"""
import os
from urllib.parse import urlparse

LIVE_SQLITE_SUFFIX = "/.data/traderaig.db"
_DEPLOYTEST_DB_SUFFIX = "_deploytest"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_deploytest_url(url: str) -> bool:
    """True only for a throwaway PostgreSQL database on this machine.

    The deployment-verification harness (scripts/postgres_deploytest.py)
    stands up a scratch server and needs the suite to run against it.
    That is the one Postgres a suite run may touch, and it is fenced
    twice: the host must be loopback, and the database name must carry
    the `_deploytest` marker -- a production-shaped name stays refused
    even on loopback, and a marked name stays refused off it.
    """
    try:
        parsed = urlparse(str(url))
    except ValueError:
        return False
    if not parsed.scheme.startswith("postgresql"):
        return False
    if (parsed.hostname or "") not in _LOOPBACK_HOSTS:
        return False
    database = (parsed.path or "").lstrip("/")
    return bool(database) and database.endswith(_DEPLOYTEST_DB_SUFFIX)


def bound_to_the_live_database(url: str) -> bool:
    """True when this engine URL addresses the live backend's own storage.

    Two answers count as live. The SQLite file the 24/7 backend reads and writes
    is one, and a configured Postgres is the other: `persistence/db.py` prefers
    `POSTGRES_HOST` over any SQLite path, so a suite run on a developer machine
    with that variable set is pointed at production storage no matter what
    `TRADERAIG_DB_PATH` says.

    The filename match is deliberately loose. A `.bak` copy of the live database
    sits beside it and contains the same rows, and restoring production data from
    a backup is a reasonable operator action and an unreasonable test action --
    so anything carrying the live name is treated as live rather than waved
    through because the suffix is not an exact match.
    """
    if os.getenv("POSTGRES_HOST"):
        # One narrow exception, approved as such: the deploytest's
        # scratch database (see `_is_deploytest_url`). The URL is what
        # is judged -- it is where the writes would actually land.
        return not _is_deploytest_url(url)
    return LIVE_SQLITE_SUFFIX in str(url).replace("\\", "/")
