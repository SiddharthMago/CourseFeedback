"""Question registry based on the form supplied by the user.

Outcome labels must be supplied per course: their numbering is not universal.
"""

from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class Question:
    id: str
    label: str
    theme: str
    scale: str = "agreement"


TEACHING = [
    ("Syllabus coverage", "content"),
    ("Clarity of explanations", "teaching"),
    ("Effectiveness of teaching methods", "teaching"),
    ("Stimulation of interest", "engagement"),
    ("Effectiveness of discussions", "engagement"),
    ("Suitability of pacing and time allocation", "pacing"),
    ("Connections between topics", "teaching"),
    ("Preparation for assignments and projects", "practical_learning"),
    ("Efficient use of class time", "teaching"),
    ("Instructor knowledge", "teaching"),
    ("Respect and approachability", "support"),
    ("Responsiveness to queries", "support"),
    ("Timely access to resources and assignments", "resources"),
    ("Suitability of assignment difficulty", "assessment"),
    ("Manageability of workload", "workload"),
    ("Suitability of exam and quiz difficulty", "assessment"),
    ("Timely return of marked work", "assessment"),
    ("Availability of marking explanations and rubrics", "assessment"),
    ("Sufficient time for project work", "workload"),
    ("Clarity of grading policy", "assessment"),
    ("Stability of assessment weights", "assessment"),
    ("Fairness and objectivity of evaluation", "assessment"),
]
QUESTIONS = [
    Question(f"teaching_q{i:02}", label, theme)
    for i, (label, theme) in enumerate(TEACHING, 1)
] + [
    Question("overall_q01", "Overall instructor rating", "overall", "rating"),
    Question("overall_q02", "Overall course rating", "overall", "rating"),
    Question("overall_q03", "Satisfaction with course topics and scope", "content"),
    Question("overall_q04", "Overall TA rating", "support", "rating"),
]
QUESTION_BY_ID = {q.id: q for q in QUESTIONS}
COMMENT_FIELDS = ("comment_challenges", "comment_suggestions", "comment_additional")
METADATA = (
    "response_id", "course_code", "course_name", "semester", "section", "instructor",
    "year", "program", "course_category", "initial_interest", "enrollment",
)
AGREEMENT = ("Strongly Agree", "Agree", "Neutral", "Disagree", "Strongly Disagree")
RATING = ("Very Good", "Good", "Average", "Below Average", "Poor")
OUTCOME = (
    "greater than 80%", "Between 70% to 79%", "Between 60% to 69%",
    "Between 50% to 59%", "Below 50%",
)
SCALES = {"agreement": AGREEMENT, "rating": RATING, "outcome": OUTCOME}


def normalize(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip().casefold()


def is_outcome(field):
    return re.fullmatch(r"co_\d{2}", field) is not None


def is_comment(field):
    return re.fullmatch(r"comment_[a-z0-9_]+", field) is not None


def is_known(field):
    return field in METADATA or is_comment(field) or field in QUESTION_BY_ID or is_outcome(field)


def parse_answer(value, scale):
    """Return a canonical category; never interpret an ambiguous numeric scale."""
    if value is None or normalize(value) == "":
        return "missing"
    key = normalize(value)
    if key in {"na", "n/a", "not applicable"}:
        return "not_applicable"
    if key in {"no response", "not answered", "unanswered", "-"}:
        return "missing"
    if scale == "outcome":
        compact = re.sub(r"\s+", "", key).replace("–", "-").replace("to", "-")
        aliases = {">80%": OUTCOME[0], "70-79%": OUTCOME[1], "60-69%": OUTCOME[2], "50-59%": OUTCOME[3], "<50%": OUTCOME[4]}
        if compact in aliases:
            return aliases[compact]
    for category in SCALES[scale]:
        if key == normalize(category):
            return category
    raise ValueError(f"Invalid {scale} answer {value!r}")
