"""Reconcile phase: prove that the target holds what the source holds.

Every check asks PostgreSQL and the target the same question and compares the
answers. The staging files are not used, so a fault in any phase shows up here.

Matching row counts are not enough. Rows can be joined to the wrong course, or a
blank can turn into zero, without changing a single count. So the checks also
compare totals, blanks and per-course totals, then look for broken or repeated
keys in the star schema.
"""
from dataclasses import dataclass

import pandas as pd
from sqlalchemy import create_engine, text

from pipeshift.config import get_settings
from pipeshift.load import connect_target

# (check, PostgreSQL query, target query). Each query returns one value.
COMPARISONS = [
    ("Rows: courses", "SELECT count(*) FROM courses", "SELECT count(*) FROM dim_course"),
    ("Rows: enrolments", "SELECT count(*) FROM student_info", "SELECT count(*) FROM dim_student"),
    ("Rows: assessments", "SELECT count(*) FROM assessments", "SELECT count(*) FROM dim_assessment"),
    ("Rows: submissions", "SELECT count(*) FROM student_assessment",
     "SELECT count(*) FROM fact_assessment_submission"),
    ("Rows: interactions", "SELECT count(*) FROM student_vle",
     "SELECT count(DISTINCT source_id) FROM fact_vle_interaction"),
    ("Total: clicks", "SELECT coalesce(sum(sum_click), 0) FROM student_vle",
     "SELECT coalesce(sum(sum_click), 0) FROM fact_vle_interaction"),
    ("Total: scores", "SELECT coalesce(sum(score), 0) FROM student_assessment",
     "SELECT coalesce(sum(score), 0) FROM fact_assessment_submission"),
    ("Total: assessment weights", "SELECT coalesce(sum(weight), 0) FROM assessments",
     "SELECT coalesce(sum(weight), 0) FROM dim_assessment"),
    ("Blanks: scores", "SELECT count(*) FROM student_assessment WHERE score IS NULL",
     "SELECT count(*) FROM fact_assessment_submission WHERE score IS NULL"),
    ("Blanks: assessment dates", "SELECT count(*) FROM assessments WHERE date IS NULL",
     "SELECT count(*) FROM dim_assessment WHERE date IS NULL"),
    ("Blanks: unregistration dates",
     "SELECT count(*) FROM student_info LEFT JOIN student_registration "
     "USING (code_module, code_presentation, id_student) WHERE date_unregistration IS NULL",
     "SELECT count(*) FROM dim_student WHERE date_unregistration IS NULL"),
]

# (check, PostgreSQL query, target query). Each query returns (group, value) rows.
GROUPED_COMPARISONS = [
    ("Clicks per course",
     "SELECT code_module || ' ' || code_presentation, sum(sum_click) FROM student_vle GROUP BY 1",
     "SELECT code_module || ' ' || code_presentation, sum(sum_click) "
     "FROM fact_vle_interaction JOIN dim_course USING (course_key) GROUP BY 1"),
    ("Scores per course",
     "SELECT code_module || ' ' || code_presentation, coalesce(sum(score), 0) "
     "FROM student_assessment JOIN assessments USING (id_assessment) GROUP BY 1",
     "SELECT code_module || ' ' || code_presentation, coalesce(sum(score), 0) "
     "FROM fact_assessment_submission JOIN dim_student USING (student_key) GROUP BY 1"),
]

# (check, target query). Each query counts faults, so the expected answer is 0.
INTEGRITY = [
    ("Repeated keys: dim_course", "SELECT count(*) - count(DISTINCT course_key) FROM dim_course"),
    ("Repeated keys: dim_student", "SELECT count(*) - count(DISTINCT student_key) FROM dim_student"),
    ("Repeated keys: dim_assessment",
     "SELECT count(*) - count(DISTINCT assessment_key) FROM dim_assessment"),
    ("Repeated rows: interactions",
     "SELECT count(*) - count(DISTINCT source_id) FROM fact_vle_interaction"),
    ("Broken links: interactions",
     "SELECT count(*) FROM fact_vle_interaction f "
     "LEFT JOIN dim_student s USING (student_key) LEFT JOIN dim_course c USING (course_key) "
     "WHERE s.id_student IS NULL OR c.code_module IS NULL"),
    ("Broken links: submissions",
     "SELECT count(*) FROM fact_assessment_submission f "
     "LEFT JOIN dim_student s USING (student_key) LEFT JOIN dim_assessment a USING (assessment_key) "
     "WHERE s.id_student IS NULL OR a.id_assessment IS NULL"),
]


@dataclass(frozen=True)
class Check:
    name: str
    source: str
    target: str
    passed: bool


def _show(value) -> str:
    return f"{float(value):,.2f}".removesuffix(".00")


def _compare_groups(name: str, source: dict, target: dict) -> Check:
    differing = sorted(g for g in source.keys() | target.keys() if source.get(g) != target.get(g))
    if not differing:
        return Check(name, f"{len(source)} courses", f"{len(target)} courses", True)
    return Check(name, f"{len(source)} courses", "differs: " + ", ".join(differing), False)


def run_reconcile(progress=print) -> list[Check]:
    engine = create_engine(get_settings().sqlalchemy_url)
    checks = []
    try:
        with engine.connect() as pg, connect_target() as target:
            for name, source_sql, target_sql in COMPARISONS:
                expected = pg.execute(text(source_sql)).scalar()
                actual = target.execute(target_sql).fetchone()[0]
                checks.append(Check(name, _show(expected), _show(actual), expected == actual))
            for name, source_sql, target_sql in GROUPED_COMPARISONS:
                expected = dict(tuple(row) for row in pg.execute(text(source_sql)))
                actual = dict(target.execute(target_sql).fetchall())
                checks.append(_compare_groups(name, expected, actual))
            for name, target_sql in INTEGRITY:
                faults = target.execute(target_sql).fetchone()[0]
                checks.append(Check(name, "0", _show(faults), faults == 0))
    finally:
        engine.dispose()

    width = max(len(c.name) for c in checks)
    for c in checks:
        progress(f"{'PASS' if c.passed else 'FAIL'}  {c.name:<{width}}  source {c.source:>14}  "
                 f"target {c.target:>14}")
    failed = sum(not c.passed for c in checks)
    progress(f"reconciliation: {len(checks) - failed} of {len(checks)} checks passed")
    return checks


def as_table(checks: list[Check]) -> pd.DataFrame:
    return pd.DataFrame(
        [{"Result": "Pass" if c.passed else "Fail", "Check": c.name,
          "Source": c.source, "Target": c.target} for c in checks]
    )
