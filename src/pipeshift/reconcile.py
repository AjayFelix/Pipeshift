"""Reconcile phase: prove that the target holds what the source holds.

Every check asks PostgreSQL and the target the same question and compares the
answers. The staging files are not used, so a fault in any phase shows up here.

Matching row counts are not enough. Rows can be joined to the wrong course, or a
blank can turn into zero, without changing a single count. So the checks also
compare totals, blanks and per-course totals, then look for broken or repeated
keys in the star schema.

The latest result is saved next to the data as reconciliation.json, as a record of
what was checked, when, and against which databases.
"""
import json
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import create_engine, make_url, text

from pipeshift.config import get_settings
from pipeshift.load import connect_target

# (group, check, PostgreSQL query, target query). Each query returns one value.
COMPARISONS = [
    ("Rows", "courses", "SELECT count(*) FROM courses", "SELECT count(*) FROM dim_course"),
    ("Rows", "enrolments", "SELECT count(*) FROM student_info", "SELECT count(*) FROM dim_student"),
    ("Rows", "assessments", "SELECT count(*) FROM assessments", "SELECT count(*) FROM dim_assessment"),
    ("Rows", "submissions", "SELECT count(*) FROM student_assessment",
     "SELECT count(*) FROM fact_assessment_submission"),
    ("Rows", "interactions", "SELECT count(*) FROM student_vle",
     "SELECT count(DISTINCT source_id) FROM fact_vle_interaction"),
    ("Totals", "clicks", "SELECT coalesce(sum(sum_click), 0) FROM student_vle",
     "SELECT coalesce(sum(sum_click), 0) FROM fact_vle_interaction"),
    ("Totals", "scores", "SELECT coalesce(sum(score), 0) FROM student_assessment",
     "SELECT coalesce(sum(score), 0) FROM fact_assessment_submission"),
    ("Totals", "assessment weights", "SELECT coalesce(sum(weight), 0) FROM assessments",
     "SELECT coalesce(sum(weight), 0) FROM dim_assessment"),
    ("Blanks", "scores", "SELECT count(*) FROM student_assessment WHERE score IS NULL",
     "SELECT count(*) FROM fact_assessment_submission WHERE score IS NULL"),
    ("Blanks", "assessment dates", "SELECT count(*) FROM assessments WHERE date IS NULL",
     "SELECT count(*) FROM dim_assessment WHERE date IS NULL"),
    ("Blanks", "unregistration dates",
     "SELECT count(*) FROM student_info LEFT JOIN student_registration "
     "USING (code_module, code_presentation, id_student) WHERE date_unregistration IS NULL",
     "SELECT count(*) FROM dim_student WHERE date_unregistration IS NULL"),
]

# (check, PostgreSQL query, target query). Each query returns (course, value) rows.
GROUPED_COMPARISONS = [
    ("clicks",
     "SELECT code_module || ' ' || code_presentation, sum(sum_click) FROM student_vle GROUP BY 1",
     "SELECT code_module || ' ' || code_presentation, sum(sum_click) "
     "FROM fact_vle_interaction JOIN dim_course USING (course_key) GROUP BY 1"),
    ("scores",
     "SELECT code_module || ' ' || code_presentation, coalesce(sum(score), 0) "
     "FROM student_assessment JOIN assessments USING (id_assessment) GROUP BY 1",
     "SELECT code_module || ' ' || code_presentation, coalesce(sum(score), 0) "
     "FROM fact_assessment_submission JOIN dim_student USING (student_key) GROUP BY 1"),
]

