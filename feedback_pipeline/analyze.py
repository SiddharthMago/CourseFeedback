"""Deterministic statistics, optionally enriched with grounded comment themes."""

from collections import Counter, defaultdict
import math

from .schema import (
    COMMENT_FIELDS, METADATA, QUESTION_BY_ID, QUESTIONS, SCALES,
    Question, is_comment, is_known, is_outcome, parse_answer,
)
from .mapping import PRIVATE_HEADERS, header_key, resolve_columns
from .comments import combined_summary
from .scoring import score_course, scoring_policy


def prepare(headers, rows, config):
    mapping, unknown = resolve_columns(headers, config)
    known = list(mapping.values())
    defaults = config.get("defaults", {})
    if not isinstance(defaults, dict) or any(k not in METADATA or not isinstance(v, (str, int)) for k, v in defaults.items()):
        raise ValueError("defaults must contain metadata fields with text or integer values")
    known = list(dict.fromkeys(known + list(defaults)))
    if not {"course_code", "semester"}.issubset(known):
        raise ValueError("Input needs course_code and semester columns; use a column mapping if needed")
    question_ids = [q.id for q in QUESTIONS if q.id in known]
    question_ids += sorted(h for h in known if is_outcome(h))
    if not question_ids and not any(is_comment(field) for field in known):
        raise ValueError("No rating or comment columns found; map the survey columns to recognized field IDs")
    value_maps = config.get("values", {})
    if not isinstance(value_maps, dict) or any(not isinstance(v, dict) for v in value_maps.values()):
        raise ValueError("config.values must contain a value-mapping object per field")
    warnings = []
    if unknown:
        raise ValueError("Unrecognized input columns: " + ", ".join(unknown) + ". Map them in config.columns or explicitly list them in config.ignore_columns; no feedback was silently dropped.")
    prepared = []
    for line, source in enumerate(rows, 2):
        if all(value is None or str(value).strip() == "" for value in source.values()):
            continue
        row = dict(defaults)
        row.update({dest: source.get(src) for src, dest in mapping.items()})
        row["_redact_terms"] = [str(source[h]).strip() for h in headers
            if header_key(h) in PRIVATE_HEADERS and header_key(h) in {"name", "studentname"}
            and source.get(h)]
        comment_fields = sorted(set(COMMENT_FIELDS) | {f for f in known if is_comment(f)})
        for field in METADATA + tuple(comment_fields):
            value = row.get(field)
            row[field] = "" if value is None else str(value).strip()
        if not row["course_code"] or not row["semester"]:
            raise ValueError(f"Row {line}: course_code and semester must not be blank")
        for field in question_ids:
            scale = "outcome" if is_outcome(field) else QUESTION_BY_ID[field].scale
            value = row.get(field)
            translation = value_maps.get(field, {})
            if value is not None:
                value = translation.get(str(value).strip(), value)
            try:
                row[field] = parse_answer(value, scale)
            except ValueError as exc:
                raise ValueError(f"Row {line}, {field}: {exc}") from exc
        prepared.append(row)
    if not prepared:
        raise ValueError("Input contains no non-empty responses")
    return prepared, question_ids, warnings


def distribution(values, question, total):
    counts = Counter(values)
    categories = SCALES[question.scale]
    applicable = sum(counts[c] for c in categories)
    result = {
        "question_id": question.id,
        "label": question.label,
        "theme": question.theme,
        "scale": question.scale,
        "total_responses": total,
        "applicable_responses": applicable,
        "missing": counts["missing"],
        "not_applicable": counts["not_applicable"],
        "counts": {c: counts[c] for c in categories},
        "percentages": {c: 100 * counts[c] / applicable if applicable else None for c in categories},
    }
    if question.scale != "outcome":
        result.update(
            positive_count=sum(counts[c] for c in categories[:2]),
            neutral_count=counts[categories[2]],
            negative_count=sum(counts[c] for c in categories[3:]),
        )
        for group in ("positive", "neutral", "negative"):
            result[group + "_percentage"] = (
                100 * result[group + "_count"] / applicable if applicable else None
            )
    else:
        result["self_reported_below_60_count"] = sum(counts[c] for c in categories[-2:])
        result["self_reported_below_60_percentage"] = (
            100 * result["self_reported_below_60_count"] / applicable if applicable else None
        )
    return result


