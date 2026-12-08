import csv
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from feedback_pipeline.analyze import analyze
from feedback_pipeline.cli import main, safe_cell, write_reports
from feedback_pipeline.ingest import read_input
from feedback_pipeline.schema import parse_answer


def rows(answers, field="teaching_q15", **metadata):
    return [dict(course_code="CS3.401", semester="Monsoon 2026", response_id=str(i),
                 **{field: answer}, **metadata) for i, answer in enumerate(answers, 1)]


def run(records, **kwargs):
    headers = list(dict.fromkeys(key for row in records for key in row))
    return analyze(headers, records, **kwargs)


class AnalysisTests(unittest.TestCase):
    def test_denominator_excludes_na_and_missing_but_includes_neutral(self):
        result = run(rows(["Agree", "Strongly Agree", "Neutral", "Disagree", "NA", "", None]))
        s = result["courses"][0]["question_statistics"][0]
        self.assertEqual((s["applicable_responses"], s["not_applicable"], s["missing"]), (4, 1, 2))
        self.assertEqual(s["positive_percentage"], 50)
        self.assertEqual(s["neutral_percentage"], 25)

    def test_exactly_half_is_not_a_majority(self):
        course = run(rows(["Agree"] * 5 + ["Disagree"] * 5))["courses"][0]
        self.assertIn("mixed", course["summary"])
        self.assertNotIn("majority", course["summary"])

    def test_divided_item_is_not_repeated_as_both_strength_and_mixed(self):
        course = run(rows(["Agree"] * 5 + ["Disagree"] * 3))["courses"][0]
        self.assertIn("mixed", course["summary"])
        self.assertNotIn("a majority responded positively", course["summary"])

    def test_low_samples_do_not_make_consensus_claims(self):
        course = run(rows(["Disagree"] * 3))["courses"][0]
        self.assertIn("evidence is limited", course["summary"])
        self.assertEqual(course["summary_claims"], [])

    def test_question_minimum_applies_despite_large_offering(self):
        course = run(rows(["Disagree"] * 2 + ["NA"] * 8))["courses"][0]
        self.assertNotIn("majority concerns", course["summary"])

    def test_majority_concern_links_to_evidence_without_inventing_direction(self):
        course = run(rows(["Disagree"] * 6 + ["Agree"] * 4, field="teaching_q06"))["courses"][0]
        self.assertIn("6/10 negative", course["summary"])
        self.assertIn("reviewing pacing", course["summary"])
        self.assertNotIn("too fast", course["summary"])
        self.assertTrue(all(c["question_ids"] == ["teaching_q06"] for c in course["summary_claims"]))

    def test_duplicate_ids_removed_only_within_offering(self):
        records = rows(["Agree"] * 5)
        records.append(records[0].copy())
        records.append(dict(records[0], semester="Spring 2027"))
        result = run(records)
        self.assertEqual(result["duplicates_removed"], 1)
        self.assertEqual(sorted(c["responses"] for c in result["courses"]), [1, 5])

    def test_identical_comments_from_distinct_ids_not_removed(self):
        result = run(rows(["Agree"] * 5, comment_suggestions="More labs"))
        self.assertEqual(result["duplicates_removed"], 0)
        self.assertEqual(result["courses"][0]["comment_count"], 5)

    def test_conflicting_duplicate_rejected(self):
        records = rows(["Agree"] * 5)
        records.append(dict(records[0], teaching_q15="Disagree"))
        with self.assertRaisesRegex(ValueError, "Conflicting duplicate"):
            run(records)

    def test_missing_ids_warn_and_are_not_deduplicated(self):
        records = rows(["Agree"] * 5)
        for r in records:
            del r["response_id"]
        result = run(records)
        self.assertEqual(result["courses"][0]["responses"], 5)
        self.assertTrue(any("IDs are missing" in w for w in result["courses"][0]["warnings"]))

    def test_instructors_are_separate_offerings(self):
        records = rows(["Agree"] * 5, instructor="A") + rows(["Disagree"] * 5, instructor="B")
        self.assertEqual(len(run(records)["courses"]), 2)

    def test_outcomes_are_ordinal_self_reports(self):
        records = rows(["Below 50%"] * 6 + ["greater than 80%"] * 4, field="co_01")
        config = {"outcome_labels": {"CS3.401": {"co_01": "Distributed algorithms"}}}
        course = run(records, config=config)["courses"][0]
        stat = course["question_statistics"][0]
        self.assertNotIn("positive_percentage", stat)
        self.assertNotIn("mean", stat)
        self.assertIn("self-assessed below 60%", course["summary"])
        self.assertIn("Distributed algorithms", course["summary"])

    def test_enrollment_and_response_rate(self):
        course = run(rows(["Agree"] * 5, enrollment="20"))["courses"][0]
        self.assertEqual(course["response_rate_percentage"], 25)
        with self.assertRaisesRegex(ValueError, "Enrollment"):
            run(rows(["Agree"] * 5, enrollment="3"))

    def test_unknown_answers_rejected_instead_of_dropped(self):
        with self.assertRaisesRegex(ValueError, "Row 2, teaching_q15"):
            run(rows(["Agre"]))
        with self.assertRaises(ValueError):
            parse_answer(5, "agreement")

    def test_mapping_of_headers_and_numeric_codes_requires_explicit_configuration(self):
        headers = ["Course", "Term", "Workload"]
        records = [{"Course": "CS1", "Term": "M26", "Workload": 1} for _ in range(5)]
        config = {"columns": {"Course": "course_code", "Term": "semester", "Workload": "teaching_q15"},
                  "values": {"teaching_q15": {"1": "Strongly Agree"}}}
        s = analyze(headers, records, config)["courses"][0]["question_statistics"][0]
        self.assertEqual(s["positive_percentage"], 100)

    def test_mapping_collision_rejected(self):
        with self.assertRaisesRegex(ValueError, "Multiple columns"):
            analyze(["Course", "course_code", "semester", "overall_q02"], [], {"columns": {"Course": "course_code"}})

    def test_raw_comments_and_response_ids_excluded_by_default(self):
        records = rows(["Agree"] * 5, comment_challenges="My name is Jane")
        records[0]["response_id"] = "private-student-token"
        result = run(records)
        self.assertNotIn("Jane", json.dumps(result))
        self.assertNotIn("private-student-token", json.dumps(result))
        included = run(records, include_comments=True)
        self.assertEqual(len(included["courses"][0]["comments_for_local_review"]), 5)

    def test_additional_comment_fields_and_blank_outcomes(self):
        records = rows(["Agree"] * 5, comment_exam_difficulty="Example extra comment", co_01="")
        course = run(records)["courses"][0]
        self.assertEqual(course["comment_count"], 5)
        self.assertFalse(any("outcome wording" in w for w in course["warnings"]))

    def test_invalid_policy_and_configuration(self):
        for config in ([], {"columns": []}, {"outcome_labels": {"CS3.401": []}}):
            with self.assertRaises(ValueError):
                run(rows(["Agree"] * 5), config=config)
        for threshold in (0.4, 1, float("nan")):
            with self.assertRaises(ValueError):
                run(rows(["Agree"] * 5), majority_threshold=threshold)

    def test_na_average_and_neutral_are_not_negative(self):
        course = run(rows(["Average"] * 5, field="overall_q02"))["courses"][0]
        self.assertEqual(course["question_statistics"][0]["negative_count"], 0)
        self.assertNotIn("majority concerns", course["summary"])


