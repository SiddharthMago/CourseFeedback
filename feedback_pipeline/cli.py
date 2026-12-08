import argparse
import csv
import html
import json
from pathlib import Path
import sqlite3
import sys

from .analyze import analyze
from .ingest import read_input


def safe_cell(value):
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def md_cell(value):
    return html.escape(str(value)).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_reports(result, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "evidence.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fields = ["course_code", "course_name", "semester", "section", "instructor", "responses", "enrollment", "response_rate_percentage", "summary"]
    with (directory / "summaries.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for course in result["courses"]:
            writer.writerow({f: safe_cell(course[f]) for f in fields})
    lines = [
        "# Course feedback summaries", "",
        "Generated from MCQ distributions. Counts describe respondents, not necessarily all enrolled students. "
        "Written comments are not interpreted in this version. Suggested improvements are rule-based proposals.", "",
        "| Course | Semester | Offering | Responses | Response rate | Summary |",
        "|---|---|---|---:|---:|---|",
    ]
    for c in result["courses"]:
        rate = "Unknown" if c["response_rate_percentage"] is None else f"{c['response_rate_percentage']:.1f}%"
        values = [c["course_name"] + " (" + c["course_code"] + ")", c["semester"],
                  ", ".join(x for x in (c["section"], c["instructor"]) if x) or "Unspecified",
                  c["responses"], rate, c["summary"]]
        lines.append("| " + " | ".join(md_cell(v) for v in values) + " |")
    warnings = list(result["warnings"])
    for c in result["courses"]:
        warnings.extend(f"{c['course_code']} / {c['semester']}: {w}" for w in c["warnings"])
    if warnings:
        lines += ["", "## Data notes", ""] + ["- " + md_cell(w) for w in warnings]
    (directory / "summaries.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create auditable, MCQ-first course feedback summaries")
    parser.add_argument("input", type=Path, help="CSV, TSV, XLSX or SQLite input")
    parser.add_argument("--config", type=Path, help="JSON column/value mappings and per-course outcome labels")
    parser.add_argument("--output", type=Path, default=Path("outputs/latest"))
    parser.add_argument("--sheet", help="Worksheet name for Excel input")
    parser.add_argument("--table", help="Table or view for read-only SQLite input")
    parser.add_argument("--min-responses", type=int, default=5)
    parser.add_argument("--majority-threshold", type=float, default=0.5)
    parser.add_argument("--include-comments", action="store_true", help="Include raw comments in local evidence JSON; may contain personal information")
    args = parser.parse_args(argv)
    try:
        config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
        headers, rows = read_input(args.input, sheet=args.sheet, table=args.table)
        result = analyze(headers, rows, config, min_responses=args.min_responses,
                         majority_threshold=args.majority_threshold, include_comments=args.include_comments)
        # Avoid overwriting the input or configuration through a conflicting output path.
        protected = {args.input.resolve()}
        if args.config:
            protected.add(args.config.resolve())
        if any((args.output / name).resolve() in protected for name in ("evidence.json", "summaries.csv", "summaries.md")):
            raise ValueError("Output would overwrite an input file; select another --output directory")
        write_reports(result, args.output)
    except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Analyzed {len(result['courses'])} offering(s); removed {result['duplicates_removed']} confirmed duplicate(s).")
    print(f"Reports: {args.output.resolve()}")
    for warning in result["warnings"]:
        print(f"Warning: {warning}", file=sys.stderr)
    return 0
