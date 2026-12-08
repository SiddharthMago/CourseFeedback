"""Independent arithmetic oracles for every sample size from 5 through 50."""

import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import random
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from feedback_pipeline.analyze import analyze
from feedback_pipeline.cli import main, write_reports
from feedback_pipeline.comments import CommentAnalyzer
from feedback_pipeline.scoring import DIMENSIONS, score_course
from feedback_pipeline.schema import AGREEMENT, RATING


# Deliberately specified independently of production DIMENSIONS.
GROUPS = [
    (Fraction(20, 100), ['teaching_q01', 'teaching_q07', 'overall_q03']),
    (Fraction(25, 100), [f'teaching_q{i:02}' for i in [2, 3, 4, 5, 9, 10, 11, 12, 13]]),
    (Fraction(20, 100), [f'teaching_q{i:02}' for i in [6, 8, 14, 15, 19]]),
    (Fraction(20, 100), [f'teaching_q{i:02}' for i in [16, 17, 18, 20, 21, 22]]),
    (Fraction(15, 100), ['overall_q02']),
]
FIELDS = [q for _, ids in GROUPS for q in ids]


def answer(points, field):
    return (RATING if field == 'overall_q02' else AGREEMENT)[5 - points]


def records(n, points=4):
    return [dict(response_id=f'SYNTHETIC-{i}', course_code='CS-SCORE', semester='Synthetic term',
                 course_name='Synthetic scoring test', **{q: answer(points, q) for q in FIELDS})
            for i in range(n)]


def oracle_mcq(rows):
    total = Fraction(0)
    for weight, ids in GROUPS:
        means = []
        for q in ids:
            values = []
            for row in rows:
                raw = row.get(q)
                options = RATING if q == 'overall_q02' else AGREEMENT
                if raw in options:
                    values.append(5 - options.index(raw))
            if len(values) >= 5:
                means.append(Fraction(sum(values), len(values)))
        if not means:
            return None
        total += weight * sum(means) / len(means)
    return total


class FixtureExtractor:
    """Known classifications, not an LLM: isolates arithmetic from model variability."""
    name = 'scoring-test-fixture'
    model = 'fixed-fixture-v1'
    calls = 0

    def extract(self, segments):
        self.calls += 1
        items = []
        for segment in segments:
            findings = []
            for phrase in segment['text'].split(';'):
                phrase = phrase.strip()
                if not phrase:
                    continue
                stance, _, theme = phrase.partition(' ')
                if stance.lower() not in {'positive', 'negative', 'suggestion', 'neutral'}:
                    continue
                findings.append(dict(theme=theme, stance=stance.lower(), quote=phrase))
            items.append(dict(segment_id=segment['segment_id'], findings=findings))
        return {'items': items}


def evaluate(rows, comments=True):
    headers = list(dict.fromkeys(k for row in rows for k in row))
    result = analyze(headers, rows, comment_analyzer=CommentAnalyzer(FixtureExtractor()) if comments else None)
    return result['courses'][0], result


SCENARIOS = [
    'all_maximum', 'all_minimum', 'all_neutral', 'all_good',
    'all_positive_comments', 'all_negative_comments', 'mixed_per_student',
    'balanced_per_student', 'one_commenting_student', 'alternating_students',
    'suggestions_only', 'neutral_comments_only', 'repeated_themes',
    'dimension_weights', 'random_mcqs', 'one_missing_question', 'one_all_na_question',
    'missing_dimension', 'all_na_dimension', 'all_missing', 'low_question_samples',
    'partial_coverage', 'sparse_responses', 'eighty_percent_responses',
    'upper_clip', 'lower_clip', 'supplementary_excluded', 'equal_question_weights',
    'duplicate_submissions', 'row_order_invariance', 'disabled_comments', 'comment_only',
    'participation_below_twenty', 'participation_at_or_above_twenty', 'participation_above_twenty',
]