# (check, target query). Each query counts faults, so the expected answer is 0.
INTEGRITY = [
    ("repeated keys in dim_course", "SELECT count(*) - count(DISTINCT course_key) FROM dim_course"),
    ("repeated keys in dim_student", "SELECT count(*) - count(DISTINCT student_key) FROM dim_student"),
    ("repeated keys in dim_assessment",
     "SELECT count(*) - count(DISTINCT assessment_key) FROM dim_assessment"),
    ("repeated interactions",
     "SELECT count(*) - count(DISTINCT source_id) FROM fact_vle_interaction"),
    ("interactions with a broken link",
     "SELECT count(*) FROM fact_vle_interaction f "
     "LEFT JOIN dim_student s USING (student_key) LEFT JOIN dim_course c USING (course_key) "
     "WHERE s.id_student IS NULL OR c.code_module IS NULL"),
    ("submissions with a broken link",
     "SELECT count(*) FROM fact_assessment_submission f "
     "LEFT JOIN dim_student s USING (student_key) LEFT JOIN dim_assessment a USING (assessment_key) "
     "WHERE s.id_student IS NULL OR a.id_assessment IS NULL"),
]


@dataclass(frozen=True)
class Check:
    group: str
    name: str
    source: str  # for the "Keys" group, the expected value: only the target has these keys
    target: str
    passed: bool
    difference: str = ""

    @property
    def label(self) -> str:
        return f"{self.group}: {self.name}"


@dataclass(frozen=True)
class Reconciliation:
    checked_at: datetime
    source: str
    target: str
    checks: list[Check]

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]

    def save(self, path) -> None:
        record = asdict(self) | {"checked_at": self.checked_at.isoformat(timespec="seconds")}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path) -> "Reconciliation | None":
        """The saved result, or None if nothing has been checked yet."""
        if not path.exists():
            return None
        record = json.loads(path.read_text(encoding="utf-8"))
        return cls(datetime.fromisoformat(record["checked_at"]), record["source"], record["target"],
                   [Check(**check) for check in record["checks"]])


def _show(value) -> str:
    return f"{float(value):,.2f}".removesuffix(".00")


def _compare(group: str, name: str, expected, actual) -> Check:
    if expected == actual:
        return Check(group, name, _show(expected), _show(actual), True)
    gap = actual - expected
    difference = f"{_show(abs(gap))} {'more' if gap > 0 else 'fewer'}"
    return Check(group, name, _show(expected), _show(actual), False, difference)


def _compare_courses(name: str, source: dict, target: dict) -> Check:
    differing = sorted(c for c in source.keys() | target.keys() if source.get(c) != target.get(c))
    return Check("Per course", name, f"{len(source)} courses", f"{len(target)} courses", not differing,
                 "differs in " + ", ".join(differing) if differing else "")


def run_reconcile(progress=print) -> Reconciliation:
    settings = get_settings()
    engine = create_engine(settings.sqlalchemy_url)
    checks = []
    try:
        with engine.connect() as pg, connect_target() as target:
            for group, name, source_sql, target_sql in COMPARISONS:
                expected = pg.execute(text(source_sql)).scalar()
                checks.append(_compare(group, name, expected, target.execute(target_sql).fetchone()[0]))
            for name, source_sql, target_sql in GROUPED_COMPARISONS:
                expected = dict(tuple(row) for row in pg.execute(text(source_sql)))
                checks.append(_compare_courses(name, expected, dict(target.execute(target_sql).fetchall())))
            for name, target_sql in INTEGRITY:
                checks.append(_compare("Keys", name, 0, target.execute(target_sql).fetchone()[0]))
    finally:
        engine.dispose()

    # Only the host and database name are recorded, never the user or password.
    url = make_url(settings.sqlalchemy_url)
    result = Reconciliation(datetime.now().astimezone(), f"{url.host or 'localhost'}/{url.database}",
                            settings.target_name, checks)
    result.save(settings.reconciliation_path)

    width = max(len(c.label) for c in checks)
    for c in checks:
        progress(f"{'PASS' if c.passed else 'FAIL'}  {c.label:<{width}}  source {c.source:>12}  "
                 f"target {c.target:>12}  {c.difference}".rstrip())
    progress(f"reconciliation: {len(checks) - len(result.failed)} of {len(checks)} checks passed")
    return result
