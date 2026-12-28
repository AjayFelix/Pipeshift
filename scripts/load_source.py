"""Fill PostgreSQL with the source data (OULAD CSV files, or the sample).

This stands in for the live OLTP system, so it is not part of the pipeline,
which only ever reads from PostgreSQL. It drops and recreates the source tables.
"""
import argparse
import csv
import io
import sys
import time
from pathlib import Path

import psycopg2

from pipeshift.config import get_settings

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "scripts" / "schema.sql"

# (CSV file, table, columns in CSV order)
TABLES = [
    ("courses.csv", "courses", ["code_module", "code_presentation", "module_presentation_length"]),
    ("assessments.csv", "assessments",
     ["code_module", "code_presentation", "id_assessment", "assessment_type", "date", "weight"]),
    ("vle.csv", "vle",
     ["id_site", "code_module", "code_presentation", "activity_type", "week_from", "week_to"]),
    ("studentInfo.csv", "student_info",
     ["code_module", "code_presentation", "id_student", "gender", "region", "highest_education",
      "imd_band", "age_band", "num_of_prev_attempts", "studied_credits", "disability", "final_result"]),
    ("studentRegistration.csv", "student_registration",
     ["code_module", "code_presentation", "id_student", "date_registration", "date_unregistration"]),
    ("studentAssessment.csv", "student_assessment",
     ["id_assessment", "id_student", "date_submitted", "is_banked", "score"]),
    # The surrogate id is not in the CSV; PostgreSQL generates it.
    ("studentVle.csv", "student_vle",
     ["code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"]),
]

# Built after the bulk load, because maintaining them row by row is much slower.
STUDENT_VLE_INDEXES = {
    "idx_student_vle_student": "id_student",
    "idx_student_vle_site": "id_site",
    "idx_student_vle_course": "code_module, code_presentation",
    "idx_student_vle_date": "date",
}


class CleanedCsv(io.TextIOBase):
    """File-like view of an OULAD CSV with its '?' missing-value marker blanked.

    COPY recognises NULL only in unquoted fields, and OULAD quotes every field, so
    '?' has to be removed before COPY sees it. Rows are cleaned as COPY asks for
    them, which keeps memory flat for the 450 MB student_vle file.
    """

    def __init__(self, lines):
        self._rows = csv.reader(lines)
        next(self._rows)  # header
        self._pending = ""

    def readable(self):
        return True

    def read(self, size=-1):
        out = io.StringIO()
        out.write(self._pending)
        writer = csv.writer(out)
        while size < 0 or out.tell() < size:
            row = next(self._rows, None)
            if row is None:
                break
            writer.writerow("" if value == "?" else value for value in row)
        data = out.getvalue()
        if size < 0:
            size = len(data)
        self._pending = data[size:]
        return data[:size]


def load_source(data_dir: Path, progress=print) -> None:
    missing = [name for name, _, _ in TABLES if not (data_dir / name).exists()]
    if missing:
        raise FileNotFoundError(f"{data_dir} is missing {', '.join(missing)}")

    conn = psycopg2.connect(get_settings().postgres_dsn)
    try:
        # One transaction: a failed load leaves the previous source data in place.
        with conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL.read_text())
            for name, table, columns in TABLES:
                t0 = time.perf_counter()
                with open(data_dir / name, encoding="utf-8", newline="") as f:
                    cur.copy_expert(f"COPY {table} ({', '.join(columns)}) FROM STDIN "
                                    "WITH (FORMAT csv, NULL '')", CleanedCsv(f))
                progress(f"{table}: loaded {cur.rowcount:,} rows in {time.perf_counter() - t0:.1f}s")
            for index, columns in STUDENT_VLE_INDEXES.items():
                cur.execute(f"CREATE INDEX {index} ON student_vle ({columns})")
        with conn, conn.cursor() as cur:
            cur.execute("ANALYZE")
    finally:
        conn.close()
    progress("source ready")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sample", action="store_true",
                        help="load the files from make_sample.py instead of the real dataset")
    args = parser.parse_args()
    try:
        load_source(ROOT / "data" / "raw" / ("sample" if args.sample else "oulad"))
    except (FileNotFoundError, psycopg2.OperationalError) as error:
        sys.exit(f"load_source: {error}")
