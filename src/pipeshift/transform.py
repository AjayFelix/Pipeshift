"""Transform phase: staged Parquet (source-shaped) -> star-schema Parquet.

Runs in an in-memory DuckDB, so it needs neither the source nor the target.

Every column is cast to its target type. That makes the target schema a decision
written down here, instead of whatever types the staging files happened to have.

Dimensions get integer surrogate keys. dim_student has one row per student per
course, because results and registration dates belong to an enrolment and not to
a person. vle holds only an activity type per site, so it is folded into
fact_vle_interaction instead of becoming a fourth dimension.
"""
import time

import duckdb

from pipeshift.config import get_settings

STAR_TABLES = {
    "dim_course": """
        SELECT
            CAST(row_number() OVER (ORDER BY code_module, code_presentation) AS INTEGER) AS course_key,
            code_module, code_presentation,
            CAST(module_presentation_length AS INTEGER) AS module_presentation_length
        FROM courses
    """,
    "dim_student": """
        SELECT
            CAST(row_number() OVER (ORDER BY si.code_module, si.code_presentation, si.id_student)
                 AS INTEGER) AS student_key,
            CAST(si.id_student AS INTEGER) AS id_student,
            si.code_module, si.code_presentation,
            si.gender, si.region, si.highest_education, si.imd_band, si.age_band,
            CAST(si.num_of_prev_attempts AS INTEGER) AS num_of_prev_attempts,
            CAST(si.studied_credits AS INTEGER) AS studied_credits,
            si.disability, si.final_result,
            CAST(sr.date_registration AS INTEGER) AS date_registration,
            CAST(sr.date_unregistration AS INTEGER) AS date_unregistration
        FROM student_info si
        LEFT JOIN student_registration sr USING (code_module, code_presentation, id_student)
    """,
    "dim_assessment": """
        SELECT
            CAST(row_number() OVER (ORDER BY id_assessment) AS INTEGER) AS assessment_key,
            CAST(id_assessment AS INTEGER) AS id_assessment,
            code_module, code_presentation, assessment_type,
            CAST(date AS INTEGER) AS date,
            CAST(weight AS DECIMAL(6, 2)) AS weight
        FROM assessments
    """,
    "fact_assessment_submission": """
        SELECT
            ds.student_key, da.assessment_key,
            CAST(sa.date_submitted AS INTEGER) AS date_submitted,
            CAST(sa.is_banked AS BOOLEAN) AS is_banked,
            CAST(sa.score AS DECIMAL(6, 2)) AS score
        FROM student_assessment sa
        JOIN dim_assessment da ON da.id_assessment = sa.id_assessment
        JOIN dim_student ds
            ON ds.id_student = sa.id_student
           AND ds.code_module = da.code_module
           AND ds.code_presentation = da.code_presentation
    """,
    "fact_vle_interaction": """
        SELECT
            CAST(sv.id AS BIGINT) AS source_id,
            ds.student_key, dc.course_key,
            CAST(sv.id_site AS INTEGER) AS id_site,
            v.activity_type,
            CAST(sv.date AS INTEGER) AS date,
            CAST(sv.sum_click AS INTEGER) AS sum_click
        FROM student_vle sv
        JOIN dim_course dc USING (code_module, code_presentation)
        JOIN dim_student ds USING (code_module, code_presentation, id_student)
        LEFT JOIN vle v ON v.id_site = sv.id_site
    """,
}

STAGED_TABLES = [
    "courses", "assessments", "vle", "student_info",
    "student_registration", "student_assessment", "student_vle",
]


def run_transform(progress=print) -> dict:
    settings = get_settings()
    settings.star_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    t0 = time.perf_counter()

    with duckdb.connect() as con:
        for table in STAGED_TABLES:
            if not any((settings.staging_dir / table).glob("part-*.parquet")):
                raise FileNotFoundError(f"no staged files for {table}: run the extract phase first")
            pattern = settings.staging_dir / table / "part-*.parquet"
            con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{pattern}')")

        for table, select in STAR_TABLES.items():
            con.execute(f"CREATE TABLE {table} AS {select}")
            con.execute(f"COPY {table} TO '{settings.star_dir / table}.parquet' (FORMAT parquet)")
            counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            progress(f"transformed {table}: {counts[table]:,} rows")

    progress(f"transform finished in {time.perf_counter() - t0:.1f}s")
    return counts