def pct(value):
    # Avoid displaying 50.01% as 50% beside a majority claim.
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


IMPROVEMENTS = {
    "teaching_q01": "closer alignment with the stated syllabus",
    "teaching_q02": "clearer explanations and worked examples",
    "teaching_q03": "reviewing teaching methods",
    "teaching_q04": "more engaging examples and activities",
    "teaching_q05": "more effective classroom discussion",
    "teaching_q06": "reviewing pacing and time allocation",
    "teaching_q07": "clearer links between topics",
    "teaching_q08": "better alignment of class coverage with practical tasks",
    "teaching_q09": "reviewing use of class time",
    "teaching_q10": "reviewing support for explaining course material",
    "teaching_q11": "improving approachability and respectful interaction",
    "teaching_q12": "more responsive query support",
    "teaching_q13": "more timely access to learning resources",
    "teaching_q14": "reviewing assignment difficulty",
    "teaching_q15": "reviewing workload",
    "teaching_q16": "reviewing exam and quiz difficulty",
    "teaching_q17": "returning marked work sooner",
    "teaching_q18": "clearer marking rubrics and explanations",
    "teaching_q19": "reviewing time allocated to projects",
    "teaching_q20": "clearer communication of grading policy",
    "teaching_q21": "greater consistency in assessment weights",
    "teaching_q22": "reviewing evaluation fairness and consistency",
    "overall_q01": "reviewing the overall teaching experience",
    "overall_q02": "reviewing the overall course experience",
    "overall_q03": "reviewing course scope and topic selection",
    "overall_q04": "reviewing TA support",
}


def summarize(stats, total, *, min_responses, majority_threshold):
    claims = []
    eligible = [s for s in stats if s["scale"] != "outcome" and s["applicable_responses"] >= min_responses]
    threshold = majority_threshold * 100

    def add(text, evidence, kind):
        claims.append({"text": text, "question_ids": evidence, "kind": kind})

    if total < min_responses:
        return f"Based on {total} response(s), evidence is limited; no consensus statement is generated.", claims

    overall = next((s for s in eligible if s["question_id"] == "overall_q02"), None)
    if overall:
        add(
            f"{pct(overall['positive_percentage'])} rated the course Good or Very Good "
            f"({overall['positive_count']}/{overall['applicable_responses']})",
            [overall["question_id"]], "overall",
        )

    positive = sorted(
        (s for s in eligible if s["positive_percentage"] > threshold and s["negative_percentage"] < 25
         and not s["question_id"].startswith("overall_")),
        key=lambda s: (-s["positive_percentage"], -s["applicable_responses"], s["question_id"]),
    )
    if positive:
        s = positive[0]
        add(
            f"a majority responded positively on {s['label'].lower()} "
            f"({s['positive_count']}/{s['applicable_responses']})",
            [s["question_id"]], "strength",
        )

    negative = sorted(
        (s for s in eligible if s["negative_percentage"] > threshold and s["question_id"] != "overall_q02"),
        key=lambda s: (-s["negative_percentage"], -s["applicable_responses"], s["question_id"]),
    )
    if negative:
        priorities = negative[:2]
        details = [
            f"{s['label'].lower()} ({s['negative_count']}/{s['applicable_responses']} negative)"
            for s in priorities
        ]
        add("majority concerns were " + " and ".join(details), [s["question_id"] for s in priorities], "concern")
        add(
            "possible improvements include " + " and ".join(IMPROVEMENTS[s["question_id"]] for s in priorities),
            [s["question_id"] for s in priorities], "proposed_improvement",
        )
    else:
        mixed = sorted(
            (s for s in eligible if s["positive_percentage"] >= 25 and s["negative_percentage"] >= 25),
            key=lambda s: (-min(s["positive_percentage"], s["negative_percentage"]), s["question_id"]),
        )
        if mixed:
            s = mixed[0]
            add(
                f"views on {s['label'].lower()} were mixed "
                f"({s['positive_count']}/{s['applicable_responses']} positive, "
                f"{s['negative_count']}/{s['applicable_responses']} negative)",
                [s["question_id"]], "mixed",
            )
    outcomes = sorted(
        (s for s in stats if s["scale"] == "outcome" and s["applicable_responses"] >= min_responses
         and s["self_reported_below_60_percentage"] > threshold),
        key=lambda s: (-s["self_reported_below_60_percentage"], s["question_id"]),
    )
    if outcomes:
        s = outcomes[0]
        add(
            f"a majority self-assessed below 60% on {s['label']} "
            f"({s['self_reported_below_60_count']}/{s['applicable_responses']})",
            [s["question_id"]], "self_reported_outcome",
        )
    if not claims:
        add("no clear positive or negative consensus met the reporting rules", [], "no_consensus")
    text = f"Among {total} respondents, " + "; ".join(c["text"] for c in claims) + "."
    return text, claims


