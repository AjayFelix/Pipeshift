"""Generate a small, synthetic dataset with the same files and columns as OULAD.

Lets anyone run the whole pipeline in about a minute, without the 44 MB
download. The rows are random and describe no real student, so use the sample
to try the tool and never to report results. Output is the same for a given
seed.
"""
import argparse
import csv
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "data" / "raw" / "sample"

COURSES = [
    (module, presentation, length)
    for module, length in (("AAA", 268), ("BBB", 240), ("CCC", 241))
    for presentation in ("2013J", "2014J")
]
REGIONS = ["Scotland", "Wales", "London Region", "South Region", "Ireland"]
EDUCATION = ["A Level or Equivalent", "Lower Than A Level", "HE Qualification"]
ACTIVITIES = ["homepage", "forumng", "oucontent", "resource", "quiz", "subpage"]
SITES_PER_COURSE = 30


def _write(out_dir: Path, name: str, header: list[str], rows) -> None:
    # OULAD quotes every field and marks missing values with '?'.
    with open(out_dir / name, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)
        writer.writerow(header)
        writer.writerows(rows)


def make_sample(out_dir: Path = SAMPLE_DIR, students: int = 2_000,
                clicks: int = 200_000, seed: int = 7) -> Path:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    def missing(value, chance):
        return "?" if rng.random() < chance else value

    _write(out_dir, "courses.csv",
           ["code_module", "code_presentation", "module_presentation_length"], COURSES)

    assessments, by_course = [], {}
    for module, presentation, length in COURSES:
        ids = []
        for i in range(5):
            is_exam = i == 4
            assessment_id = 1000 + len(assessments)
            # As in OULAD, some exams have no recorded date.
            date = missing(length, 0.5) if is_exam else 20 + i * 50
            assessments.append((module, presentation, assessment_id,
                                "Exam" if is_exam else "TMA", date, 100 if is_exam else 25))
            ids.append(assessment_id)
        by_course[(module, presentation)] = ids
    _write(out_dir, "assessments.csv",
           ["code_module", "code_presentation", "id_assessment", "assessment_type", "date", "weight"],
           assessments)

    sites, sites_by_course = [], {}
    for module, presentation, _ in COURSES:
        ids = [500_000 + len(sites) + i for i in range(SITES_PER_COURSE)]
        sites += [(i, module, presentation, rng.choice(ACTIVITIES), "?", "?") for i in ids]
        sites_by_course[(module, presentation)] = ids
    _write(out_dir, "vle.csv",
           ["id_site", "code_module", "code_presentation", "activity_type", "week_from", "week_to"],
           sites)

    info, registrations, submissions, enrolled = [], [], [], []
    for n in range(students):
        student = 10_000 + n
        # A few students take two courses, so id_student alone is not unique.
        for course in rng.sample(COURSES, 2 if rng.random() < 0.1 else 1):
            key = course[:2]
            withdrew = rng.random() < 0.2
            result = "Withdrawn" if withdrew else rng.choice(["Pass", "Fail", "Distinction"])
            info.append((*key, student, rng.choice("MF"), rng.choice(REGIONS), rng.choice(EDUCATION),
                         missing("20-30%", 0.05), rng.choice(["0-35", "35-55", "55<="]),
                         rng.randint(0, 2), rng.choice([60, 120]), rng.choice("YN"), result))
            registrations.append((*key, student, missing(-rng.randint(1, 150), 0.05),
                                  rng.randint(1, 200) if withdrew else "?"))
            enrolled.append((*key, student))
            submissions += [(a, student, 20 + i * 50 + rng.randint(-5, 5), int(rng.random() < 0.02),
                             missing(rng.randint(0, 100), 0.05))
                            for i, a in enumerate(by_course[key][:4]) if rng.random() < 0.8]
    _write(out_dir, "studentInfo.csv",
           ["code_module", "code_presentation", "id_student", "gender", "region", "highest_education",
            "imd_band", "age_band", "num_of_prev_attempts", "studied_credits", "disability",
            "final_result"], info)
    _write(out_dir, "studentRegistration.csv",
           ["code_module", "code_presentation", "id_student", "date_registration",
            "date_unregistration"], registrations)
    _write(out_dir, "studentAssessment.csv",
           ["id_assessment", "id_student", "date_submitted", "is_banked", "score"], submissions)

    def click_rows():
        for _ in range(clicks):
            module, presentation, student = rng.choice(enrolled)
            yield (module, presentation, student, rng.choice(sites_by_course[(module, presentation)]),
                   rng.randint(-20, 260), rng.randint(1, 30))

    _write(out_dir, "studentVle.csv",
           ["code_module", "code_presentation", "id_student", "id_site", "date", "sum_click"],
           click_rows())
    return out_dir


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--students", type=int, default=2_000)
    parser.add_argument("--clicks", type=int, default=200_000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    print(f"sample written to {make_sample(students=args.students, clicks=args.clicks, seed=args.seed)}")
