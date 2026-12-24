"""Generate reproducible winning-hand examples for local scoring review."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from game.settle import meets_threshold
from game.tiles import ALL_TILES
from scoring.api import WinFlags, score_hand_explanations
from scoring.fan import compute_recursive_overrides, load_fans_from_csv
from scoring.parsing import (
    Call, CallType, ParsedHand, Tile, TileType, format_tiles_compact, validate_hand,
)

ROOT = Path(__file__).resolve().parent.parent
SUITS = (TileType.BAMBOO, TileType.CHARACTER, TileType.DOT)
STRAIGHTS = [
    [Tile(suit, value + offset) for offset in range(3)]
    for suit in SUITS for value in range(1, 8)
]
PROBABILITIES = {
    'seven_pairs': 0.02,
    'straight': 0.5,
    'chow_given_straight': 0.3,
    'pung_given_triplet': 0.6,
    'open_kong_given_pung': 0.25,
    'concealed_kong_given_concealed_triplet': 0.15,
    'self_drawn': 0.25,
}


def fan_json(fan, contribution=None, is_main=False) -> dict:
    out = {'id': fan.id, 'name': fan.name_c or fan.name_e, 'value': fan.value}
    if contribution is not None:
        out.update(contribution=contribution, is_main=is_main)
    return out


def draw_standard(rng: random.Random):
    while True:
        counts: Counter[Tile] = Counter()
        groups = []
        calls = []
        concealed = []
        for _ in range(4):
            straight = rng.random() < PROBABILITIES['straight']
            if straight:
                call_type = CallType.STRAIGHT if rng.random() < PROBABILITIES['chow_given_straight'] else None
                candidates = STRAIGHTS
            else:
                open_triplet = rng.random() < PROBABILITIES['pung_given_triplet']
                kong = rng.random() < PROBABILITIES[
                    'open_kong_given_pung' if open_triplet else 'concealed_kong_given_concealed_triplet'
                ]
                call_type = (CallType.QUAD if open_triplet else CallType.CONCEALED_QUAD) if kong else (
                    CallType.TRIPLET if open_triplet else None
                )
                size = 4 if kong else 3
                candidates = [[tile] * size for tile in ALL_TILES]
            legal = [tiles for tiles in candidates if all(
                counts[tile] + amount <= 4 for tile, amount in Counter(tiles).items()
            )]
            if not legal:
                break
            tiles = rng.choice(legal)
            counts.update(tiles)
            groups.append({'kind': 'straight' if straight else ('kong' if len(tiles) == 4 else 'triplet'),
                           'status': call_type.value if call_type else 'concealed',
                           'tiles': [str(tile) for tile in tiles]})
            if call_type:
                calls.append(Call(call_type, tiles))
            else:
                concealed.extend(tiles)
        if len(groups) != 4:
            continue
        pair_options = [tile for tile in ALL_TILES if counts[tile] <= 2]
        if not pair_options:
            continue
        pair = rng.choice(pair_options)
        concealed.extend((pair, pair))
        return calls, concealed, groups, [str(pair), str(pair)]


def draw_seven_pairs(rng: random.Random):
    counts: Counter[Tile] = Counter()
    for _ in range(7):
        tile = rng.choice([tile for tile in ALL_TILES if counts[tile] < 4])
        counts[tile] += 2
    concealed = list(counts.elements())
    return [], concealed, [{'kind': 'pair', 'status': 'concealed', 'tiles': [str(tile)] * 2}
                           for tile in sorted(counts) for _ in range(counts[tile] // 2)], None


def score_json(result, overrides: dict) -> dict:
    explanation = result.explanation
    kept = {fan.id for fan in result.after_override_fans}
    counted = {achieved.fan.id for achieved in result.achieved_fans}
    original = sum(achieved.fan.value for achieved in result.achieved_fans)
    excess = max(0, original - 2000) if not result.is_excellence else 0
    return {
        'id': explanation.explanation_id,
        'pattern': explanation.pattern_type,
        'groups': [
            {'kind': group.group_type, 'tiles': [str(tile) for tile in group.tiles],
             'is_call': group.is_call, 'is_concealed_quad': group.is_concealed_quad}
            for group in explanation.groups
        ],
        'pair': [str(tile) for tile in explanation.pair] if explanation.pair else None,
        'detected_fans': [fan_json(fan) for fan in result.detected_fans],
        'overridden_fans': [
            {**fan_json(fan), 'by': [source.id for source in result.detected_fans
                                      if fan.id in overrides[source.id] or fan.id in source.overrides]}
            for fan in result.detected_fans if fan.id not in kept
        ],
        'excluded_fans': [fan_json(fan) for fan in result.after_override_fans if fan.id not in counted],
        'scored_fans': [fan_json(achieved.fan, achieved.score, achieved.is_main)
                        for achieved in result.achieved_fans],
        'raw_total': original,
        'excess': excess,
        'halved_excess': (excess // 2) // 100 * 100 if excess else 0,
        'total': result.total_score,
        'limit_type': 'standard' if result.is_excellence else (
            'cumulative' if original >= 2000 else 'none'
        ),
    }


def build_case(index: int, parsed: ParsedHand, shape: str, generated_groups: list,
               pair: list | None, overrides: dict) -> dict:
    calls, hand_tiles, winning_tile = parsed.calls, parsed.hand_tiles, parsed.winning_tile
    self_drawn = parsed.is_self_drawn
    notes = parsed.additional_notes.upper()
    flags = WinFlags(self_drawn=self_drawn, last_tile='+LT' in notes,
                     declared_wait='+DW' in notes, after_quad='+AQ' in notes, opening_quad='+OQ' in notes,
                     robbing_quad='+RQ' in notes, heavenly='+BOH' in notes,
                     earthly='+BOE' in notes, heavenly_wait='+EW' in notes)
    valid, validation_error = validate_hand(parsed)
    is_concealed = not any(call.call_type != CallType.CONCEALED_QUAD for call in calls)
    record = {
        'id': index,
        'shape': shape,
        'hand': [str(tile) for tile in hand_tiles],
        'calls': [{'kind': call.call_type.value, 'tiles': [str(tile) for tile in call.tiles]} for call in calls],
        'winning_tile': str(winning_tile),
        'self_drawn': self_drawn,
        'notation': f"{''.join(str(call) for call in calls)}{format_tiles_compact(hand_tiles)}"
                    f" + {winning_tile}{'*' if self_drawn else ''}{notes}",
        'generated_groups': generated_groups,
        'generated_pair': pair,
        'is_concealed': is_concealed,
        'kong_count': sum(group['kind'] == 'kong' for group in generated_groups),
        'triplet_count': None,
        'score': None,
        'limit_type': None,
        'eligible': None,
        'fan_ids': [],
        'best_explanation_id': None,
        'explanations': [],
        'error': None,
    }
    if not valid:
        record['error'] = f'validation: {validation_error}'
        return record
    try:
        results = score_hand_explanations(hand_tiles, calls, winning_tile, flags)
        if not results:
            record['error'] = 'No scoring explanation'
            return record
        best = max(results, key=lambda result: result.total_score)
        record['explanations'] = [score_json(result, overrides) for result in results]
        record['best_explanation_id'] = best.explanation.explanation_id
        record['score'] = best.total_score
        record['limit_type'] = next(item['limit_type'] for item in record['explanations']
                                    if item['id'] == record['best_explanation_id'])
        record['eligible'] = meets_threshold(best, 0, is_concealed, flags.declared_wait,
                                             respect_test_overrides=False)
        record['fan_ids'] = [achieved.fan.id for achieved in best.achieved_fans]
        record['triplet_count'] = sum(group.group_type == 'triplet' for group in best.explanation.groups)
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
    return record


def make_case(index: int, rng: random.Random, overrides: dict) -> dict:
    shape = 'seven_pairs' if rng.random() < PROBABILITIES['seven_pairs'] else 'standard'
    calls, completed, generated_groups, pair = (
        draw_seven_pairs(rng) if shape == 'seven_pairs' else draw_standard(rng)
    )
    winning_tile = rng.choice(completed)
    completed.remove(winning_tile)
    parsed = ParsedHand(calls, sorted(completed), winning_tile,
                        rng.random() < PROBABILITIES['self_drawn'], '', 'english')
    return build_case(index, parsed, shape, generated_groups, pair, overrides)


def generate(count: int, seed: int) -> dict:
    rng = random.Random(seed)
    fans = load_fans_from_csv()
    overrides = compute_recursive_overrides(fans)
    cases = [make_case(index + 1, rng, overrides) for index in range(count)]
    source_files = [Path(__file__), ROOT / 'server/scoring/api.py', ROOT / 'server/scoring/fan.py',
                    ROOT / 'server/scoring/parsing.py', ROOT / 'server/scoring/data/fan.csv',
                    ROOT / 'server/game/settle.py']
    source_hash = hashlib.sha256(b''.join(path.read_bytes() for path in source_files)).hexdigest()
    actual = {
        'standard': sum(case['shape'] == 'standard' for case in cases),
        'seven_pairs': sum(case['shape'] == 'seven_pairs' for case in cases),
        'self_drawn': sum(case['self_drawn'] for case in cases),
        'ron': sum(not case['self_drawn'] for case in cases),
        'errors': sum(case['error'] is not None for case in cases),
    }
    groups = [group for case in cases if case['shape'] == 'standard'
              for group in case['generated_groups']]
    straights = [group for group in groups if group['kind'] == 'straight']
    triplets = [group for group in groups if group['kind'] in ('triplet', 'kong')]
    open_triplets = [group for group in triplets if group['status'] in ('triplet', 'quad')]
    concealed_triplets = [group for group in triplets if group['status'] in ('concealed', 'concealed_quad')]
    ratio = lambda numerator, denominator: numerator / denominator if denominator else 0.0
    observed = {
        'seven_pairs': ratio(actual['seven_pairs'], count),
        'straight': ratio(len(straights), len(groups)),
        'chow_given_straight': ratio(sum(group['status'] == 'straight' for group in straights), len(straights)),
        'pung_given_triplet': ratio(len(open_triplets), len(triplets)),
        'open_kong_given_pung': ratio(sum(group['status'] == 'quad' for group in open_triplets), len(open_triplets)),
        'concealed_kong_given_concealed_triplet': ratio(
            sum(group['status'] == 'concealed_quad' for group in concealed_triplets), len(concealed_triplets)),
        'self_drawn': ratio(actual['self_drawn'], count),
    }
    return {
        'schema_version': 1,
        'dataset_id': f'hand-audit-{seed}-{count}-{source_hash[:16]}',
        'seed': seed,
        'count': count,
        'source_hash': source_hash,
        'probabilities': PROBABILITIES,
        'observed_probabilities': observed,
        'actual': actual,
        'cases': cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=20_000)
    parser.add_argument('--seed', type=int, default=20261024)
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/hand-audit-20261024.json')
    parser.add_argument('--force', action='store_true', help='replace an existing output file')
    args = parser.parse_args()
    if args.count < 1:
        parser.error('--count must be positive')
    if args.output.exists() and not args.force:
        parser.error(f'{args.output} already exists; use --force to replace it')
    dataset = generate(args.count, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix(args.output.suffix + '.tmp')
    with temp.open('w', encoding='utf-8') as handle:
        json.dump(dataset, handle, ensure_ascii=False, separators=(',', ':'))
    temp.replace(args.output)
    print(f"{args.output} | {dataset['actual']}")


if __name__ == '__main__':
    main()