def analyze(headers, rows, config=None, *, min_responses=5, majority_threshold=0.5, include_comments=False,
            comment_analyzer=None, min_comment_mentions=2):
    config = {} if config is None else config
    if not isinstance(config, dict):
        raise ValueError("Configuration must be a JSON object")
    outcome_labels = config.get("outcome_labels", {})
    if not isinstance(outcome_labels, dict) or any(
        not isinstance(labels, dict) or any(not is_outcome(k) or not isinstance(v, str) or not v.strip()
                                           for k, v in labels.items())
        for labels in outcome_labels.values()
    ):
        raise ValueError("outcome_labels must map course codes to objects such as {co_01: outcome wording}")
    if min_responses < 1:
        raise ValueError("min_responses must be at least 1")
    if min_comment_mentions < 1:
        raise ValueError("min_comment_mentions must be at least 1")
    if not math.isfinite(majority_threshold) or not 0.5 <= majority_threshold < 1:
        raise ValueError("majority_threshold must be at least 0.5 and less than 1 (strictly greater is required)")
    rows, question_ids, warnings = prepare(headers, rows, config)
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[field] for field in ("course_code", "semester", "section", "instructor"))
        groups[key].append(row)
    reports = []
    removed = 0
    for key, source_rows in sorted(groups.items()):
        seen = {}
        unique = []
        duplicates = 0
        for row in source_rows:
            identifier = row["response_id"]
            if identifier and identifier in seen:
                if row != seen[identifier]:
                    raise ValueError(f"Conflicting duplicate response ID within offering {key[0]} / {key[1]}; resolve before analysis")
                duplicates += 1
                continue
            if identifier:
                seen[identifier] = row
            unique.append(row)
        removed += duplicates
        total = len(unique)
        names = {r["course_name"] for r in unique if r["course_name"]}
        if len(names) > 1:
            raise ValueError(f"Conflicting course names within offering {key[0]} / {key[1]}")
        enrollments = {r["enrollment"] for r in unique if r["enrollment"]}
        enrollment = None
        if enrollments:
            try:
                values = {int(e) for e in enrollments}
            except ValueError as exc:
                raise ValueError("Enrollment must be a positive integer") from exc
            if len(values) != 1 or min(values) < total or min(values) < 1:
                raise ValueError("Enrollment must be consistent, positive and at least the unique response count")
            enrollment = values.pop()
        course_labels = outcome_labels.get(key[0], {})
        stats = []
        group_warnings = []
        for field in question_ids:
            if is_outcome(field):
                label = course_labels.get(field, field + " (outcome wording not configured)")
                question = Question(field, label, "self_reported_outcome", "outcome")
                if field not in course_labels and any(r[field] in SCALES["outcome"] for r in unique):
                    group_warnings.append(f"{field}: configure outcome wording before comparing or interpreting this outcome")
            else:
                question = QUESTION_BY_ID[field]
            stats.append(distribution([r[field] for r in unique], question, total))
        if any(not r["response_id"] for r in unique):
            group_warnings.append("Some response IDs are missing: those rows could not be deduplicated; counts may include repeat submissions.")
        if enrollment is None:
            group_warnings.append("Enrollment unavailable: response rate is unknown.")
        if total < min_responses:
            group_warnings.append("Low response count: consensus summary suppressed.")
        if not any(s["applicable_responses"] >= min_responses for s in stats):
            group_warnings.append("No question has enough applicable responses to support a consensus claim.")
        summary, claims = summarize(stats, total, min_responses=min_responses, majority_threshold=majority_threshold)
        comments = [
            {"response_number": index, "field": field, "text": row[field]}
            for index, row in enumerate(unique, 1)
            for field in row if is_comment(field) and row[field]
        ]
        comment_analysis = None
        mcq_summary = summary
        if comment_analyzer is not None:
            comment_analysis = comment_analyzer.process(
                comments, stats, total, min_responses=min_responses, majority_threshold=majority_threshold,
                min_mentions=min_comment_mentions,
                known_names=[r["instructor"] for r in unique] + [term for r in unique for term in r["_redact_terms"]],
            )
            summary, comment_claims = combined_summary(summary, comment_analysis, total, min_responses=min_responses)
            claims += comment_claims
            if comment_analysis["unclassified_segments"]:
                group_warnings.append("Some comment segments had no extracted themes; inspect the comment analysis/review export rather than interpreting them as agreement.")
        report = {
            "course_code": key[0], "semester": key[1], "section": key[2], "instructor": key[3],
            "course_name": next(iter(names), key[0]),
            "responses": total, "duplicates_removed": duplicates,
            "enrollment": enrollment,
            "response_rate_percentage": 100 * total / enrollment if enrollment else None,
            "summary": summary, "mcq_summary": mcq_summary, "summary_claims": claims,
            "question_statistics": stats,
            "scoring": score_course(stats, total, comment_analysis, min_responses=min_responses),
            "comment_count": len(comments),
            "respondents_with_comments": len({c["response_number"] for c in comments}),
            "comments_used_in_summary": any(c["kind"].startswith("comment_") for c in claims),
            "warnings": group_warnings,
        }
        if comment_analysis is not None:
            report["comment_analysis"] = comment_analysis
        if include_comments:
            report["comments_for_local_review"] = comments
        reports.append(report)
    return {
        "schema_version": "3.0", "method": "mcq_with_grounded_comments" if comment_analyzer else "mcq_statistics",
        "policy": {
            "scoring": scoring_policy(min_responses),
            "minimum_applicable_responses_per_claim": min_responses,
            "majority_requires_fraction_strictly_greater_than": majority_threshold,
            "mixed_requires_positive_and_negative_percentages_at_least": 25,
            "summary_selection": "Overall course rating, strongest majority strength with less than 25% negative answers, top two majority concerns; otherwise strongest mixed item. All items retained in evidence.",
            "recommendations": "Rule-based proposed improvements, not requests inferred from students' comments.",
            "outcomes": "Ordinal self-assessment bands; no mean attainment or band midpoints calculated.",
            "comments": "Unique-respondent theme counts with verbatim redacted evidence; no sentiment pooled with MCQ scores."
                if comment_analyzer else "Comment analysis disabled; optional raw export may contain identifying text.",
            "minimum_comment_mentions_for_summary": min_comment_mentions,
            "population": "Counts refer to retained response rows; unique students are not independently verified.",
        },
        "input_response_rows": len(rows), "duplicates_removed": removed,
        "absent_rating_columns": [q.id for q in QUESTIONS if q.id not in question_ids],
        "warnings": warnings, "courses": reports,
    }
