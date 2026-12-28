"""End-to-end tests: PostgreSQL -> Parquet -> star schema -> DuckDB."""
import psycopg2
import pytest
from conftest import CLICKS

from pipeshift.config import get_settings
from pipeshift.extract import run_extract
from pipeshift.load import connect_target
from pipeshift.pipeline import main
from pipeshift.reconcile import Reconciliation, run_reconcile


def failed_checks():
    return {c.label for c in run_reconcile().failed}


def test_every_check_passes_after_a_clean_migration(migrated):
    assert failed_checks() == set()


def test_extract_reads_every_batch(migrated):
    parts = list((get_settings().staging_dir / "student_vle").glob("part-*.parquet"))
    assert len(parts) == 4  # 5,000 rows in batches of 1,500
    with connect_target() as con:
        assert con.execute("SELECT count(*) FROM fact_vle_interaction").fetchone()[0] == CLICKS


def test_a_smaller_extract_leaves_no_stale_files(migrated):
    run_extract()
    assert len(list((get_settings().staging_dir / "student_vle").glob("part-*.parquet"))) == 1


@pytest.mark.parametrize(("table", "column", "expected"), [
    ("dim_student", "date_registration", "INTEGER"),
    ("dim_student", "date_unregistration", "INTEGER"),
    ("dim_assessment", "date", "INTEGER"),
    ("dim_assessment", "weight", "DECIMAL(6,2)"),
    ("fact_assessment_submission", "score", "DECIMAL(6,2)"),
])
def test_columns_with_blanks_keep_their_type(migrated, table, column, expected):
    with connect_target() as con:
        types = {row[0]: row[1] for row in con.execute(f"DESCRIBE {table}").fetchall()}
        blanks = con.execute(f"SELECT count(*) FROM {table} WHERE {column} IS NULL").fetchone()[0]
    assert types[column] == expected
    assert blanks > 0 or column == "weight"


# Each fault is one that a real migration can introduce.
@pytest.mark.parametrize(("fault", "caught_by"), [
    ("DELETE FROM fact_vle_interaction WHERE source_id = 1", "Rows: interactions"),
    ("INSERT INTO fact_vle_interaction SELECT * FROM fact_vle_interaction WHERE source_id = 1",
     "Keys: repeated interactions"),
    ("UPDATE fact_vle_interaction SET sum_click = sum_click + 1 WHERE source_id = 1", "Totals: clicks"),
    ("UPDATE fact_assessment_submission SET score = 0 WHERE score IS NULL", "Blanks: scores"),
    ("UPDATE fact_vle_interaction SET student_key = -1 WHERE source_id = 1",
     "Keys: interactions with a broken link"),
])
def test_reconciliation_catches(migrated, fault, caught_by):
    with connect_target() as con:
        con.execute(fault)
    assert caught_by in failed_checks()


def test_rows_on_the_wrong_course_are_caught_when_counts_and_totals_match(migrated):
    with connect_target() as con:
        con.execute("UPDATE fact_vle_interaction SET course_key = course_key % 6 + 1 WHERE source_id = 1")
    assert failed_checks() == {"Per course: clicks"}


def test_command_line_reports_a_failed_reconciliation(migrated):
    assert main(["reconcile"]) == 0
    with connect_target() as con:
        con.execute("DELETE FROM fact_vle_interaction WHERE source_id = 1")
    assert main(["reconcile"]) == 1


def test_command_line_explains_an_unreachable_source(source, monkeypatch, capsys):
    monkeypatch.setenv("POSTGRES_DSN", "postgresql://localhost:1/none")
    assert main(["extract"]) == 2
    assert "pipeshift:" in capsys.readouterr().err


def test_a_row_the_star_schema_cannot_hold_is_reported(migrated):
    """An interaction for a student with no enrolment is dropped by the join, so it must be flagged."""
    conn = psycopg2.connect(migrated)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO student_vle (code_module, code_presentation, id_student, id_site, "
                        "date, sum_click) VALUES ('AAA', '2013J', 999999, 500000, 1, 5) RETURNING id")
            new_id = cur.fetchone()[0]
        assert main(["run"]) == 1
    finally:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM student_vle WHERE id = %s", (new_id,))
        conn.close()


def test_the_latest_result_is_recorded_without_credentials(migrated):
    with connect_target() as con:
        con.execute("DELETE FROM fact_vle_interaction WHERE source_id = 1")
    result = run_reconcile()
    path = get_settings().reconciliation_path
    saved = Reconciliation.load(path)
    assert saved.checks == result.checks
    assert saved.source.endswith("/pipeshift_test")
    assert "@" not in saved.source
    assert {c.label: c.difference for c in saved.failed}["Rows: interactions"] == "1 fewer"


def test_no_record_before_the_first_check(tmp_path):
    assert Reconciliation.load(tmp_path / "none.json") is None
