import argparse
import csv
import html
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import BadZipFile

from .analyze import analyze
from .comments import CommentAnalyzer, RulesExtractor
from .ingest import read_input
from .models import GeminiExtractor, load_env

REPORT_NAMES = ("evidence.json", "summaries.csv", "summaries.md", "comment_themes.csv", "comment_review.csv")


def safe_cell(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def display_number(value):
    if value is None:
        return None
    result = round(value, 2)
    return 0.0 if result == 0 else result


def score_text(value):
    return "Withheld" if value is None else f"{display_number(value):.2f}"


def md_cell(value):
    return html.escape(str(value)).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_reports(result, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "evidence.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fields = ["course_code", "course_name", "semester", "section", "instructor", "responses", "enrollment", "response_rate_percentage", "mcq_score_out_of_5", "comment_adjustment",
              "applied_comment_adjustment", "overall_score_out_of_5", "score_status", "score_basis",
              "mcq_question_coverage", "mcq_response_coverage", "summary"]
    with (directory / "summaries.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for course in result["courses"]:
            score = course["scoring"]
            data = {**course,
                    "mcq_score_out_of_5": display_number(score["mcq_score_out_of_5"]),
                    "comment_adjustment": display_number(score["comment_adjustment"]),
                    "applied_comment_adjustment": display_number(score["applied_adjustment_after_clipping"]),
                    "overall_score_out_of_5": display_number(score["overall_score_out_of_5"]),
                    "score_status": score["status"], "score_basis": score["basis"],
                    "mcq_question_coverage": score["question_coverage"],
                    "mcq_response_coverage": score["response_coverage"]}
            writer.writerow({f: safe_cell(data[f]) for f in fields})
    lines = [
        "# Course feedback summaries", "",
        "Generated from MCQ distributions and, when enabled, grounded comment themes. "
        "Counts describe respondents, not necessarily all enrolled students. MCQ suggestions are rule-based proposals; "
        "comment suggestions are attributed separately. Scores use the documented 1–5 design-based scheme; "
        "comment adjustment is calculated before clipping the final score to [1, 5]. "
        "Inspect evidence, coverage and review comment classification before publication.", "",
        "| Course | Semester | Offering | Responses | Response rate | MCQ /5 | Comment adjustment | Score /5 | Status | Summary |",
        "|---|---|---|---:|---:|---:|---:|---:|---|---|",
    ]
    backends = sorted({c["comment_analysis"]["backend"] for c in result["courses"] if "comment_analysis" in c})
    if backends:
        lines[2] += " Comment extraction backend: " + ", ".join(backends) + "."
        if "rules" in backends:
            lines[2] += " Offline keyword findings are heuristic and require review."
    for c in result["courses"]:
        rate = "Unknown" if c["response_rate_percentage"] is None else f"{c['response_rate_percentage']:.1f}%"
        values = [c["course_name"] + " (" + c["course_code"] + ")", c["semester"],
                  ", ".join(x for x in (c["section"], c["instructor"]) if x) or "Unspecified",
                  c["responses"], rate, score_text(c["scoring"]["mcq_score_out_of_5"]),
                  f"{display_number(c['scoring']['comment_adjustment']):+.2f}",
                  score_text(c["scoring"]["overall_score_out_of_5"]), c["scoring"]["status"], c["summary"]]
        lines.append("| " + " | ".join(md_cell(v) for v in values) + " |")
    warnings = list(result["warnings"])
    for c in result["courses"]:
        warnings.extend(f"{c['course_code']} / {c['semester']}: {w}" for w in c["warnings"])
        warnings.extend(f"{c['course_code']} / {c['semester']}: scoring: {w}" for w in c["scoring"]["reasons"])
    if warnings:
        lines += ["", "## Data notes", ""] + ["- " + md_cell(w) for w in warnings]
    (directory / "summaries.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Include all themes, including single-respondent and conflicting themes omitted from prose.
    theme_fields = ["course_code", "semester", "section", "instructor", "theme_id", "label", "stance",
                    "respondent_count", "total_respondents", "commenting_respondents",
                    "percentage_of_all_respondents", "majority_of_all_respondents", "recurring", "requires_review"]
    review_fields = ["course_code", "semester", "section", "instructor", "comment_id", "response_number",
                     "field", "theme_id", "quote", "reason"]
    with (directory / "comment_themes.csv").open("w", newline="", encoding="utf-8-sig") as themes_handle, \
         (directory / "comment_review.csv").open("w", newline="", encoding="utf-8-sig") as review_handle:
        themes_writer = csv.DictWriter(themes_handle, fieldnames=theme_fields)
        review_writer = csv.DictWriter(review_handle, fieldnames=review_fields)
        themes_writer.writeheader()
        review_writer.writeheader()
        for course in result["courses"]:
            offering = {f: course[f] for f in ("course_code", "semester", "section", "instructor")}
            analysis = course.get("comment_analysis", {})
            for theme in analysis.get("themes", []):
                data = {**offering, **theme}
                themes_writer.writerow({f: safe_cell(data.get(f)) for f in theme_fields})
                for evidence in theme["evidence"]:
                    data = {**offering, **evidence, "theme_id": theme["theme_id"],
                            "reason": "Classification requires review" if theme["requires_review"] else "Supporting evidence; review recommended"}
                    review_writer.writerow({f: safe_cell(data.get(f)) for f in review_fields})
            for evidence in analysis.get("unclassified_segments", []):
                data = {**offering, **evidence, "reason": "No theme extracted; review for missed feedback"}
                review_writer.writerow({f: safe_cell(data.get(f)) for f in review_fields})
            for flag in analysis.get("review_flags", []):
                data = {**offering, **flag}
                review_writer.writerow({f: safe_cell(data.get(f)) for f in review_fields})


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate course feedback summaries, evidence and scores")
    parser.add_argument("input", type=Path, help="CSV, TSV, XLSX or SQLite input")
    parser.add_argument("--config", type=Path, help="JSON column/value mappings and per-course outcome labels")
    parser.add_argument("--output", type=Path, default=Path("outputs/latest"))
    parser.add_argument("--sheet", help="Worksheet name for Excel input")
    parser.add_argument("--table", help="Table or view for read-only SQLite input")
    parser.add_argument("--min-responses", type=int, default=5)
    parser.add_argument("--majority-threshold", type=float, default=0.5)
    parser.add_argument("--include-comments", action="store_true", help="Include raw comments in local evidence JSON; may contain personal information")
    parser.add_argument("--comments", choices=("rules", "gemini", "off"), default="rules",
                        help="Comment extraction: offline heuristic (default), free-tier Gemini, or MCQ-only")
    parser.add_argument("--allow-remote-comments", action="store_true", help="Permit sending best-effort-redacted comments to Google's API")
    parser.add_argument("--env-file", type=Path, default=Path(".env"), help="Optional local file containing GEMINI_API_KEY")
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/comments"))
    parser.add_argument("--no-cache", action="store_true", help="Disable disk caching; repeated text is still reused within the run")
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--min-comment-mentions", type=int, default=2)
    parser.add_argument("--max-api-requests", type=int, default=20, help="Cap actual API attempts, including retries")
    parser.add_argument("--api-interval", type=float, default=12, help="Minimum seconds between API requests; check your project's actual quota")
    parser.add_argument("--validate-only", action="store_true", help="Validate import/mapping and MCQs without model calls or report writes")
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
        headers, rows = read_input(args.input, sheet=args.sheet, table=args.table)
        # Validate the entire input before any network access or expensive model processing.
        baseline = analyze(headers, rows, config, min_responses=args.min_responses,
                           majority_threshold=args.majority_threshold, min_comment_mentions=args.min_comment_mentions)
        if args.validate_only:
            print(f"Input valid: {baseline['input_response_rows']} response row(s), {len(baseline['courses'])} offering(s). No model called or report written.")
            if baseline["absent_rating_columns"]:
                print("Rating columns absent from this export: " + ", ".join(baseline["absent_rating_columns"]))
            for c in baseline["courses"]:
                for warning in c["warnings"]:
                    print(f"Warning: {c['course_code']}: {warning}", file=sys.stderr)
            return 0
        protected = {args.input.resolve(), args.env_file.resolve()}
        if args.config:
            protected.add(args.config.resolve())
        if any((args.output / name).resolve() in protected for name in REPORT_NAMES):
            raise ValueError("Output would overwrite an input file; select another --output directory")
        analyzer = None
        if args.comments != "off":
            terms = config.get("redact_terms", [])
            if not isinstance(terms, list) or any(not isinstance(t, str) for t in terms):
                raise ValueError("redact_terms must be a list of names/identifiers to mask")
            if args.comments == "gemini":
                load_env(args.env_file)
                extractor = GeminiExtractor(allow_remote=args.allow_remote_comments, max_requests=args.max_api_requests,
                                            min_interval=args.api_interval, progress=lambda msg: print(msg, file=sys.stderr))
            else:
                extractor = RulesExtractor()
            analyzer = CommentAnalyzer(extractor, cache_dir=None if args.no_cache else args.cache_dir,
                                       batch_size=args.batch_size, redact_terms=terms)
        result = analyze(headers, rows, config, min_responses=args.min_responses,
                         majority_threshold=args.majority_threshold, include_comments=args.include_comments,
                         comment_analyzer=analyzer, min_comment_mentions=args.min_comment_mentions)
        if analyzer:
            result["comment_processing"] = {"backend": analyzer.extractor.name, "model": analyzer.extractor.model,
                                            "api_attempts": analyzer.extractor.calls, "cache_hits": analyzer.cache_hits}
        write_reports(result, args.output)
    except (OSError, ValueError, sqlite3.Error, csv.Error, BadZipFile, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Analyzed {len(result['courses'])} offering(s); removed {result['duplicates_removed']} confirmed duplicate(s).")
    print(f"Reports: {args.output.resolve()}")
    for warning in result["warnings"]:
        print(f"Warning: {warning}", file=sys.stderr)
    return 0
