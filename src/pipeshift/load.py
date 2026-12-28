"""Load phase: star-schema Parquet -> DuckDB file or MotherDuck."""
import os
import time

import duckdb

from pipeshift.config import get_settings
from pipeshift.transform import STAR_TABLES


def connect_target():
    """Open the configured target: a local DuckDB file, or a MotherDuck database."""
    settings = get_settings()
    if settings.target == "duckdb":
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        return duckdb.connect(str(settings.duckdb_path))
    os.environ["motherduck_token"] = settings.motherduck_token
    con = duckdb.connect("md:")
    con.execute(f'CREATE DATABASE IF NOT EXISTS "{settings.motherduck_db}"')
    con.execute(f'USE "{settings.motherduck_db}"')
    return con


def run_load(progress=print) -> dict:
    settings = get_settings()
    paths = {table: settings.star_dir / f"{table}.parquet" for table in STAR_TABLES}
    # Check every file first, so a missing one cannot leave the target half replaced.
    missing = [table for table, path in paths.items() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"missing star-schema files for {missing}: run the transform phase first")

    counts = {}
    t0 = time.perf_counter()
    with connect_target() as con:
        for table, path in paths.items():
            t1 = time.perf_counter()
            con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM read_parquet('{path}')")
            counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            progress(f"loaded {table} into {settings.target_label}: {counts[table]:,} rows "
                     f"in {time.perf_counter() - t1:.1f}s")
    progress(f"load finished in {time.perf_counter() - t0:.1f}s")
    return counts
