"""The audit dataset must preserve legal physical hands and the scorer's output."""
from collections import Counter

from game.tiles import tile_from_str
from generate_hand_audit import generate
from scoring.api import WinFlags, score_hand_explanations
from scoring.parsing import Call, CallType, ParsedHand, validate_hand


def test_seed_and_generated_hands_match_scorer():
    first = generate(120, 20261024)
    again = generate(120, 20261024)
    assert first == again
    assert first['count'] == 120
    assert first['actual']['errors'] == 0
    assert set(first['observed_probabilities']) == set(first['probabilities'])
    for case in first['cases']:
        calls = [Call(CallType(item['kind']), [tile_from_str(tile) for tile in item['tiles']])
                 for item in case['calls']]
        hand = [tile_from_str(tile) for tile in case['hand']]
        winning = tile_from_str(case['winning_tile'])
        all_tiles = hand + [winning] + [tile for call in calls for tile in call.tiles]
        assert max(Counter(all_tiles).values()) <= 4
        valid, error = validate_hand(ParsedHand(calls, hand, winning, case['self_drawn'], '', 'english'))
        assert valid, error
        results = score_hand_explanations(hand, calls, winning, WinFlags(self_drawn=case['self_drawn']))
        assert results
        best = max(results, key=lambda result: result.total_score)
        assert case['score'] == best.total_score
        assert case['best_explanation_id'] == best.explanation.explanation_id
        assert len(case['explanations']) == len(results)
        assert case['fan_ids'] == [achieved.fan.id for achieved in best.achieved_fans]
        for explanation in case['explanations']:
            assert explanation['total'] == next(result.total_score for result in results
                                                if result.explanation.explanation_id == explanation['id'])
            assert {fan['id'] for fan in explanation['overridden_fans']}.isdisjoint(
                {fan['id'] for fan in explanation['scored_fans']})


def test_seven_pairs_include_luxury_variants():
    dataset = generate(3000, 19)
    seven_pairs = [case for case in dataset['cases'] if case['shape'] == 'seven_pairs']
    assert seven_pairs
    assert any(case['kong_count'] == 0 and 403 in case['fan_ids'] for case in seven_pairs)
    assert any(case['kong_count'] == 0 and 404 in case['fan_ids'] for case in seven_pairs)


def test_threshold_ignores_test_environment(monkeypatch):
    monkeypatch.setenv('IMR_WIN_THRESHOLD_MODE', 'test')
    dataset = generate(300, 26)
    assert any(case['eligible'] is False for case in dataset['cases'])