def run_scenario(n, scenario):
    rows = records(n)
    expected_mcq = Fraction(4)
    expected_adjustment = Fraction(0)
    expected_status = 'available'
    use_comments = True
    if scenario == 'all_maximum':
        rows = records(n, 5)
        expected_mcq = Fraction(5)
    elif scenario == 'all_minimum':
        rows = records(n, 1)
        expected_mcq = Fraction(1)
    elif scenario == 'all_neutral':
        rows = records(n, 3)
        expected_mcq = Fraction(3)
    elif scenario in {'all_positive_comments', 'all_negative_comments', 'mixed_per_student', 'balanced_per_student', 'suggestions_only', 'neutral_comments_only', 'repeated_themes', 'upper_clip', 'lower_clip', 'disabled_comments'}:
        text = {
            'all_positive_comments': 'Positive practical_learning',
            'all_negative_comments': 'Negative workload',
            'mixed_per_student': 'Positive practical_learning; Positive teaching_clarity; Negative workload',
            'balanced_per_student': 'Positive practical_learning; Negative workload',
            'suggestions_only': 'Suggestion debugging',
            'neutral_comments_only': 'Neutral workload',
            'repeated_themes': 'Positive practical_learning; Positive practical_learning; Negative workload',
            'upper_clip': 'Positive practical_learning', 'lower_clip': 'Negative workload',
            'disabled_comments': 'Negative workload',
        }[scenario]
        for row in rows:
            row['comment_challenges'] = text
            if scenario == 'repeated_themes':
                row['comment_suggestions'] = text
                row['comment_exam_difficulty'] = text
        if scenario in {'all_positive_comments', 'upper_clip'}:
            expected_adjustment = Fraction(1)
        elif scenario in {'all_negative_comments', 'lower_clip'}:
            expected_adjustment = Fraction(-1)
        elif scenario == 'mixed_per_student':
            expected_adjustment = Fraction(1, 3)
        if scenario in {'upper_clip', 'lower_clip'}:
            expected_mcq = Fraction(5 if scenario == 'upper_clip' else 1)
            for row in rows:
                row.update({q: answer(int(expected_mcq), q) for q in FIELDS})
        if scenario == 'disabled_comments':
            use_comments = False
    elif scenario == 'one_commenting_student':
        rows[0]['comment_challenges'] = 'Positive practical_learning'
        expected_adjustment = min(Fraction(1), Fraction(5, n))
    elif scenario == 'alternating_students':
        for i, row in enumerate(rows):
            row['comment_challenges'] = 'Positive practical_learning' if i % 2 == 0 else 'Negative workload'
        expected_adjustment = Fraction(n % 2, n)
    elif scenario in {'participation_below_twenty', 'participation_at_or_above_twenty', 'participation_above_twenty'}:
        k = (n - 1) // 5 if scenario == 'participation_below_twenty' else (n + 4) // 5
        if scenario == 'participation_above_twenty':
            k = min(n, k + 1)
        for row in rows[:k]:
            row['comment_challenges'] = 'Positive practical_learning'
        expected_adjustment = min(Fraction(1), Fraction(5 * k, n))
    elif scenario == 'dimension_weights':
        for row in rows:
            for (_, ids), points in zip(GROUPS, [5, 4, 3, 2, 1]):
                row.update({q: answer(points, q) for q in ids})
        expected_mcq = Fraction(315, 100)
    elif scenario in {'random_mcqs', 'row_order_invariance'}:
        rng = random.Random(7300 + n)
        for row in rows:
            row.update({q: answer(rng.randint(1, 5), q) for q in FIELDS})
        expected_mcq = oracle_mcq(rows)
        if scenario == 'row_order_invariance':
            rows.reverse()
    elif scenario == 'one_missing_question':
        for row in rows:
            row.pop('teaching_q13')
    elif scenario == 'one_all_na_question':
        for row in rows:
            row['teaching_q16'] = 'Not Applicable'
    elif scenario in {'missing_dimension', 'all_na_dimension'}:
        for row in rows:
            for q in GROUPS[1][1]:
                if scenario == 'missing_dimension':
                    row.pop(q)
                else:
                    row[q] = 'Not Applicable'
        expected_status = 'withheld'
    elif scenario == 'all_missing':
        for row in rows:
            row.update({q: '' for q in FIELDS})
        expected_status = 'withheld'
    elif scenario == 'low_question_samples':
        for row in rows[4:]:
            row.update({q: '' for q in FIELDS})
        expected_status = 'withheld'
    elif scenario == 'partial_coverage':
        keep = set(GROUPS[0][1] + GROUPS[1][1][:4] + GROUPS[2][1][:2] + GROUPS[3][1][:2] + GROUPS[4][1])
        for row in rows:
            for q in set(FIELDS) - keep:
                row.pop(q)
        expected_status = 'provisional'
    elif scenario in {'sparse_responses', 'eighty_percent_responses'}:
        available = 5 if scenario == 'sparse_responses' else max(5, (4 * n + 4) // 5)
        for row in rows[available:]:
            row.update({q: '' for q in FIELDS})
        coverage = Fraction(available, n)
        expected_status = 'withheld' if coverage < Fraction(1, 2) else 'provisional' if coverage < Fraction(4, 5) else 'available'
    elif scenario == 'supplementary_excluded':
        for row in rows:
            row.update(overall_q01='Poor', overall_q04='Poor', co_01='Below 50%')
    elif scenario == 'equal_question_weights':
        for i, row in enumerate(rows):
            row['teaching_q01'] = 'Strongly Agree' if i < 5 else 'Not Applicable'
            row['teaching_q07'] = 'Strongly Disagree'
            row['overall_q03'] = 'Neutral'
        expected_mcq = Fraction(38, 10)
    elif scenario == 'duplicate_submissions':
        rows += [row.copy() for row in rows[:3]]
    elif scenario == 'comment_only':
        for row in rows:
            for q in FIELDS:
                row.pop(q)
            row['comment_suggestions'] = 'Positive practical_learning'
        expected_status = 'withheld'
        expected_adjustment = Fraction(1)
    elif scenario != 'all_good':
        raise AssertionError('Unknown test scenario: ' + scenario)
    course, result = evaluate(rows, comments=use_comments)
    actual = course['scoring']
    if actual['status'] != expected_status:
        raise AssertionError(f'{scenario} n={n}: status {actual["status"]} != {expected_status}; {actual["reasons"]}')
    if course['responses'] != n:
        raise AssertionError('Duplicate handling changed the retained respondent count')
    if abs(actual['comment_adjustment'] - float(expected_adjustment)) > 1e-12:
        raise AssertionError(f'Incorrect comment adjustment: {actual["comment_adjustment"]} != {expected_adjustment}')
    expected_final = None
    if expected_status == 'withheld':
        if actual['overall_score_out_of_5'] is not None:
            raise AssertionError('Insufficient evidence produced a headline score')
    else:
        expected_final = float(max(Fraction(1), min(Fraction(5), expected_mcq + expected_adjustment)))
        if abs(actual['mcq_score_out_of_5'] - float(expected_mcq)) > 1e-12:
            raise AssertionError(f'Incorrect MCQ score {actual["mcq_score_out_of_5"]} != {expected_mcq}')
        if abs(actual['overall_score_out_of_5'] - expected_final) > 1e-12:
            raise AssertionError('Incorrect combined score')
        if not 1 <= actual['overall_score_out_of_5'] <= 5:
            raise AssertionError('Score escaped the [1, 5] bounds')
    return {'scenario': scenario, 'responses': n, 'status': actual['status'],
            'expected_overall_score': expected_final, 'actual_overall_score': actual['overall_score_out_of_5'],
            'expected_comment_adjustment': float(expected_adjustment), 'actual_comment_adjustment': actual['comment_adjustment']}, result


class ScoringRangeTests(unittest.TestCase):
    pass


def make_test(n, scenario):
    def test(self):
        run_scenario(n, scenario)
    return test


for count in range(5, 51):
    for scenario in SCENARIOS:
        setattr(ScoringRangeTests, f'test_n{count:02}_{scenario}', make_test(count, scenario))


class ScoringEdgeTests(unittest.TestCase):
    def test_question_partition_and_weights(self):
        self.assertEqual(sum(d['weight'] for d in DIMENSIONS.values()), 1)
        actual = [q for d in DIMENSIONS.values() for q in d['questions']]
        self.assertEqual(len(actual), len(set(actual)))
        self.assertEqual(set(actual), set(FIELDS))
        self.assertNotIn('overall_q01', actual)
        self.assertNotIn('overall_q04', actual)

    def test_worked_example_exactly_3_20(self):
        rows = records(100)
        for row in rows[:20]:
            row.update({q: answer(3, q) for q in FIELDS})
        for row in rows[:4]:
            row['comment_challenges'] = 'Positive practical_learning'
        for row in rows[4:20]:
            row['comment_challenges'] = 'Negative workload'
        course, _ = evaluate(rows)
        score = course['scoring']
        self.assertAlmostEqual(score['mcq_score_out_of_5'], 3.8)
        self.assertAlmostEqual(score['comments']['mean_sentiment'], -0.6)
        self.assertAlmostEqual(score['comment_adjustment'], -0.6)
        self.assertAlmostEqual(score['overall_score_out_of_5'], 3.2)

    def test_fewer_than_five_withheld(self):
        for n in range(1, 5):
            score = evaluate(records(n))[0]['scoring']
            self.assertEqual(score['status'], 'withheld')
            self.assertIsNone(score['overall_score_out_of_5'])

    def test_clipping_records_actual_and_requested_adjustment(self):
        score = run_scenario(5, 'upper_clip')[1]['courses'][0]['scoring']
        self.assertEqual(score['comment_adjustment'], 1.0)
        self.assertEqual(score['applied_adjustment_after_clipping'], 0)
        self.assertEqual(score['unclipped_combined_score'], 6.0)

    def test_same_theme_both_stances_balances(self):
        rows = records(5)
        for row in rows:
            row['comment_challenges'] = 'Positive workload; Negative workload'
        score = evaluate(rows)[0]['scoring']
        self.assertEqual(score['comments']['evaluative_respondents'], 5)
        self.assertEqual(score['comments']['mean_sentiment'], 0)

    def test_sentiment_averaged_per_student_not_per_theme(self):
        rows = records(5)
        rows[0]['comment_challenges'] = 'Positive practical_learning; Positive debugging; Positive resource_access'
        rows[1]['comment_challenges'] = 'Negative workload'
        score = evaluate(rows)[0]['scoring']
        self.assertEqual(score['comments']['mean_sentiment'], 0)
        self.assertEqual(score['comment_adjustment'], 0)

    def test_all_na_is_not_the_same_as_missing(self):
        na = run_scenario(5, 'one_all_na_question')[1]['courses'][0]['scoring']
        missing = run_scenario(5, 'one_missing_question')[1]['courses'][0]['scoring']
        self.assertEqual(na['question_coverage'], 1)
        self.assertLess(missing['question_coverage'], 1)

    def test_round_trip_output_keeps_numeric_negative_adjustment(self):
        _, result = run_scenario(7, 'all_negative_comments')
        with tempfile.TemporaryDirectory() as directory:
            write_reports(result, directory)
            self.assertEqual(json.loads((Path(directory) / 'evidence.json').read_text()), result)
            with (Path(directory) / 'summaries.csv').open(encoding='utf-8-sig') as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(float(row['comment_adjustment']), -1.0)
            self.assertEqual(float(row['overall_score_out_of_5']), 3.0)
            self.assertIn('3.00', (Path(directory) / 'summaries.md').read_text())

    def test_score_may_change_without_changing_summary(self):
        rows = records(5)
        a = evaluate(rows)[0]
        for row in rows:
            row.update({q: answer(5, q) for q in FIELDS})
        b = evaluate(rows)[0]
        self.assertNotEqual(a['scoring']['overall_score_out_of_5'], b['scoring']['overall_score_out_of_5'])
        self.assertEqual(a['summary'], b['summary'])

    def test_participation_saturation_both_directions(self):
        for k in [0, 1, 9, 10, 19, 20, 21, 50, 100]:
            for sign in [-1, 1]:
                with self.subTest(evaluative_students=k, sign=sign):
                    rows = records(100)
                    for row in rows[:k]:
                        row['comment_challenges'] = 'Positive practical_learning' if sign == 1 else 'Negative workload'
                    score = evaluate(rows)[0]['scoring']
                    expected_multiplier = min(Fraction(1), Fraction(5 * k, 100))
                    expected_delta = sign * expected_multiplier
                    self.assertAlmostEqual(score['comments']['participation_fraction'], k / 100)
                    self.assertAlmostEqual(score['comments']['participation_multiplier'], float(expected_multiplier))
                    self.assertAlmostEqual(score['comment_adjustment'], float(expected_delta))
                    self.assertAlmostEqual(score['overall_score_out_of_5'], float(Fraction(4) + expected_delta))

    def test_no_comment_analysis_is_explicit_mcq_only(self):
        score = evaluate(records(5), comments=False)[0]['scoring']
        self.assertEqual(score['basis'], 'mcq_only')
        self.assertEqual(score['comments']['status'], 'disabled')


if __name__ == '__main__':
    unittest.main()
