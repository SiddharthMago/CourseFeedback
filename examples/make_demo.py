"""Generate reproducible, explicitly synthetic data; never uses student records."""

import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feedback_pipeline.schema import COMMENT_FIELDS, METADATA, QUESTIONS, OUTCOME
from feedback_pipeline.mapping import TEACHING_TEXT, OVERALL_TEXT, COMMENT_TEXT, DISTRIBUTED_SYSTEMS_OUTCOMES


def main():
    directory = Path(__file__).resolve().parent
    fields = list(METADATA) + [f"co_{i:02}" for i in range(1, 7)] + [q.id for q in QUESTIONS] + list(COMMENT_FIELDS)
    with (directory / "template.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle, lineterminator="\n").writerow(fields)
    records = []
    for code, name in [("CS3.401", "Distributed Systems"), ("CS0.101", "Computer Programming")]:
        for i in range(10):
            row = dict.fromkeys(fields, "")
            row.update(response_id=f"SYNTHETIC-{code}-{i + 1:02}", course_code=code,
                       course_name=name, semester="Monsoon 2026 (SYNTHETIC)", section="A",
                       instructor="Example instructor", year="4" if code == "CS3.401" else "1",
                       program="B.Tech", course_category="Elective" if code == "CS3.401" else "Core",
                       initial_interest="High", enrollment="20")
            for q in QUESTIONS:
                row[q.id] = ("Good" if q.scale == "rating" else "Agree") if i < 8 else ("Average" if q.scale == "rating" else "Neutral")
            if code == "CS3.401":
                row["teaching_q15"] = "Disagree" if i < 6 else "Agree"
                row["teaching_q18"] = "Disagree" if i < 7 else "Agree"
                for co in range(1, 7):
                    row[f"co_{co:02}"] = OUTCOME[1] if i < 7 else OUTCOME[2]
                if i < 2:
                    row["comment_challenges"] = "SYNTHETIC COMMENT: project deadlines were close together."
            else:
                row["teaching_q06"] = "Agree" if i < 5 else "Disagree"
                row["teaching_q15"] = "Neutral"
                row["overall_q04"] = "Not Applicable"
                if i < 2:
                    row["comment_suggestions"] = "SYNTHETIC COMMENT: more debugging practice would help."
            records.append(row)
    # Confirmed duplicate: same ID and identical record in the same offering.
    records.append(records[0].copy())
    with (directory / "synthetic_feedback.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    # Also exercise the official question text, not only canonical internal headers.
    rename = {f"teaching_q{i:02}": text for i, text in enumerate(TEACHING_TEXT, 1)}
    rename.update({f"overall_q{i:02}": text for i, text in enumerate(OVERALL_TEXT, 1)})
    rename.update({f"co_{i:02}": text for i, text in enumerate(DISTRIBUTED_SYSTEMS_OUTCOMES, 1)})
    rename.update({dest: text for text, dest in COMMENT_TEXT.items()})
    rename.update(course_code="Course Code", course_name="Course Name", semester="Semester", response_id="Anonymous response ID")
    with (directory / "official_form_synthetic.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[rename.get(f, f) for f in fields], lineterminator="\n")
        writer.writeheader()
        writer.writerows({rename.get(f, f): value for f, value in row.items()} for row in records if row["course_code"] == "CS3.401")
    varied = [
        "The labs were useful, but the workload was excessive. Please share slides earlier.",
        "The workload was manageable. More debugging practice would help.",
        "The workload was excessive. The labs were useful.",
        "No major feedback.",
        "The grading was inconsistent across TAs.",
        "The project deadlines were clustered in the last month.",
        "More guest lectures would help.",
        "The pace was not too fast, but the explanations were unclear.",
    ]
    varied_fields = ["response_id", "course_code", "course_name", "semester", "enrollment", "overall_q02", "teaching_q15", "comment_challenges"]
    with (directory / "multitheme_synthetic.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=varied_fields, lineterminator="\n")
        writer.writeheader()
        for i, text in enumerate(varied, 1):
            writer.writerow(dict(response_id=f"SYNTHETIC-MIXED-{i}", course_code="CS-DEMO",
                course_name="Synthetic multi-theme course", semester="Monsoon 2026 (SYNTHETIC)", enrollment=16,
                overall_q02="Good", teaching_q15="Agree" if i <= 5 else "Disagree", comment_challenges=text))
    print("Generated canonical, official-form and multi-theme examples plus an empty CSV template (synthetic data only).")


if __name__ == "__main__":
    main()
