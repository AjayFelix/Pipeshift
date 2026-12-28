"""Extract phase: PostgreSQL (OLTP) -> Parquet staging files.

Small tables are read in one query. student_vle (about 10.6M rows) is read in
batches by keyset pagination on its primary key, one Parquet file per batch, so
the process never holds the whole table in memory.

All reads share one REPEATABLE READ transaction. Every table is therefore staged
as of the same moment, even if the source changes during the extract.
"""
import shutil
import time

import pandas as pd
from sqlalchemy import create_engine, text

from pipeshift.config import BATCH_SIZE, get_settings

SMALL_TABLES = [
    "courses",
    "assessments",
    "vle",
    "student_info",
    "student_registration",
    "student_assessment",
]

STUDENT_VLE_QUERY = text(
    "SELECT id, code_module, code_presentation, id_student, id_site, date, sum_click "
    "FROM student_vle WHERE id > :last_id ORDER BY id LIMIT :batch_size"
)


def _read(conn, query, params=None) -> pd.DataFrame:
    # pandas' default types turn an integer column with NULLs into floats.
    # Nullable types keep integers as integers.
    return pd.read_sql(query, conn, params=params, dtype_backend="numpy_nullable")


def _fresh_dir(path):
    # Files left by an earlier, larger extract would be read as current data.
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def extract_small_table(conn, table: str, staging_dir) -> int:
    df = _read(conn, text(f"SELECT * FROM {table}"))
    df.to_parquet(_fresh_dir(staging_dir / table) / "part-0000.parquet", index=False)
    return len(df)


def extract_student_vle(conn, staging_dir, batch_size: int = BATCH_SIZE, progress=print) -> int:
    out_dir = _fresh_dir(staging_dir / "student_vle")
    last_id = part = total = 0
    while True:
        df = _read(conn, STUDENT_VLE_QUERY, {"last_id": last_id, "batch_size": batch_size})
        # An empty first batch is still written, so an empty source stays readable.
        if df.empty and part:
            break
        df.to_parquet(out_dir / f"part-{part:04d}.parquet", index=False)
        if df.empty:
            break
        last_id = int(df["id"].iloc[-1])
        total += len(df)
        part += 1
        progress(f"student_vle: batch {part} ({total:,} rows so far)")
    return total


def run_extract(progress=print, batch_size: int = BATCH_SIZE) -> dict:
    settings = get_settings()
    engine = create_engine(settings.sqlalchemy_url)
    counts = {}
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            for table in SMALL_TABLES:
                counts[table] = extract_small_table(conn, table, settings.staging_dir)
                progress(f"extracted {table}: {counts[table]:,} rows")
            t0 = time.perf_counter()
            counts["student_vle"] = extract_student_vle(conn, settings.staging_dir, batch_size, progress)
            progress(f"extracted student_vle: {counts['student_vle']:,} rows "
                     f"in {time.perf_counter() - t0:.1f}s")
    finally:
        engine.dispose()
    return counts
