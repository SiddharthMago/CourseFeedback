# Course feedback pipeline

A local, MCQ-first implementation of the college feedback form supplied for this project. Each course offering produces one concise feedback statement, with the complete question-level distributions and evidence behind it.

The main input is structured survey answers. Written comments are counted and optionally exported for local review; they **do not influence summaries in this version**. There is no LLM, network call, API key or automatic upload.

## Setup and run

Python 3.10 or later is required. Run all commands from the repository root. The Make commands require GNU Make (the version included with macOS works) and use a Unix-style virtual environment layout, suitable for macOS/Linux.

`requirements.txt` installs the tested Excel reader, `openpyxl==3.1.5`. CSV/TSV and SQLite analysis otherwise use only the Python standard library. The package is run directly from the repository, so an editable package installation is not required.

### Manual commands

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m feedback_pipeline examples/synthetic_feedback.csv --config config/example.json --output outputs/demo
```

To run without activating the environment, use `.venv/bin/python` instead of `python`. To leave an activated environment, run `deactivate`.

For CSV/TSV or SQLite only, the dependency-free command also works:

```sh
python3 -m feedback_pipeline examples/synthetic_feedback.csv --config config/example.json --output outputs/demo
```

### Make commands

```sh
# Create .venv, install requirements if needed, and run the synthetic demo.
make run

# Or perform the setup steps separately.
make env
make install
make run

# Display available commands.
make help
```

Make invokes `.venv/bin/python` directly, so shell activation is unnecessary. Requirements are installed on first use and when `requirements.txt` changes. Initial installation needs access to a package index or locally cached packages. `PYTHON` and `VENV` can be overridden, for example `make run PYTHON=python3.12 VENV=.venv`.

### Demo and outputs

The example contains **synthetic data**, two courses and one deliberately repeated response. It is not based on the user's transcript or actual student feedback.

Output files:

- `summaries.csv`: one row per offering, suitable for opening in Excel.
- `summaries.md`: readable summary table and data-quality notes.
- `evidence.json`: complete response distributions, claim-to-question links, reporting policy, warnings and comment counts. Anonymous response IDs are not exported.

To regenerate the example and empty import template:

```sh
python examples/make_demo.py
# Or:
make demo-data
```

## Import your data

One row represents one response to one course offering. Start from `examples/template.csv`, or map an existing export's headers. `course_code` and `semester` are required. At least one recognized MCQ column is required; a partial survey is supported. Omitted rating columns are listed in `absent_rating_columns` in the evidence file.

Include `response_id` if possible: a stable, anonymized submission identifier, not a student's name or roll number. The same ID within one offering is deduplicated only if the recognized row contents match. Conflicting duplicates stop the run for review. Blank IDs are retained with a warning; identical comments are never treated as proof of duplication. The pipeline cannot independently establish that submissions came from distinct students.

```sh
# Manual: after activating the environment above, CSV or TSV
python -m feedback_pipeline data/feedback.csv --output outputs/real

# Existing export with different column headings
python -m feedback_pipeline data/feedback.csv --config config/my_mapping.json --output outputs/real

# Excel: reader is already installed by requirements.txt
python -m feedback_pipeline data/feedback.xlsx --sheet Responses --output outputs/real

