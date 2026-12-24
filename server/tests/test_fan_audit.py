"""Each target fan gets valid, reproducible scoring examples."""
from collections import Counter
import json
import os
import subprocess
import sys
from pathlib import Path

from game.tiles import tile_from_str
from generate_fan_audit import example_rows, generate_by_fan
from scoring.parsing import parse_hand, validate_hand


def test_all_fans_have_scored_examples():
    targets = list(example_rows())
    first = generate_by_fan(3, 20261024, targets, allow_repeats=False,
                            match_stage='scored', pool_size=0, max_attempts=100)
    again = generate_by_fan(3, 20261024, targets, allow_repeats=False,
                            match_stage='scored', pool_size=0, max_attempts=100)
    assert first == again
    assert first['count'] == 3 * len(targets)
    assert first['actual']['errors'] == 0
    assert all(stat['count'] == 3 and stat['shortfall'] == 0 for stat in first['target_stats'])
    for case in first['cases']:
        assert case['target_fan_id'] in case['fan_ids']
        assert case['duplicate_of'] is None
        parsed, error = parse_hand(case['notation'])
        assert parsed is not None, error
        valid, error = validate_hand(parsed)
        assert valid, error
        all_tiles = case['hand'] + [case['winning_tile']]
        all_tiles += [tile for call in case['calls'] for tile in call['tiles']]
        assert max(Counter(tile_from_str(tile) for tile in all_tiles).values()) <= 4
        best = next(item for item in case['explanations']
                    if item['id'] == case['best_explanation_id'])
        assert case['score'] == best['total']
        assert case['limit_type'] == best['limit_type']


def test_inherently_limited_fan_marks_repeats():
    data = generate_by_fan(200, 11, [104], allow_repeats=True,
                           match_stage='scored', pool_size=0, max_attempts=100)
    assert data['count'] == 200
    assert data['target_stats'][0]['unique'] < 200
    assert data['actual']['repeated'] == 200 - data['target_stats'][0]['unique']
    ids = {case['id'] for case in data['cases'] if case['duplicate_of'] is None}
    assert all(case['duplicate_of'] in ids for case in data['cases'] if case['duplicate_of'])


def test_seed_is_stable_across_python_hash_seeds():
    script = ('import json; from generate_fan_audit import generate_by_fan; '
              'print(json.dumps(generate_by_fan(8, 23, [113, 217], '
              'allow_repeats=False, match_stage="scored", pool_size=0, max_attempts=100), '
              'sort_keys=True))')
    server = Path(__file__).resolve().parents[1]
    results = []
    for hash_seed in ('1', '2'):
        env = {**os.environ, 'PYTHONHASHSEED': hash_seed}
        output = subprocess.check_output([sys.executable, '-B', '-c', script], cwd=server, env=env)
        results.append(json.loads(output))
    assert results[0] == results[1]


def test_declared_wait_counts_for_threshold():
    data = generate_by_fan(3, 20261024, [412], allow_repeats=False,
                           match_stage='scored', pool_size=0, max_attempts=100)
    assert any(case['score'] < 500 and not case['self_drawn'] for case in data['cases'])
    assert all(case['eligible'] for case in data['cases'])
