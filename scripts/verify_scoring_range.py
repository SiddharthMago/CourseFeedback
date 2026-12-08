"""Scoring verification using synthetic responses and optional cached extractions.

This script cannot call a model API. Cache misses fail rather than spend tokens.
"""

import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from test_scoring import FIELDS, SCENARIOS, records, run_scenario
from feedback_pipeline.analyze import analyze
from feedback_pipeline.cli import write_reports
from feedback_pipeline.comments import CommentAnalyzer
from feedback_pipeline.models import GeminiExtractor, ModelError
from feedback_pipeline.scoring import SCORING_VERSION


class CachedOnlyGemini:
    name = 'gemini'
    model = GeminiExtractor.model
    calls = 0

    def extract(self, segments):
        raise ModelError('Required Gemini cache entries are missing. This verifier never makes API calls; populate the cache with the multitheme synthetic example first, or omit --cached-model.')


def cached_case(n, cache_dir):
    with (ROOT / 'examples/multitheme_synthetic.csv').open() as handle:
        texts = [row['comment_challenges'] for row in csv.DictReader(handle)]
    # Independently reviewed sentiment labels for the synthetic comments:
    # +practical/-workload; +workload; +practical/-workload; no feedback;
    # -grading; -deadlines; suggestion only; +pacing/-clarity.
    sentiments = [Fraction(0), Fraction(1), Fraction(0), None, Fraction(-1), Fraction(-1), None, Fraction(0)]
    rows = records(n)
    for i, row in enumerate(rows):
        row['comment_challenges'] = texts[i % len(texts)]
    extractor = CachedOnlyGemini()
    analyzer = CommentAnalyzer(extractor, cache_dir=cache_dir)
    result = analyze(list(rows[0]), rows, comment_analyzer=analyzer)
    score = result['courses'][0]['scoring']
    sentiment_sum = sum((sentiments[i % 8] or Fraction(0)) for i in range(n))
    evaluative = sum(sentiments[i % 8] is not None for i in range(n))
    participation = Fraction(evaluative, n)
    mean_sentiment = sentiment_sum / evaluative if evaluative else Fraction(0)
    expected_multiplier = min(Fraction(1), 5 * participation)
    expected_delta = expected_multiplier * mean_sentiment
    expected_final = Fraction(4) + expected_delta
    assert abs(score['comment_adjustment'] - float(expected_delta)) < 1e-12
    assert abs(score['overall_score_out_of_5'] - float(expected_final)) < 1e-12
    assert score['status'] == 'provisional'  # Grading concerns require review.
    assert score['comments']['evaluative_respondents'] == sum(sentiments[i % 8] is not None for i in range(n))
    assert abs(score['comments']['participation_multiplier'] - float(expected_multiplier)) < 1e-12
    assert extractor.calls == 0
    return {'scenario': 'cached_comment_classifications', 'responses': n, 'status': score['status'],
            'expected_overall_score': float(expected_final), 'actual_overall_score': score['overall_score_out_of_5'],
            'expected_comment_adjustment': float(expected_delta), 'actual_comment_adjustment': score['comment_adjustment'],
            'evaluative_commenters': evaluative, 'substantive_commenters': result['courses'][0]['comment_analysis']['substantive_commenting_respondents'],
            'participation_fraction': float(participation), 'mean_sentiment': float(mean_sentiment),
            'participation_multiplier': score['comments']['participation_multiplier']}, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cached-model', action='store_true')
    parser.add_argument('--cache-dir', type=Path, default=ROOT / '.cache/comments')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/scoring-verification')
    args = parser.parse_args()
    checks = []
    for n in range(5, 51):
        for scenario in SCENARIOS:
            row, _ = run_scenario(n, scenario)
            checks.append(row)
    cached_checks = []
    cached_results = {}
    if args.cached_model:
        try:
            for n in range(5, 51):
                row, result = cached_case(n, args.cache_dir)
                cached_checks.append(row)
                if n in {5, 10, 25, 50}:
                    cached_results[n] = result
        except ModelError as exc:
            parser.exit(2, str(exc) + '\n')
    args.output.mkdir(parents=True, exist_ok=True)
    details = {'scoring_policy_version': SCORING_VERSION, 'course_count_per_case': 1, 'response_counts': list(range(5, 51)),
               'scenarios_per_count': len(SCENARIOS), 'synthetic_cases_passed': len(checks),
               'cached_model_cases_passed': len(cached_checks), 'api_requests': 0,
               'synthetic_checks': checks, 'cached_model_checks': cached_checks}
    (args.output / 'verification.json').write_text(json.dumps(details, indent=2) + '\n')
    with (args.output / 'verification.csv').open('w', newline='') as handle:
        fields = list(dict.fromkeys(k for row in checks + cached_checks for k in row))
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(checks + cached_checks)
    lines = ['# Scoring verification', '',
             f'- One course per case; every response count from 5 through 50.',
             f'- {len(SCENARIOS)} scenarios per count: **{len(checks)} synthetic cases passed**.',
             f'- **{len(cached_checks)} cached live-Gemini cases passed**; no new model API calls.',
             '- Expected values were checked with independent rational arithmetic and reviewed cached comment classifications.',
             '', '| Responses | Synthetic cases passed | Cached model cases passed |', '|---:|---:|---:|']
    for n in range(5, 51):
        lines.append(f'| {n} | {len(SCENARIOS)} | {1 if args.cached_model else 0} |')
    lines += ['', 'Scenarios: ' + ', '.join(SCENARIOS) + '.', '',
              'This validates scoring and report integration for the tested cases; it does not establish perfect model interpretation on unseen feedback.']
    (args.output / 'verification.md').write_text('\n'.join(lines) + '\n')
    for n, result in cached_results.items():
        write_reports(result, args.output / f'cached-model-{n:02}-responses')
    # These are independent test cases, not 46 offerings in one survey export.
    if cached_checks:
        comparison = ['# Cached-model scoring comparison', '',
                      'Each row is an independent one-course test with a 4.00/5 MCQ base and cached comment classifications. Comment influence is capped at ±1.0 and reaches full strength at 20% evaluative participation. Grading concerns make these scores provisional pending review. The repeated synthetic patterns test arithmetic, not real-world class distributions.', '',
                      '| Responses | Evaluative commenters | Participation | Mean sentiment | Comment adjustment | Final score /5 | Expected score /5 |',
                      '|---:|---:|---:|---:|---:|---:|---:|']
        for row in cached_checks:
            comparison.append(f"| {row['responses']} | {row['evaluative_commenters']} | {100 * row['participation_fraction']:.1f}% | {row['mean_sentiment']:+.4f} | {row['actual_comment_adjustment']:+.4f} | {row['actual_overall_score']:.4f} | {row['expected_overall_score']:.4f} |")
        (args.output / 'scoring_comparison.md').write_text('\n'.join(comparison) + '\n')
    print(f'PASS: {len(checks)} synthetic cases, {len(cached_checks)} cached model cases, 0 API calls.')
    print(f'Reports: {args.output.resolve()}')


if __name__ == '__main__':
    main()
