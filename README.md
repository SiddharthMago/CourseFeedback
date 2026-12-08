# Course feedback pipeline

A course feedback pipeline combining MCQ ratings with the themes in written comments. Each course offering produces one feedback statement, complete rating distributions, comment-theme counts and supporting evidence.

MCQ calculations and final summary wording are deterministic. Comments can be classified by **Gemini 3.1 Flash-Lite through Google's free API tier**, or by a limited offline keyword classifier for testing without a key. There are no local model weights, model downloads or model RAM requirements. Nothing is sent online unless Gemini is explicitly selected and remote processing is permitted.

## Setup and run

Python 3.10 or later is required. Run all commands from the repository root. The Make commands require GNU Make (the version included with macOS works) and use a Unix-style virtual environment layout, suitable for macOS/Linux.

`requirements.txt` installs the tested Excel reader, `openpyxl==3.1.5`. CSV/TSV, SQLite and the Gemini REST client otherwise use the Python standard library. The package runs directly from the repository; an editable package installation is not required.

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

`make run` uses `COMMENTS=rules` by default: a reproducible, offline **keyword heuristic**, not a language model. Its limited language/negation coverage makes it a smoke-test/review mode. Use Gemini for richer interpretation, then review its evidence before publishing results. `COMMENTS=off` preserves MCQ-only analysis.

### Enable the free model

