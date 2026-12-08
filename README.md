# Course Feedback Analysis

Analyze course feedback from CSV, Excel or SQLite exports. The pipeline combines multiple-choice ratings and written comments into a course summary and a student feedback score out of 5.

Each result includes question-level distributions, comment-theme counts and supporting excerpts. Responses are grouped by course, semester, section and instructor.

## Requirements

- Python 3.10 or later.
- GNU Make for the Make commands on macOS/Linux.
- The packages listed in `requirements.txt` for Excel input.
- A Google API key and internet access when using the Gemini comment-analysis service.

CSV/TSV, SQLite, scoring and offline comment classification use the Python standard library. Run commands from the repository root.

## Setup and run

### Manual commands

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

python -m feedback_pipeline examples/synthetic_feedback.csv \
  --config config/example.json --output outputs/demo
```

Use `.venv/bin/python` instead of `python` to run without activating the environment. Use `deactivate` to leave the activated environment.

### Make commands

```sh
make install
make run
make test
```

`make run` creates `.venv` and installs requirements when needed. It uses the synthetic example and offline comment classification by default. `make help` lists all targets. Make invokes the environment's Python directly, so activation is unnecessary.

Override input paths and processing options as needed:

```sh
make run INPUT=data/feedback.csv CONFIG=config/my_mapping.json OUTPUT=outputs/results
```

`PYTHON` and `VENV` can also be overridden. Set `CONFIG=` when no configuration file is required. Additional command-line options are passed through `ARGS`.

To remove generated reports, Python bytecode, test artifacts and build outputs:

```sh
make clean
```

This removes `outputs/`, so save any reports you want to retain first. Input data, `.env`, virtual environments and `.cache/` are preserved; cached comment extractions remain available for reuse.


## Comment analysis

| Mode | Behavior |
|---|---|
| `rules` | Local keyword-based classification; default, with no key or network required. Findings require review. |
| `gemini` | Structured theme extraction through the Gemini 3.1 Flash-Lite API. |
| `off` | Rating-based analysis without comment interpretation; the score basis is labelled `mcq_only`. |

To configure the external service, obtain a key from the [Google API key console](https://aistudio.google.com/api-keys), copy `.env.example` to `.env`, and set `GEMINI_API_KEY`. Use a free-tier project with billing disabled. Existing environment variables take precedence over `.env`.

```sh
cp .env.example .env
# Set GEMINI_API_KEY inside .env.

# Manual
python -m feedback_pipeline examples/synthetic_feedback.csv \
  --config config/example.json --comments gemini --allow-remote-comments \
  --output outputs/results

# Make
make run COMMENTS=gemini OUTPUT=outputs/results ARGS='--allow-remote-comments'
```

Remote processing requires `--allow-remote-comments`. Only comment segments are sent; spreadsheet rows, demographic fields and rating records are not uploaded. Common identifiers are masked, and additional names or identifiers can be supplied through `redact_terms`. Masking is best-effort and does not guarantee anonymity. Confirm that external processing is appropriate for the data. The provider's [data usage and pricing terms](https://ai.google.dev/gemini-api/docs/pricing) apply to submitted comments.

Requests use bounded retries, a default cap of 20 attempts per run and a minimum interval of 12 seconds. Quotas depend on the API project. Completed extractions are cached under `.cache/comments/`; repeated text can reuse its extraction while remaining separately counted for each respondent. A service error stops the run without replacing existing reports.

## Input format

Each row represents one survey response for one course offering. Use `examples/template.csv` as a starting point.

| Field | Purpose |
|---|---|
| `course_code`, `semester` | Required offering identifiers; may also be provided as configuration defaults. |
| `course_name` | Optional display name, consistent within an offering. |
| `section`, `instructor` | Optional grouping fields. Different values produce separate results. |
| `response_id` | Stable anonymous submission identifier used for deduplication. |
| `enrollment` | Optional offering enrollment, used to calculate response rate. |
| `year`, `program`, `course_category`, `initial_interest` | Student context; these fields do not change score weights. |
| `teaching_q01`–`teaching_q22` | Teaching and assessment questions in form order. |
| `overall_q01`–`overall_q04` | Overall instructor, course, scope and TA ratings. |
| `co_01`, `co_02`, … | Course-specific outcome responses. |
| `comment_challenges`, `comment_suggestions`, other `comment_*` fields | Written feedback. |

Supported files are `.csv`, `.tsv`, `.xlsx`, `.db`, `.sqlite` and `.sqlite3`. Excel input needs a header row and literal values. Use `--sheet` when the workbook has multiple sheets. SQLite is opened read-only and requires `--table`. Other database systems can export CSV/TSV.

```sh
python -m feedback_pipeline data/feedback.xlsx --sheet Responses \
  --config config/my_mapping.json --output outputs/results

