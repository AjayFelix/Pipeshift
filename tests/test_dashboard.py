"""The dashboard, run without a browser, and the ledger it draws."""
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from pipeshift.benchmark import summarise
from pipeshift.config import get_settings
from pipeshift.ledger import headline, ledger_html
from pipeshift.load import connect_target
from pipeshift.reconcile import Check, Reconciliation

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def result(*checks):
    checked_at = datetime(2026, 12, 5, 9, 30)
    return Reconciliation(checked_at, "localhost/pipeshift", "pipeshift.duckdb", list(checks))


def test_headline_before_the_first_run():
    assert headline(None)[0] == "Nothing has been migrated yet"


def test_headline_counts_the_differences():
    title, detail = headline(result(Check("Rows", "courses", "6", "6", True),
                                    Check("Rows", "enrolments", "9", "8", False, "1 fewer")))
    assert title == "Source and target differ"
    assert detail == "1 of 2 checks failed on 5 December 2026 at 09:30."


def test_a_difference_is_marked_with_more_than_color():
    html = ledger_html(result(Check("Rows", "enrolments", "9", "8", False, "1 fewer")), "DuckDB")
    assert "≠" in html
    assert 'aria-label="does not match"' in html
    assert "1 fewer" in html


def test_ledger_escapes_database_names():
    unsafe = Reconciliation(datetime.now(), "<script>", "t", [Check("Rows", "courses", "6", "6", True)])
    assert "<script>" not in ledger_html(unsafe, "DuckDB")


def test_benchmark_finding_names_the_faster_engine():
    runs = pd.DataFrame([("PostgreSQL", 100, 0.1), ("MotherDuck", 100, 0.4),
                         ("PostgreSQL", 1000, 2.0), ("MotherDuck", 1000, 1.0)],
                        columns=["engine", "rows", "seconds"])
    assert summarise(runs)[1] == "MotherDuck is 2 times faster on 1,000 rows"


@pytest.fixture
def app(source):
    get_settings().reconciliation_path.unlink(missing_ok=True)
    return AppTest.from_file(APP, default_timeout=60).run()


def click(app, label):
    return next(b for b in app.button if b.label == label).click().run()


def test_migrating_from_the_dashboard(app):
    assert not app.exception
    assert app.title[0].value == "Nothing has been migrated yet"
    click(app, "Run migration")
    assert not app.exception
    assert app.title[0].value == "Source and target match"


def test_the_dashboard_reports_damage(app):
    click(app, "Run migration")
    with connect_target() as con:
        con.execute("DELETE FROM fact_vle_interaction WHERE source_id = 1")
    click(app, "Check again")
    assert app.title[0].value == "Source and target differ"


def test_an_unreachable_source_is_explained(app, monkeypatch):
    click(app, "Run migration")  # an earlier success must not stay on screen
    monkeypatch.setenv("POSTGRES_DSN", "postgresql://localhost:1/none")
    click(app, "Run migration")
    assert "PostgreSQL did not accept the connection" in app.error[0].value
    assert app.title[0].value == "The migration did not finish"
