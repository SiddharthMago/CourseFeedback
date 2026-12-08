import csv
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from feedback_pipeline.analyze import analyze
from feedback_pipeline.cli import main
from feedback_pipeline.comments import CommentAnalyzer, RulesExtractor
from feedback_pipeline.ingest import read_input
from feedback_pipeline.mapping import TEACHING_TEXT, OVERALL_TEXT, COMMENT_TEXT, DISTRIBUTED_SYSTEMS_OUTCOMES
from feedback_pipeline.models import GeminiExtractor


def official_record(i):
    record = {"Course Code": "CS3.401", "Course Name": "Distributed Systems", "Semester": "M26",
              "Anonymous response ID": str(i), "Email Address": f"synthetic-{i}@example.org"}
    record.update({text + " *": "Disagree" if n == 15 else "Agree" for n, text in enumerate(TEACHING_TEXT, 1)})
    record.update({text: "Agree" if n == 3 else "Good" for n, text in enumerate(OVERALL_TEXT, 1)})
    record.update({text: "Between 70% to 79%" for text in DISTRIBUTED_SYSTEMS_OUTCOMES})
    record.update({text: "Workload was excessive." for text in COMMENT_TEXT})
    return record


class OfficialImportTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(Path("config/official_form.example.json").read_text())
        self.records = [official_record(i) for i in range(1, 7)]

    def test_all_supplied_official_questions_resolve(self):
        result = analyze(list(self.records[0]), self.records, self.config,
                         comment_analyzer=CommentAnalyzer(RulesExtractor()))
        course = result["courses"][0]
        self.assertEqual(len(course["question_statistics"]), 32)
        self.assertEqual(course["comment_count"], 18)
        self.assertTrue(course["comments_used_in_summary"])
        self.assertNotIn("synthetic-1@example.org", json.dumps(result))
        self.assertEqual(next(t for t in course["comment_analysis"]["themes"] if t["theme"] == "workload")["respondent_count"], 6)

    def test_presentation_changes_in_headers_do_not_change_mapping(self):
        records = [{"  " + k.replace(" ", "  ") + "  ": v for k, v in row.items()} for row in self.records]
        records = [{("1. " + k if "faculty adequately" in k else k): v for k, v in row.items()} for row in records]
        self.assertEqual(len(analyze(list(records[0]), records, self.config)["courses"][0]["question_statistics"]), 32)

    def test_unknown_columns_fail_unless_explicitly_ignored(self):
        records = [dict(row, UnmappedQuestion="Agree") for row in self.records]
        with self.assertRaisesRegex(ValueError, "no feedback was silently dropped"):
            analyze(list(records[0]), records, self.config)
        config = {**self.config, "ignore_columns": ["UnmappedQuestion"]}
        self.assertEqual(len(analyze(list(records[0]), records, config)["courses"]), 1)

    def test_per_course_export_can_supply_missing_metadata_as_defaults(self):
        records = [{k: v for k, v in row.items() if k not in {"Course Code", "Semester"}} for row in self.records]
        config = {**self.config, "defaults": {"course_code": "CS3.401", "semester": "M26"}}
        self.assertEqual(analyze(list(records[0]), records, config)["courses"][0]["course_code"], "CS3.401")

    def test_official_csv_excel_sqlite_produce_same_combined_results(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            fields = list(self.records[0])
            csv_path, xlsx_path, db_path = [directory / ("official" + suffix) for suffix in (".csv", ".xlsx", ".db")]
            with csv_path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(self.records)
            book = Workbook()
            book.active.append(fields)
            for row in self.records:
                book.active.append([row[f] for f in fields])
            book.save(xlsx_path)
            book.close()
            with sqlite3.connect(db_path) as connection:
                columns = ", ".join('"' + f.replace('"', '""') + '" TEXT' for f in fields)
                connection.execute(f"CREATE TABLE responses ({columns})")
                placeholders = ",".join("?" for _ in fields)
                connection.executemany(f"INSERT INTO responses VALUES ({placeholders})", [[row[f] for f in fields] for row in self.records])
            results = [analyze(*read_input(path, table="responses"), self.config, comment_analyzer=CommentAnalyzer(RulesExtractor()))
                       for path in (csv_path, xlsx_path, db_path)]
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[1], results[2])

    def test_validate_only_does_not_call_model_or_write_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "feedback.csv"
            path.write_text("course_code,semester,overall_q02\nCS1,M26,Good\n")
            out = Path(directory) / "out"
            with patch("feedback_pipeline.cli.GeminiExtractor", side_effect=AssertionError("Must not run")), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(path), "--comments", "gemini", "--validate-only", "--output", str(out)]), 0)
            self.assertFalse(out.exists())

    def test_model_failure_writes_no_partial_report_or_silent_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "feedback.csv"
            path.write_text("course_code,semester,overall_q02,comment_challenges\nCS1,M26,Good,Too much workload\n")
            out = Path(directory) / "out"
            with patch("feedback_pipeline.cli.GeminiExtractor", side_effect=ValueError("Missing key")), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(path), "--comments", "gemini", "--output", str(out)]), 2)
            self.assertFalse(out.exists())

    def test_gemini_transport_through_cli_to_combined_report(self):
        class EchoTransport:
            requests = []

            def open(self, request, timeout):
                self.requests.append(request)
                payload = json.loads(request.data)
                segments = json.loads(payload["contents"][0]["parts"][0]["text"])["comments"]
                extraction = {"items": [{"segment_id": s["segment_id"], "findings": [
                    {"theme": "workload", "stance": "negative", "quote": s["text"]}
                ]} for s in segments]}
                return io.BytesIO(json.dumps({"candidates": [{"finishReason": "STOP", "content": {
                    "parts": [{"text": json.dumps(extraction)}]
                }}]}).encode())

        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source, out = directory / "input.csv", directory / "reports"
            fields = list(self.records[0])
            with source.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(self.records)
            transport = EchoTransport()
            client = GeminiExtractor(api_key="fixture-key", allow_remote=True, opener=transport, min_interval=0)
            with patch("feedback_pipeline.cli.GeminiExtractor", return_value=client), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(source), "--config", "config/official_form.example.json", "--comments", "gemini",
                                       "--allow-remote-comments", "--no-cache", "--output", str(out)]), 0)
            report = json.loads((out / "evidence.json").read_text())
            self.assertTrue(report["courses"][0]["comments_used_in_summary"])
            self.assertEqual(report["courses"][0]["comment_analysis"]["themes"][0]["respondent_count"], 6)
            self.assertEqual(report["comment_processing"]["api_attempts"], 1)
            self.assertEqual(len(transport.requests), 1)
            self.assertNotIn("Email Address", transport.requests[0].data.decode())
            self.assertEqual(len(list(out.iterdir())), 5)


if __name__ == "__main__":
    unittest.main()
