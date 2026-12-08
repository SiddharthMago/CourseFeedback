"""Generate reproducible, explicitly synthetic data; never uses student records."""

import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feedback_pipeline.schema import COMMENT_FIELDS, METADATA, QUESTIONS, OUTCOME


def main():
    directory = Path(__file__).resolve().parent
    fields = list(METADATA) + [f"co_{i:02}" for i in range(1, 7)] + [q.id for q in QUESTIONS] + list(COMMENT_FIELDS)
    with (directory / "template.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(fields)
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
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    print("Generated examples/template.csv and examples/synthetic_feedback.csv (synthetic data only).")


if __name__ == "__main__":
    main()
