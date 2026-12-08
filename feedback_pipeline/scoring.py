"""Transparent student-feedback scores; no model calls or inferred intensities.

MCQ questions have equal weight within each dimension. Dimensions have fixed
weights. Missing/NA answers are never converted to neutral or zero points.
"""

from collections import defaultdict
import math

from .schema import SCALES


SCORING_VERSION = "1.1"
DIMENSIONS = {
    "content_scope": {
        "label": "Content and scope", "weight": 0.20,
        "questions": ["teaching_q01", "teaching_q07", "overall_q03"],
    },
    "teaching_support": {
        "label": "Teaching and support", "weight": 0.25,
        "questions": [f"teaching_q{i:02}" for i in (2, 3, 4, 5, 9, 10, 11, 12, 13)],
    },
    "workload_practical": {
        "label": "Workload and practical learning", "weight": 0.20,
        "questions": [f"teaching_q{i:02}" for i in (6, 8, 14, 15, 19)],
    },
    "assessment": {
        "label": "Assessment", "weight": 0.20,
        "questions": [f"teaching_q{i:02}" for i in (16, 17, 18, 20, 21, 22)],
    },
    "overall_course": {
        "label": "Overall course rating", "weight": 0.15,
        "questions": ["overall_q02"],
    },
}
COMMENT_CAP = 1.0
COMMENT_FULL_PARTICIPATION = 0.20
FULL_COVERAGE = 0.8
MINIMUM_COVERAGE = 0.5


def scoring_policy(min_responses=5):
    return {
        "version": SCORING_VERSION, "name": "Student feedback score", "scale": [1, 5],
        "dimensions": DIMENSIONS,
        "answer_points": {scale: {answer: 5 - i for i, answer in enumerate(values)} for scale, values in SCALES.items()},
        "minimum_applicable_responses_per_question": min_responses,
        "minimum_question_and_response_coverage": MINIMUM_COVERAGE,
        "coverage_for_nonprovisional_score": FULL_COVERAGE,
        "coverage_rule": "Both weighted question coverage and weighted response coverage must meet the threshold; every dimension must have a score.",
        "na_rule": "Unanimously NA questions are removed from their dimension's coverage denominator; absent and unanswered questions are not. Whole unavailable dimensions withhold the overall score rather than silently redistributing weight.",
        "comment_cap": COMMENT_CAP,
        "comment_full_participation_fraction": COMMENT_FULL_PARTICIPATION,
        "comment_formula": "1.0 * min(1, (evaluative_commenting_respondents / all_respondents) / 0.20) * mean_respondent_sentiment",
        "respondent_sentiment": "(distinct_positive_themes - distinct_negative_themes) / (distinct_positive_themes + distinct_negative_themes)",
        "comment_exclusions": ["suggestion", "neutral", "blank", "explicit no-feedback"],
        "rounding": "Full precision for calculations; round only displayed scores to two decimal places.",
        "interpretation": "Design-based feedback indicator, not an objective course-quality measure or a calibrated statistical estimate.",
    }


def question_score(stat, min_responses):
    scale = stat["scale"]
    values = SCALES[scale]
    count = stat["applicable_responses"]
    mean = math.fsum((5 - i) * stat["counts"][answer] for i, answer in enumerate(values)) / count if count else None
    return {
        "question_id": stat["question_id"], "label": stat["label"], "scale": scale,
        "applicable_responses": count, "missing": stat["missing"], "not_applicable": stat["not_applicable"],
        "mean_points": mean, "eligible": count >= min_responses,
        "points": {answer: 5 - i for i, answer in enumerate(values)},
    }


def comment_score(analysis, total):
    base = {
        "status": "disabled" if analysis is None else "no_evaluative_comments",
        "backend": analysis.get("backend") if analysis else None,
        "evaluative_respondents": 0, "total_respondents": total,
        "participation_fraction": 0.0, "mean_sentiment": None,
        "participation_multiplier": 0.0, "full_influence_at_participation": COMMENT_FULL_PARTICIPATION,
        "adjustment": 0.0, "maximum_adjustment": COMMENT_CAP,
        "respondents": [], "review_required": False,
    }
    if analysis is None:
        return base
    # Evidence IDs establish co-occurrence. Aggregated theme counts alone cannot
    # tell whether two themes came from the same person.
    opinions = defaultdict(lambda: {"positive": set(), "negative": set()})
    review = False
    for theme in analysis["themes"]:
        stance = theme["stance"]
        if stance not in {"positive", "negative"}:
            continue
        review |= theme["requires_review"]
        for evidence in theme["evidence"]:
            number = evidence["response_number"]
            if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= total:
                raise ValueError("Comment evidence contains an invalid respondent number")
            opinions[number][stance].add(theme["theme"])
    respondents = []
    for number, stances in sorted(opinions.items()):
        positive, negative = len(stances["positive"]), len(stances["negative"])
        sentiment = (positive - negative) / (positive + negative)
        respondents.append({
            "response_number": number, "positive_theme_count": positive,
            "negative_theme_count": negative, "sentiment": sentiment,
            "positive_themes": sorted(stances["positive"]), "negative_themes": sorted(stances["negative"]),
        })
    ns = len(respondents)
    if ns:
        mean = math.fsum(r["sentiment"] for r in respondents) / ns
        multiplier = min(1.0, (ns / total) / COMMENT_FULL_PARTICIPATION)
        adjustment = COMMENT_CAP * multiplier * mean
        base.update(status="analyzed", evaluative_respondents=ns, participation_fraction=ns / total,
                    mean_sentiment=mean, participation_multiplier=multiplier,
                    adjustment=max(-COMMENT_CAP, min(COMMENT_CAP, adjustment)),
                    respondents=respondents)
    base["review_required"] = bool(review or analysis.get("unclassified_segments") or analysis.get("review_flags"))
    return base


