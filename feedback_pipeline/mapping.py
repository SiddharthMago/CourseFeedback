"""Deterministic aliases for the supplied official form; no fuzzy guessing."""

import re
from .schema import is_known

TEACHING_TEXT = [
    "The faculty adequately covered the course content as stated in the syllabus.",
    "The course content that was covered was presented and explained clearly and effectively by the faculty",
    "The teaching methods used by the faculty were effective for my learning.",
    "The instructor was effective at stimulating my interest in the subject.",
    "The instructor directed and stimulated discussions effectively.",
    "An adequate amount of time was spent on all topics, and the overall pace was ideal (i.e., neither too fast nor too slow) for the level of your understanding. If the pace was not ideal, please choose one of the options below.",
    "The instructor communicated the connection between the course topics effectively.",
    "The topics covered in class enabled you to complete your assignments and projects (choose NA if the course did not have assignments or projects).",
    "The instructor used class time efficiently for teaching.",
    "The instructor was sufficiently knowledgeable about the course material.",
    "The instructor treats students with respect and was approachable.",
    "The instructor was responsive to your queries.",
    "The instructor was prompt in posting resources and assignments in an accessible manner.",
    "The assignments were designed to be at the right level of difficulty for effective learning (choose NA if the course did not have assignments).",
    "The number of assignments and/or the overall workload in the course was manageable and ideal for effective learning.",
    "Exams and quizzes were intellectually challenging and at a satisfactory level of difficulty (choose NA if the course did not have exams or quizzes)",
    "Assignments and exams were marked and returned in a timely fashion (choose NA if the course did not have assignments or exams).",
    "Explanations or rubrics were provided for the marking of assignments, term papers, projects, presentations, and exams.",
    "The project/termpaper/component, if applicable, had sufficient time allocated to it. (Choose NA if the course had no project component).",
    "The grading policy was made clear at the start of the course (e.g. component weights, types of evaluations, etc).",
    "The component weights specified in the grading policy were not significantly changed during the semester.",
    "The instructor was fair and objective when evaluating student work.",
]
OVERALL_TEXT = [
    "Overall, how would you rate this instructor?",
    "Overall, how would you rate this course?",
    "The topics covered and the scope of the course are satisfactory?",
    "Overall, how would you rate the performance of the TAs in the course (choose NA if the course did not have TAs)?",
]
COMMENT_TEXT = {
    "What difficulties and challenges did you face in this course, and what do you wish the instructor(s) had done more of to enable better learning?": "comment_challenges",
    "List things about this instructor you think were effective for your learning or make constructive suggestions for improving the course (e.g. topics that could be covered).": "comment_suggestions",
    "Comment box": "comment_additional",
}

# Outcomes in the supplied example form; other courses must supply their own wording.
DISTRIBUTED_SYSTEMS_OUTCOMES = [
    "Analyze the limitations of distributed systems and assess the operational scope of large-scale distributed systems",
    "Analyze distributed algorithms for graphs with respect to correctness, round complexity, and message complexity.",
    "Interpret the impact of faults in distributed systems in the context of important problems such as distributed agreement, distributed consensus, and distributed transaction processing",
    "Explain the properties and design principles of various real-world and practical distributed systems",
    "Employ standard distributed programming frameworks to write distributed programs for problem solving",
    "Explain the challenges faced by distributed systems in terms of lack of global time, synchrony, faults, programming support, etc.",
]


def header_key(value):
    # Strip only presentation differences, not the wording that identifies a question.
    text = re.sub(r"^\s*\d+\s*[.)]\s*", "", value)
    return re.sub(r"[^a-z0-9]", "", text.casefold())


ALIASES = {header_key(text): f"teaching_q{i:02}" for i, text in enumerate(TEACHING_TEXT, 1)}
ALIASES.update({header_key(text): f"overall_q{i:02}" for i, text in enumerate(OVERALL_TEXT, 1)})
ALIASES.update({header_key(k): v for k, v in COMMENT_TEXT.items()})
for field, aliases in {
    "course_code": ["Course Code", "Course ID"], "course_name": ["Course Name", "Course Title"],
    "semester": ["Semester", "Term"], "section": ["Section"], "instructor": ["Instructor", "Faculty Name"],
    "response_id": ["Response ID", "Anonymous response ID", "Submission ID"],
    "year": ["Year"], "program": ["Program", "Programme"], "enrollment": ["Enrollment", "Enrolment"],
    "course_category": ["What is your reason for taking the class?", "Core/Elective"],
    "initial_interest": ["What was your level of interest in the course topics before taking the course"],
}.items():
    ALIASES.update({header_key(a): field for a in aliases})

PRIVATE_HEADERS = {header_key(v) for v in (
    "Student Name", "Name", "Email", "Email Address", "Student ID", "Roll Number", "Roll No", "Timestamp",
)}


def resolve_columns(headers, config):
    explicit = config.get("columns", {})
    ignored = config.get("ignore_columns", [])
    if not isinstance(explicit, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not is_known(v)
                                              for k, v in explicit.items()):
        raise ValueError("config.columns must map original headers to recognized canonical fields")
    if not isinstance(ignored, list) or any(not isinstance(x, str) for x in ignored):
        raise ValueError("ignore_columns must be a list of original column names")
    if (set(explicit) | set(ignored)) - set(headers):
        raise ValueError("Mapped source columns not found; check columns and ignore_columns against the export")
    if set(explicit) & set(ignored):
        raise ValueError("A column cannot be both mapped and ignored")
    aliases = dict(ALIASES)
    # Only map outcome text when its wording is unambiguous across configured courses.
    outcomes = {}
    for labels in config.get("outcome_labels", {}).values():
        for field, text in labels.items():
            outcomes.setdefault(header_key(text), set()).add(field)
    aliases.update({key: next(iter(ids)) for key, ids in outcomes.items() if len(ids) == 1})
    resolved = {}
    unknown = []
    for header in headers:
        key = header_key(header)
        if header in explicit:
            dest = explicit[header]
        elif header in ignored or key in PRIVATE_HEADERS:
            continue
        elif is_known(header.strip()):
            dest = header.strip()
        else:
            dest = aliases.get(key)
        if dest is None:
            unknown.append(header)
        elif dest in resolved.values():
            raise ValueError(f"Multiple columns map to the same field {dest}; configure distinct comment_* fields if needed")
        else:
            resolved[header] = dest
    return resolved, unknown