class AdapterAndOutputTests(unittest.TestCase):
    def test_csv_and_sqlite_produce_identical_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            records = rows(["Agree"] * 5)
            csv_path = directory / "feedback.csv"
            with csv_path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(records[0]))
                writer.writeheader()
                writer.writerows(records)
            db_path = directory / "feedback.db"
            with sqlite3.connect(db_path) as connection:
                connection.execute("CREATE TABLE feedback (course_code, semester, response_id, teaching_q15)")
                connection.executemany("INSERT INTO feedback VALUES (:course_code, :semester, :response_id, :teaching_q15)", records)
            self.assertEqual(analyze(*read_input(csv_path)), analyze(*read_input(db_path, table="feedback")))

    def test_missing_sqlite_database_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            with self.assertRaises(sqlite3.OperationalError):
                read_input(path, table="feedback")
            self.assertFalse(path.exists())

    def test_duplicate_headers_and_malformed_rows_are_rejected(self):
        for content in ("course_code,course_code\nA,B\n", "course_code,semester\nA,B,C\n"):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "input.csv"
                path.write_text(content)
                with self.assertRaises(ValueError):
                    read_input(path)

    def test_excel_input_and_formula_rejection(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("Excel extra not installed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xlsx"
            book = Workbook()
            book.active.append(["course_code", "semester", "overall_q02"])
            book.active.append(["CS1", "M26", "Good"])
            book.save(path)
            headers, records = read_input(path)
            self.assertEqual(records[0]["overall_q02"], "Good")
            book.active["C2"] = '=IF(1,"Good","Poor")'
            book.save(path)
            with self.assertRaisesRegex(ValueError, "formula"):
                read_input(path)
            book.close()

    def test_outputs_include_traceable_evidence_and_escape_csv(self):
        result = run(rows(["Disagree"] * 5, course_name="=unsafe"))
        with tempfile.TemporaryDirectory() as directory:
            write_reports(result, directory)
            self.assertEqual(json.loads((Path(directory) / "evidence.json").read_text()), result)
            with (Path(directory) / "summaries.csv").open(encoding="utf-8-sig") as handle:
                self.assertEqual(next(csv.DictReader(handle))["course_name"], "'=unsafe")
        self.assertEqual(safe_cell(" @formula"), "' @formula")

    def test_cli_runs_end_to_end_and_returns_friendly_validation_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            path.write_text("course_code,semester,overall_q02\nCS1,M26,Good\n")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(path), "--output", str(Path(directory) / "report")]), 0)
                self.assertEqual(main([str(path), "--min-responses", "0"]), 2)


if __name__ == "__main__":
    unittest.main()