make run INPUT=data/feedback.xlsx CONFIG=config/my_mapping.json \
  OUTPUT=outputs/results ARGS='--sheet Responses'

make run INPUT=data/feedback.db CONFIG=config/my_mapping.json \
  OUTPUT=outputs/results ARGS='--table responses'
```

### Column mapping and validation

The official question wording is recognized with whitespace, punctuation and numbered-prefix variations. Use `config/column_mapping.example.json` to map other headings to canonical fields. `config/official_form.example.json` includes the Distributed Systems outcome wording; configure exact outcomes for other courses.

```json
{
  "defaults": {"course_code": "CS3.401", "semester": "Monsoon 2026"},
  "columns": {
    "Workload answer": "teaching_q15",
    "Exam remarks": "comment_exam_difficulty"
  },
  "ignore_columns": ["Internal export status"],
  "redact_terms": ["Name to mask"],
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

Numeric mappings must match the export's codebook; the example does not imply that a particular numeric direction is used by the college. Defaults fill absent metadata columns. Blank identifiers in existing columns still fail validation.

Validate an export before processing:

```sh
make validate INPUT=data/feedback.xlsx CONFIG=config/my_mapping.json ARGS='--sheet Responses'

python -m feedback_pipeline data/feedback.xlsx --sheet Responses \
  --config config/my_mapping.json --validate-only
```

Validation makes no service calls and writes no reports. Unknown columns must be mapped or explicitly ignored. Duplicate headers, conflicting mappings, invalid answers and conflicting duplicate submissions stop processing. Common identifying columns are excluded from reports; student names can be used locally for masking. Identical submissions with the same response ID are retained once. Missing IDs generate a warning because repeat submissions cannot be reliably identified.

Use consistent identifiers and the correct enrollment for each grouped offering. Course-outcome numbering must match that course's form; it is not interchangeable across courses.

## Processing and summaries

1. Import, standardize and validate the responses.
2. Group offerings and remove confirmed duplicate submissions.
3. Calculate each question's answer distribution. NA and missing responses are counted separately and excluded from applicable-response percentages.
4. Mask identifiers in comments, split long text with overlap, and retrieve cached extractions where available.
5. Extract positive, negative, suggestion and neutral themes. Every finding must have a supporting quote present in its source segment.
6. Count each respondent once per theme and stance, retain contrasting views, and link themes with relevant rating questions.
7. Assemble a concise summary, calculate the score and export the evidence.

For agreement questions, Agree/Strongly Agree are positive and Disagree/Strongly Disagree are negative. For rating questions, Good/Very Good are positive, Average is neutral, and Below Average/Poor are negative.

Summary claims require five applicable responses by default. A majority means strictly more than 50%; mixed findings require at least 25% positive and 25% negative responses. Recurring comment themes require two respondents to enter the summary by default; single-person concerns remain in the evidence. No-feedback responses are not positive votes. Grading concerns are attributed as reported perceptions and flagged for review.

Comments can support, differ from or add context to the ratings. Supporting quotes establish traceability but do not guarantee correct interpretation. Review excerpts for negation, sarcasm, multilingual feedback and sensitive allegations. Keyword classification has limited language coverage.

## Scoring

The **student feedback score** is out of 5. Agreement answers receive 5 through 1 points from Strongly Agree to Strongly Disagree. Overall ratings receive 5 through 1 points from Very Good to Poor. NA and missing answers receive no points and do not enter the mean.

Question means are averaged equally within each dimension:

| Dimension | Weight | Questions |
|---|---:|---|
| Content and scope | 20% | teaching_q01, teaching_q07, overall_q03 |
| Teaching and support | 25% | teaching_q02–q05, teaching_q09–q13 |
| Workload and practical learning | 20% | teaching_q06, q08, q14, q15, q19 |
| Assessment | 20% | teaching_q16–q18, teaching_q20–q22 |
| Overall course rating | 15% | overall_q02 |

Each scored question appears in one dimension. Instructor and TA ratings are reported separately. Course outcomes have a separate ordinal self-assessment index, with the highest band scored 5 and the lowest 1. It is not measured percentage attainment and does not enter the course score.

```text
M = weighted MCQ score
s_i = (positive themes - negative themes) / (positive themes + negative themes)
p = evaluative commenting respondents / total respondents

comment adjustment = min(1, p / 0.20) × mean(s_i)
final score = clip(M + comment adjustment, 1, 5)
```

Comment influence is capped at **±1.0** and reaches full strength at **20% evaluative participation**. Below 20%, it scales proportionally. Each commenting respondent has equal influence, regardless of comment length. Repeated themes count once per respondent and stance. Suggestions, neutral observations and blank/no-feedback comments are excluded from sentiment. Balanced positive and negative themes produce zero sentiment. No evaluative comments means zero adjustment.

For example, an MCQ score of 3.80, 20% evaluative participation and average sentiment of −0.60 gives **3.20/5**. All calculations retain full precision; displayed scores use two decimal places. Reports distinguish the calculated adjustment from the adjustment applied after clipping at 1 or 5.

### Coverage and score status

Each question needs five applicable responses by default. Coverage is calculated within dimensions and combined using the dimension weights:

- **Question coverage:** eligible questions divided by expected questions. Unanimously NA questions are excluded from the expected count; missing or absent questions are not.
- **Response coverage:** applicable answers divided by total respondents minus NA answers for each question, then averaged within dimensions.
- **Available:** every dimension has a score and both coverage measures reach 80%.
- **Provisional:** both reach 50%, but either is below 80%; flagged, unclassified or heuristic comment evidence also requires review.
- **Withheld:** too few respondents, coverage below 50%, or a dimension without an eligible score. Dimension weights are not silently redistributed.

These are reporting thresholds, not statistical confidence guarantees. The score reflects respondents' experiences and is not an objective measure of course quality. Detailed means, weights, participation, sentiment and status reasons are retained in `evidence.json`.

## Reports

| File | Contents |
|---|---|
| `summaries.csv` | Course summary, MCQ score, comment adjustment, final score, status and coverage. |
| `summaries.md` | Readable summary and score table with data-quality notes. |
| `evidence.json` | Question distributions, scoring calculations, themes, supporting excerpts and reporting policy. |
| `comment_themes.csv` | Theme counts, participation denominators and review indicators. |
| `comment_review.csv` | Supporting excerpts, unclassified text and flagged items for review. |

Successful runs replace these files in the selected output directory. Use separate directories to retain results. `--include-comments` additionally stores unmasked comments in the local evidence JSON; it is disabled by default. Redacted excerpts may still contain identifying information.

Keep real input under `data/`, results under `outputs/`, credentials in `.env` and cached extractions under `.cache/`. These directories/files are excluded by `.gitignore`.

## Examples and tests

All example data is synthetic:

- `synthetic_feedback.csv`: two courses, standard field IDs and a duplicate submission.
- `official_form_synthetic.csv`: full official question headings.
- `multitheme_synthetic.csv`: praise, concerns, suggestions and mixed opinions; its partial rating fields are insufficient for a complete course score.
- `template.csv`: empty input template.

```sh
make demo-data
make test
make verify-scoring

# Optional: requires cached multitheme comment extractions; makes no API calls.
make verify-scoring-cached
```

Equivalent manual verification commands:

```sh
python -m unittest discover -s tests -q
python scripts/verify_scoring_range.py
python scripts/verify_scoring_range.py --cached-model
```

The suite covers imports, mappings, deduplication, response denominators, comment evidence, failure handling, scoring and report generation. Scoring verification checks **35 scenarios at every response count from 5 to 50**: 1,610 one-course cases with independently calculated expected values. Cases include missing/NA responses, mixed sentiment, participation thresholds, repeated comments, score clipping and coverage boundaries.

Optional cache-only verification adds 46 checks and never requests new extractions. Caches are not committed. Verification reports are written to `outputs/scoring-verification/`, including the pass matrix, expected/actual values and participation-aware score table. Run `python -m feedback_pipeline --help` for all processing options.