1. Create a free API key in [Google AI Studio](https://aistudio.google.com/api-keys). Use a **free-tier project without billing enabled**. A paid chatbot subscription is not needed.
2. Copy `.env.example` to `.env` and set `GEMINI_API_KEY` inside `.env`, or export that environment variable. `.env` is ignored by Git. Existing environment variables take precedence over the file.
3. Run with an explicit remote-processing opt-in:

```sh
cp .env.example .env
# Edit .env locally: GEMINI_API_KEY=your-key

# Manual (after environment setup)
python -m feedback_pipeline examples/synthetic_feedback.csv \
  --config config/example.json --comments gemini --allow-remote-comments \
  --output outputs/gemini-demo

# Equivalent Make command
make run COMMENTS=gemini OUTPUT=outputs/gemini-demo ARGS='--allow-remote-comments'
```

Google documents free input/output for this model, but quotas and availability depend on your project/region and can change. The client cannot determine a key's billing tier: keeping billing disabled on the API project is what prevents paid usage. There is **no automatic model substitution or paid fallback**. The default maximum is 20 actual API attempts per run (including retries), with 12 seconds between calls. This interval is a conservative configurable starting point, not a promise about your actual quota. Check your project's rate limits and adjust `--api-interval` if needed.

On 429/temporary service errors, the client makes bounded retries. If quota remains unavailable, the run fails explicitly; it never silently substitutes an incomplete or offline result. Completed, validated extractions are cached locally so rerunning can resume. Long comments are split with overlap rather than truncated; identical text is extracted once but still counted separately for each respondent. Outputs are written only after all course analyses succeed; existing report files remain unchanged on a model failure.

**Data handling:** only best-effort-redacted comment segments are sent to Gemini, not the spreadsheet, demographics or MCQ records. Common emails, phone numbers, roll IDs, URLs and explicitly supplied names are masked. This is not guaranteed anonymization. Google's free tier may use submitted content to improve its products, so confirm that hosted processing is appropriate for the college data before enabling it. Add names/identifiers to `redact_terms` in your config when necessary. The opt-in flag is required even when an API key exists.

Provider references: [pricing and free-tier data usage](https://ai.google.dev/gemini-api/docs/pricing), [project rate limits](https://ai.google.dev/gemini-api/docs/rate-limits), [structured JSON outputs](https://ai.google.dev/gemini-api/docs/structured-output), [REST API](https://ai.google.dev/api/generate-content).

### Demo and outputs

`examples/synthetic_feedback.csv` contains **synthetic data**, two courses and one deliberately repeated response. `examples/official_form_synthetic.csv` uses the full official question text supplied for this project (also synthetic data). Neither contains actual student feedback.

`examples/multitheme_synthetic.csv` exercises mixed opinions, suggestions, a grading concern, a no-feedback response and negation. To inspect model behavior on this fixture:

```sh
make run INPUT=examples/multitheme_synthetic.csv CONFIG= COMMENTS=gemini \
  OUTPUT=outputs/multitheme-demo ARGS='--allow-remote-comments'
```

Output files:

- `summaries.csv`: one row per offering, suitable for opening in Excel.
- `summaries.md`: readable summary table and data-quality notes.
- `evidence.json`: complete MCQ distributions, comment themes with redacted supporting excerpts, claim-to-evidence links, reporting policy and warnings. Original response IDs are not exported.
- `comment_themes.csv`: all theme/stance counts, including minority themes that do not fit in the summary, with all-respondent and commenting-respondent denominators.
- `comment_review.csv`: supporting redacted excerpts, unclassified comment segments and items requiring review. Excerpts remain potentially sensitive despite best-effort masking.

To regenerate the example and empty import template:

```sh
python examples/make_demo.py
# Or:
make demo-data
```

## Import your data

One row represents one response to one course offering. Start from `examples/template.csv`, or map an existing export's headers. `course_code` and `semester` must be supplied as columns or configuration defaults. At least one recognized MCQ or comment column is required; partial and comment-only surveys are supported. Omitted rating columns are listed in `absent_rating_columns` in the evidence file.

**Before using an official export**, validate it without model calls or report writes:

```sh
make validate INPUT=data/feedback.xlsx CONFIG=config/my_mapping.json ARGS='--sheet Responses'
# Equivalent manual command
python -m feedback_pipeline data/feedback.xlsx --config config/my_mapping.json --sheet Responses --validate-only
```

The supplied full question wording is recognized automatically, including whitespace, punctuation and numbered-prefix variations. Course outcomes use the wording in `outcome_labels`; they must match the course's form order. Use `config/official_form.example.json` for the supplied Distributed Systems form and add other courses' exact outcome wording. Outcome numbering is not inferred from arbitrary free text.

Try the official-header fixture:

```sh
make run INPUT=examples/official_form_synthetic.csv CONFIG=config/official_form.example.json OUTPUT=outputs/official-demo
```

Actual college export column names and numeric encodings have not been supplied. Different or ambiguous headings **require explicit mapping**. Validation stops on unknown columns so questions/comments cannot be silently ignored. Explicitly unrelated columns can be listed in `ignore_columns`. Common identifying columns (Student Name, Email Address, Roll Number, etc.) are ignored as reporting fields; student names are used locally for comment masking. An identifier intended for deduplication must be explicitly mapped to `response_id`.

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

For combined model analysis on real data:

```sh
make run INPUT=data/feedback.xlsx CONFIG=config/my_mapping.json OUTPUT=outputs/real \
  COMMENTS=gemini ARGS='--sheet Responses --allow-remote-comments'
```

Legacy `.xls` is not supported; export it to `.xlsx` or CSV. Excel inputs require a header row and literal values, without merged headers or formulas. Select `--sheet` explicitly when the workbook has multiple sheets. Database imports currently support SQLite; other databases can supply a CSV export or a future adapter.

Repeated successful runs replace the five report files in the selected output directory. Use a fresh directory to retain previous results. Real input belongs under `data/`, reports under `outputs/`, and extraction caches under `.cache/comments/`; all are ignored by Git. Cache files contain redacted excerpts and still need appropriate local handling. Use `--no-cache` to disable disk caching.

## Git workflow

Track source code, tests, configuration examples, synthetic examples, `.env.example`, `pyproject.toml`, `requirements.txt`, `Makefile` and this README. `.gitignore` excludes virtual environments, real data under `data/`, generated reports under `outputs/`, model caches under `.cache/`, local reference PDFs under `resources/`, environment files and build artifacts. The pipeline does not need the PDFs to run. Make targets never commit or push changes.

For the first commit in a new repository:

```sh
git init -b main
git add .gitattributes .gitignore .env.example README.md Makefile requirements.txt pyproject.toml feedback_pipeline tests config examples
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

`config/column_mapping.example.json` illustrates mapping the original header text to internal IDs. Replace its example source headers with the exact headers in your export, and remove mappings for absent columns. Duplicate mappings fail validation. Extra unmapped columns fail validation unless explicitly ignored; no unrelated identifying columns are included in reports.

If a file is exported for just one course and omits its identifiers, supply defaults. For example:

```json
{
  "defaults": {"course_code": "CS3.401", "semester": "Monsoon 2026"},
  "columns": {"Instructor remarks": "comment_instructor", "Exam remarks": "comment_exam_difficulty"},
  "ignore_columns": ["Internal export status"],
  "redact_terms": ["Name to mask"]
}
```

Defaults fill absent metadata columns; blank identifiers in an existing column still fail validation. Multiple generically named comment boxes must be given distinct headers or explicitly mapped to distinct `comment_*` fields. Duplicate input headers fail rather than overwrite a response silently.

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
- Summary selection: overall course positive percentage, strongest majority strength with less than 25% negative answers, and up to two strongest majority concerns. If there is no majority concern, report the strongest mixed item when both positive and negative shares are at least 25%. A divided item is not repeated as an uncomplicated strength. Full evidence is retained even when a concern does not fit in the concise summary.
- A majority reporting one outcome below 60% can appear as an explicitly **self-assessed** concern. Outcomes remain category distributions: no midpoint averages and no claim of measured attainment.
- Low sample counts suppress consensus summaries. Unknown enrollment is reported as an unknown response rate. No statistical significance or population-representativeness claim is made.
- Suggested changes are explicit **possible improvements**, based on question wording, not invented requests from students. A negative pace or difficulty response does not establish direction (too fast versus too slow, too easy versus too hard).
- All summaries are deterministic templates. Every statistical claim includes the supporting question IDs, and the evidence contains the numerator and denominator. There is no course-wide average that mixes unrelated questions or double-counts students across questions.

```sh
python3 -m feedback_pipeline examples/synthetic_feedback.csv --config config/example.json --min-responses 8 --majority-threshold 0.6 --output outputs/stricter
```

## Written feedback

Every recognized `comment_*` field participates. The pipeline masks common identifiers, splits long comments, classifies positive/negative/suggestion/neutral points, and verifies that each finding includes a verbatim excerpt from its source segment. Unknown theme IDs, invented quotes, duplicate IDs, omitted segments, blocked responses and truncated model output fail validation.

Classification uses a controlled theme vocabulary: workload, deadlines, project time, practical learning, coding/debugging, resource access, pace, grading, rubrics, exams, memorization, relevance, topic coverage, research, guest lectures, teaching clarity, engagement and support. `other` preserves meaningful points outside these themes for review rather than inventing a new unsupported generalization. The model does not generate the final prose or calculate statistics. Quote validation verifies grounding, **not that the model interpreted the quote correctly**.

Counting and synthesis rules:

- Count a respondent once per theme and stance across all comment boxes, overlapping chunks and repeated phrases. One respondent may express both positive and negative views on a theme; both remain visible.
- Identical comments from different respondents still count as separate support. Reusing their extraction only saves API calls.
- Blank comments and explicit no-feedback responses do not count as positive votes. A majority of commenters is not automatically a majority of all respondents.
- Default summary recurrence threshold: two respondents (`--min-comment-mentions`). Comment statements give `n/total respondents`; all themes, including one-person concerns, remain in evidence.
- The concise summary appends up to three recurring non-neutral comment themes to the MCQ summary, retaining a positive theme when available. Themes outside this selection remain in the theme table/review file. Low course response counts suppress comment consensus prose but retain evidence.
- Related MCQ links indicate whether comments are broadly consistent, differ from an MCQ majority, or merely add context. This is an item-level comparison, not a combined score or proof of contradiction: a comment about deadline clustering can coexist with a positive overall workload rating.
- Suggestions are kept separate from negative experiences. Grading allegations are attributed as perceptions and flagged for review, never asserted as established misconduct.
- Unclassified segments and possible instructions embedded in comments are listed for review. Instructions in comments are treated as data, not agent instructions. No model tools or code execution are enabled.

For additional **raw** comments in the local evidence JSON:

```sh
python3 -m feedback_pipeline data/feedback.csv --include-comments --output outputs/review
```

This option exports the original text without masking; it is off by default. Normal comment analysis still exports best-effort-redacted supporting quotes and review excerpts, which can contain residual identifying information.

Useful controls:

| Option | Default | Purpose |
|---|---|---|
| `--comments rules/gemini/off` | `rules` | Offline heuristic, free-tier API, or MCQ-only |
| `--min-comment-mentions` | 2 | Recurrence required for a theme to enter prose |
| `--batch-size` | 5 | Up to 10 unique comment segments per API call |
| `--max-api-requests` | 20 | Actual attempts per run, including retries |
| `--api-interval` | 12 | Minimum seconds between API requests |
| `--cache-dir` | `.cache/comments` | Resume validated extractions |
| `--no-cache` | Off | Disable disk cache |
| `--validate-only` | Off | Validate without model calls/report writes |

No model can guarantee perfect interpretation of arbitrary student language. Review excerpts for negation, sarcasm, multilingual feedback and sensitive allegations before treating the summary as final. Offline keyword classification is deliberately labelled heuristic. There is no website/dashboard or external database server adapter; databases other than SQLite should export CSV/TSV first.

## Verification

```sh
# Manual, after activating .venv
python -m unittest discover -s tests -v

# Or create/install the environment if needed and run the same suite
make test
```

Tests cover MCQ denominators, 50/50 disagreement, low samples, outcome bands, numeric mappings, duplicates, offering isolation, common identifier masking, grounded quotes, repeated comments, minority/conflicting feedback, caching, retries, quota/authentication failures, request caps, validation-only behavior and import parity across CSV/XLSX/SQLite using the supplied official question text. They use synthetic fixtures and a mocked Gemini transport, never real student data or paid API requests. Excel tests need the installed requirements. A live Gemini integration run additionally requires your API key and quota; unit/adapter tests alone do not establish model interpretation quality.