def score_course(stats, total, comment_analysis=None, *, min_responses=5):
    if not isinstance(total, int) or isinstance(total, bool) or total < 1:
        raise ValueError("Scoring requires a positive integer response count")
    questions = {s["question_id"]: question_score(s, min_responses) for s in stats}
    by_id = {s["question_id"]: s for s in stats}
    dimensions = {}
    reasons = []
    for key, spec in DIMENSIONS.items():
        eligible = []
        all_na = []
        response_coverages = []
        for qid in spec["questions"]:
            stat = by_id.get(qid)
            if stat and stat["not_applicable"] == total and total >= min_responses:
                all_na.append(qid)
                continue
            if stat:
                possible = total - stat["not_applicable"]
                response_coverages.append(stat["applicable_responses"] / possible if possible else 0.0)
                if questions[qid]["eligible"]:
                    eligible.append(qid)
            else:
                response_coverages.append(0.0)
        expected = len(spec["questions"]) - len(all_na)
        coverage = len(eligible) / expected if expected else 0.0
        response_coverage = math.fsum(response_coverages) / expected if expected else 0.0
        mean = math.fsum(questions[qid]["mean_points"] for qid in eligible) / len(eligible) if eligible else None
        dimensions[key] = {
            **spec, "score_out_of_5": mean,
            "eligible_question_ids": eligible, "unanimously_na_question_ids": all_na,
            "unavailable_question_ids": [qid for qid in spec["questions"] if qid not in eligible and qid not in all_na],
            "question_coverage": coverage, "response_coverage": response_coverage,
        }
    question_coverage = math.fsum(d["weight"] * d["question_coverage"] for d in dimensions.values())
    response_coverage = math.fsum(d["weight"] * d["response_coverage"] for d in dimensions.values())
    unavailable = [key for key, d in dimensions.items() if d["score_out_of_5"] is None]
    if total < min_responses:
        reasons.append("Fewer responses than the reporting minimum.")
    if unavailable:
        reasons.append("No eligible MCQ score for dimension(s): " + ", ".join(unavailable) + ".")
    if min(question_coverage, response_coverage) < MINIMUM_COVERAGE - 1e-12:
        reasons.append("MCQ question or response coverage is below 50%.")
    withheld = bool(reasons)
    mcq = math.fsum(d["weight"] * d["score_out_of_5"] for d in dimensions.values()) if not unavailable else None
    provisional = False
    if not withheld and min(question_coverage, response_coverage) < FULL_COVERAGE - 1e-12:
        provisional = True
        reasons.append("MCQ question or response coverage is below 80%; score is provisional.")
    comments = comment_score(comment_analysis, total)
    if not withheld and comments["review_required"]:
        provisional = True
        reasons.append("Comment classifications include heuristic, unclassified or flagged evidence requiring review.")
    adjusted = mcq + comments["adjustment"] if mcq is not None else None
    final = min(5.0, max(1.0, adjusted)) if adjusted is not None and not withheld else None
    # Supplementary instructor/TA and ordinal learning measures never enter M.
    outcomes = [q for q in questions.values() if q["scale"] == "outcome" and q["eligible"]]
    supplementary = {}
    for field, name in (("overall_q01", "instructor_rating"), ("overall_q04", "ta_rating")):
        q = questions.get(field)
        supplementary[name] = {"score_out_of_5": q["mean_points"] if q and q["eligible"] else None,
                               "applicable_responses": q["applicable_responses"] if q else 0}
    supplementary["self_reported_outcome_band_index"] = {
        "index_out_of_5": math.fsum(q["mean_points"] for q in outcomes) / len(outcomes) if outcomes else None,
        "eligible_outcome_ids": [q["question_id"] for q in outcomes],
        "interpretation": "Ordinal band index, highest band=5 and lowest=1. Not measured percentage attainment; different courses' outcome sets need not be comparable.",
    }
    return {
        "version": SCORING_VERSION, "label": "Student feedback score", "scale": [1, 5],
        "status": "withheld" if withheld else "provisional" if provisional else "available",
        "basis": "mcq_and_comments" if comment_analysis is not None else "mcq_only",
        "mcq_score_out_of_5": mcq if not withheld else None,
        "available_mcq_diagnostic_out_of_5": mcq,
        "comment_adjustment": comments["adjustment"],
        "unclipped_combined_score": adjusted if not withheld else None,
        "overall_score_out_of_5": final,
        "applied_adjustment_after_clipping": final - mcq if final is not None else None,
        "question_coverage": question_coverage, "response_coverage": response_coverage,
        "reasons": reasons, "dimensions": dimensions,
        "questions": questions, "comments": comments, "supplementary": supplementary,
    }