# SQLite is opened read-only; a missing database is not created
python -m feedback_pipeline data/feedback.db --table responses --output outputs/real
```

Equivalent Make commands:

```sh
make run INPUT=data/feedback.csv CONFIG= OUTPUT=outputs/real
make run INPUT=data/feedback.csv CONFIG=config/my_mapping.json OUTPUT=outputs/real
make run INPUT=data/feedback.xlsx CONFIG= OUTPUT=outputs/real ARGS='--sheet Responses'
make run INPUT=data/feedback.db CONFIG= OUTPUT=outputs/real ARGS='--table responses'
```

`CONFIG=` disables the demo configuration. For course-specific outcome wording or custom export headers, supply your own configuration instead. Pass additional CLI flags through `ARGS`, including `--min-responses`, `--majority-threshold` and `--include-comments`.

Legacy `.xls` is not supported; export it to `.xlsx` or CSV. Excel inputs require a header row and literal values, without merged headers or formulas. Select `--sheet` explicitly when the workbook has multiple sheets. Database imports currently support SQLite; other databases can supply a CSV export or a future adapter.

Repeated runs replace the three report files in the selected output directory. Input files are never intentionally modified. Use a fresh directory to retain previous results. Store real input under `data/` and reports under `outputs/` (both ignored by Git).

## Git workflow

Track the source code, tests, configuration examples, synthetic examples, `pyproject.toml`, `requirements.txt`, `Makefile` and this README. `.gitignore` excludes virtual environments, real data under `data/`, generated reports under `outputs/`, local reference PDFs under `resources/`, environment files and build artifacts. The pipeline does not need the PDFs to run.

For the first commit in a new repository:

```sh
git init -b main
git add .gitattributes .gitignore README.md Makefile requirements.txt pyproject.toml feedback_pipeline tests config examples
git diff --cached --stat
git commit -m "Add MCQ-first course feedback pipeline"
git remote add origin <your-repository-url>
git push -u origin main
```

If the repository is already initialized, skip `git init`. If `origin` is already configured, skip `git remote add`. Replace `<your-repository-url>` with your Git repository URL. The commands above do not run automatically as part of setup or analysis.

## Input fields

| Fields | Meaning |
|---|---|
| `course_code`, `semester` | Required offering identifiers |
| `section`, `instructor` | Optional additional grouping keys; distinct values produce distinct reports |
| `course_name` | Optional display name; must be consistent within an offering |
| `response_id` | Optional stable anonymous submission ID for deduplication |
| `enrollment` | Optional positive integer, consistent within the offering, used for response rate |
| `year`, `program`, `course_category`, `initial_interest` | Student context, retained for future analysis but not currently used to weight or segment results |
| `co_01`, `co_02`, ... | Course-specific outcome responses, preserving form order |
| `teaching_q01` ... `teaching_q22` | Section 3 questions in the exact order supplied |
| `overall_q01` ... `overall_q04` | Section 4 questions in the exact order supplied |
| `comment_challenges`, `comment_suggestions`, `comment_additional` | Written responses |
| Other `comment_*` fields | Additional comment boxes, e.g. `comment_exam_difficulty` |

Use consistent course codes, semester spellings, instructor names and section names. These are treated as exact identifiers, not fuzzy-matched. Enrollment must refer to the **same grouped offering**; e.g. use section enrollment for a section-specific report. Multi-instructor response structures need a deliberate mapping to avoid counting one student multiple times in a course-wide result.

### Column and value mapping

`config/column_mapping.example.json` illustrates mapping the original header text to internal IDs. Replace its example source headers with the exact headers in your export, and remove mappings for absent columns. Extra unmapped columns are ignored with a warning; no names or unrelated columns are included in reports. Map every survey field you intend to analyze.

For text responses, the pipeline accepts case and whitespace variations of the form's categories. It does **not** guess what numeric survey codes mean. If the export uses numbers, explicitly configure them after checking its codebook:

```json
{
  "columns": {"Workload answer": "teaching_q15"},
  "values": {
    "teaching_q15": {
      "1": "Strongly Agree",
      "2": "Agree",
      "3": "Neutral",
      "4": "Disagree",
      "5": "Strongly Disagree"
    }
  }
}
```

That numeric mapping is illustrative, not an assumption about the college's database.

`config/example.json` supplies the six Distributed Systems outcome labels in the user's supplied form order. Add labels for each course. Outcome numbering is not interchangeable across courses. If the form changes outcome order between semesters, analyze those exports separately with the correct configuration.

### Question reference

| ID | Form item |
|---|---|
| `teaching_q01` | Adequate syllabus coverage |
| `teaching_q02` | Clear and effective explanations |
| `teaching_q03` | Effective teaching methods |
| `teaching_q04` | Stimulation of interest |
| `teaching_q05` | Effective discussions |
| `teaching_q06` | Suitable pace and time on topics |
| `teaching_q07` | Connections between topics |
| `teaching_q08` | Class coverage enabled assignments/projects |
| `teaching_q09` | Efficient use of class time |
| `teaching_q10` | Instructor knowledge |
| `teaching_q11` | Respect and approachability |
| `teaching_q12` | Responsiveness |
| `teaching_q13` | Timely and accessible resources/assignments |
| `teaching_q14` | Suitable assignment difficulty |
| `teaching_q15` | Manageable workload |
| `teaching_q16` | Suitable exam/quiz difficulty |
| `teaching_q17` | Timely return of marked work |
| `teaching_q18` | Marking explanations/rubrics |
| `teaching_q19` | Sufficient project time |
| `teaching_q20` | Clear initial grading policy |
| `teaching_q21` | Assessment weights remained stable |
| `teaching_q22` | Fair and objective evaluation |
| `overall_q01` | Overall instructor rating |
| `overall_q02` | Overall course rating |
| `overall_q03` | Satisfaction with topics and scope (agreement scale) |
| `overall_q04` | Overall TA rating |

## Statistical and summary rules

- Agreement questions: positive = Agree + Strongly Agree; neutral = Neutral; negative = Disagree + Strongly Disagree.
- Rating questions: positive = Good + Very Good; neutral = Average; negative = Below Average + Poor.
- Percentages use applicable answers to that individual question. NA (`NA`, `N/A`, `Not Applicable`) and blank answers are counted separately, excluded from this denominator, and never converted to a neutral or zero score.
- Invalid answers fail validation with a row number and field ID; they are not silently dropped. Empty rows are skipped. Blank course identifiers, duplicate headers and malformed CSV rows fail validation.
- Default minimum for a claim: **5 applicable responses to that question**. This is a configurable reporting rule, not a statistical confidence guarantee or anonymity guarantee.
- A majority requires **strictly more than 50%**, not 50%. You can set a stricter `--majority-threshold 0.6`, which requires strictly more than 60%.
- Summary selection: overall course positive percentage, strongest majority strength, and up to two strongest majority concerns. If there is no majority concern, report the strongest mixed item when both positive and negative shares are at least 25%. Full evidence is retained even when a concern does not fit in the concise summary.
- A majority reporting one outcome below 60% can appear as an explicitly **self-assessed** concern. Outcomes remain category distributions: no midpoint averages and no claim of measured attainment.
- Low sample counts suppress consensus summaries. Unknown enrollment is reported as an unknown response rate. No statistical significance or population-representativeness claim is made.
- Suggested changes are explicit **possible improvements**, based on question wording, not invented requests from students. A negative pace or difficulty response does not establish direction (too fast versus too slow, too easy versus too hard).
- All summaries are deterministic templates. Every statistical claim includes the supporting question IDs, and the evidence contains the numerator and denominator. There is no course-wide average that mixes unrelated questions or double-counts students across questions.

```sh
python3 -m feedback_pipeline examples/synthetic_feedback.csv --config config/example.json --min-responses 8 --majority-threshold 0.6 --output outputs/stricter
```

## Written feedback

The 3–4 comment fields provide context but are not a substitute for the MCQ distributions. This version reports how many respondents wrote comments; they do not change the statistical summary. To include comments for **local human review**:

```sh
python3 -m feedback_pipeline data/feedback.csv --include-comments --output outputs/review
```

Raw text can contain names or other identifying details. This optional export does not automatically anonymize comment text; anonymous response IDs alone do not make the comments anonymous. No comments are exported by default, and no data is sent to a model.

A later stage can redact comments, extract themes with supporting evidence, count each respondent once per theme and add context to the existing MCQ summary. That stage should preserve minority concerns, distinguish complaints from confirmed facts and require review of sensitive allegations. A website/dashboard and external database adapters are also future additions, not implemented features.

## Verification

```sh
# Manual, after activating .venv
python -m unittest discover -s tests -v

# Or create/install the environment if needed and run the same suite
make test
```

Tests cover valid denominators, 50/50 disagreement, low samples, outcome bands, explicit numeric mappings, duplicate handling, offering isolation, comment privacy, CSV/XLSX/SQLite ingestion and end-to-end report generation. Excel tests run when the optional reader is installed. The tiny workbook used in the adapter test is a temporary programmatic test fixture, not a user-facing workbook.
