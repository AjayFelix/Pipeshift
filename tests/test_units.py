"""Tests that need no database."""
import io

import duckdb
import pytest
from load_source import CleanedCsv
from make_sample import make_sample

from pipeshift.config import get_settings
from pipeshift.sql_guard import require_select


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("PIPESHIFT_TARGET", "MOTHERDUCK_TOKEN", "POSTGRES_DSN"):
        monkeypatch.setenv(name, "")


def test_missing_value_marker_becomes_blank():
    raw = '"id","note","score"\n"1","why?","?"\n"2","?","7"\n'
    assert CleanedCsv(io.StringIO(raw)).read() == "1,why?,\r\n2,,7\r\n"


@pytest.mark.parametrize("size", [1, 5, 1000])
def test_cleaned_csv_is_the_same_in_any_chunk_size(size):
    raw = '"a","b"\n' + "".join(f'"{i}","?"\n' for i in range(50))
    reader = CleanedCsv(io.StringIO(raw))
    chunks = list(iter(lambda: reader.read(size), ""))
    assert "".join(chunks) == CleanedCsv(io.StringIO(raw)).read()
    assert all(len(chunk) <= size for chunk in chunks)


def test_sample_is_reproducible(tmp_path):
    a = make_sample(tmp_path / "a", students=20, clicks=100)
    b = make_sample(tmp_path / "b", students=20, clicks=100)
    assert len(list(a.iterdir())) == 7
    for path in a.iterdir():
        assert path.read_bytes() == (b / path.name).read_bytes()


def test_a_fresh_clone_uses_local_duckdb():
    assert get_settings().target == "duckdb"


def test_a_token_selects_motherduck(monkeypatch):
    monkeypatch.setenv("MOTHERDUCK_TOKEN", "token")
    assert get_settings().target == "motherduck"


def test_motherduck_without_a_token_is_refused(monkeypatch):
    monkeypatch.setenv("PIPESHIFT_TARGET", "motherduck")
    with pytest.raises(RuntimeError, match="MOTHERDUCK_TOKEN"):
        get_settings()


def test_the_driver_is_always_named(monkeypatch):
    monkeypatch.setenv("POSTGRES_DSN", "postgresql://u:p@host:5432/db")
    assert get_settings().sqlalchemy_url == "postgresql+psycopg2://u:p@host:5432/db"


@pytest.mark.parametrize("sql", ["SELECT 1", "WITH a AS (SELECT 1 AS x) SELECT x FROM a", "FROM range(3);"])
def test_reading_is_allowed(sql):
    assert require_select(duckdb.connect(), sql) == sql


@pytest.mark.parametrize("sql", ["DROP TABLE t", "DELETE FROM t", "SELECT 1; DROP TABLE t",
                                 "CREATE TABLE t AS SELECT 1", ""])
def test_changing_data_is_refused(sql):
    with pytest.raises(ValueError):
        require_select(duckdb.connect(), sql)
