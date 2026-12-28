"""The tests run the real pipeline against a throwaway PostgreSQL database.

They create `pipeshift_test` on the server named by PIPESHIFT_TEST_SERVER and drop
it afterwards, so they never touch the database in your .env.
"""
import os
import sys
from pathlib import Path

import psycopg2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from load_source import load_source  # noqa: E402
from make_sample import make_sample  # noqa: E402

SERVER = os.environ.get("PIPESHIFT_TEST_SERVER", "postgresql://localhost:5432")
TEST_DB = "pipeshift_test"
CLICKS = 5_000


def _admin(sql):
    conn = psycopg2.connect(f"{SERVER}/postgres", connect_timeout=5)
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture(scope="session")
def env(tmp_path_factory):
    """Point Pipeshift at a temporary folder and a local DuckDB target."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_DSN", f"{SERVER}/{TEST_DB}")
        mp.setenv("PIPESHIFT_TARGET", "duckdb")
        mp.setenv("PIPESHIFT_DATA_DIR", str(tmp_path_factory.mktemp("data")))
        yield mp


@pytest.fixture(scope="session")
def source(env, tmp_path_factory):
    """A PostgreSQL source filled with the synthetic sample."""
    try:
        _admin(f"DROP DATABASE IF EXISTS {TEST_DB}")
    except psycopg2.OperationalError as error:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"PostgreSQL is not reachable at {SERVER}: {error}")
    _admin(f"CREATE DATABASE {TEST_DB}")
    sample = make_sample(tmp_path_factory.mktemp("sample"), students=200, clicks=CLICKS)
    load_source(sample)
    yield f"{SERVER}/{TEST_DB}"
    _admin(f"DROP DATABASE {TEST_DB}")


@pytest.fixture
def migrated(source):
    """The source, freshly migrated. Rebuilt per test, since some tests damage the target."""
    from pipeshift.extract import run_extract
    from pipeshift.load import run_load
    from pipeshift.transform import run_transform

    # Small batches, so that pagination is exercised.
    run_extract(batch_size=1_500)
    run_transform()
    run_load()
    return source
