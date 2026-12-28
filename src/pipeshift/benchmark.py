"""Benchmark: the same analytical query on PostgreSQL and on the target.

Both sides aggregate exactly the same rows: the first n interactions by original
row id. PostgreSQL keeps the indexes an OLTP system would really have, with none
added to help or hinder this query.

Times are measured at the client. For MotherDuck they therefore include the
network round trip, which dominates on small slices.
"""
import statistics
import time

import pandas as pd
from sqlalchemy import create_engine, text

from pipeshift.config import get_settings
from pipeshift.load import connect_target

SLICES = [100_000, 1_000_000]
REPEATS = 3

POSTGRES_QUERY = text("""
    WITH slice AS (
        SELECT * FROM student_vle ORDER BY id LIMIT :n
    )
    SELECT code_module, code_presentation, id_student,
           AVG(sum_click) AS avg_clicks, COUNT(*) AS n_events
    FROM slice
    GROUP BY code_module, code_presentation, id_student
    ORDER BY avg_clicks DESC
""")

TARGET_QUERY = """
    WITH slice AS (
        SELECT * FROM fact_vle_interaction ORDER BY source_id LIMIT ?
    )
    SELECT student_key, course_key,
           AVG(sum_click) AS avg_clicks, COUNT(*) AS n_events
    FROM slice
    GROUP BY student_key, course_key
    ORDER BY avg_clicks DESC
"""


def _time(run_query, repeats: int) -> list[float]:
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        run_query()
        times.append(time.perf_counter() - t0)
    return times


def run_benchmark(repeats: int = REPEATS, progress=print) -> pd.DataFrame:
    settings = get_settings()
    engine = create_engine(settings.sqlalchemy_url)
    rows = []
    try:
        with engine.connect() as pg, connect_target() as target:
            total = pg.execute(text("SELECT count(*) FROM student_vle")).scalar()
            # The largest slice is always the whole table, whatever its size.
            for n in [s for s in SLICES if s < total] + [total]:
                runs = {
                    "PostgreSQL": lambda n=n: pg.execute(POSTGRES_QUERY, {"n": n}).fetchall(),
                    settings.target_label: lambda n=n: target.execute(TARGET_QUERY, [n]).fetchall(),
                }
                for name, run_query in runs.items():
                    times = _time(run_query, repeats)
                    progress(f"{name:<15} {n:>12,} rows: median {statistics.median(times):.3f}s "
                             f"over {repeats} runs")
                    rows += [{"engine": name, "rows": n, "seconds": t} for t in times]
    finally:
        engine.dispose()
    return pd.DataFrame(rows)


def summarise(results: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Median seconds for each engine and slice, and the main finding in words."""
    summary = results.pivot_table(index="rows", columns="engine", values="seconds", aggfunc="median")
    largest = summary.iloc[-1].sort_values()
    ratio = largest.iloc[1] / largest.iloc[0]
    if ratio < 1.1:
        return summary, f"Both engines take about the same time on {summary.index[-1]:,} rows"
    times = f"{ratio:.1f}".removesuffix(".0")
    return summary, f"{largest.index[0]} is {times} times faster on {summary.index[-1]:,} rows"


if __name__ == "__main__":
    run_benchmark()
