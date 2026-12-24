"""Generate a balanced scoring audit dataset, using each fan as a target."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from game.tiles import ALL_TILES
from generate_hand_audit import ROOT, SUITS, STRAIGHTS, build_case, make_case
from scoring.fan import compute_recursive_overrides, load_fans_from_csv
from scoring.parsing import (
    Call, CallType, ParsedHand, Tile, TileType, find_all_explanations, parse_hand, validate_hand,
)

FAN_CSV = ROOT / 'server/scoring/data/fan.csv'


def example_rows() -> dict[int, dict]:
    with FAN_CSV.open(encoding='utf-8-sig', newline='') as handle:
        return {int(row['id']): row for row in csv.DictReader(handle)}


def matches(case: dict, fan_id: int, stage: str) -> bool:
    if stage == 'scored':
        return fan_id in case['fan_ids']
    return any(fan['id'] == fan_id for result in case['explanations']
               for fan in result['detected_fans'])


def case_key(case: dict) -> tuple:
    calls = tuple(sorted((call['kind'], tuple(sorted(call['tiles']))) for call in case['calls']))
    notes = tuple(part.strip() for part in case['notation'].split('+')[2:])
    return calls, tuple(sorted(case['hand'])), case['winning_tile'], case['self_drawn'], notes


def mutate_example(base: ParsedHand, rng: random.Random, target_id: int) -> ParsedHand | None:
    suits = dict(zip(SUITS, rng.sample(SUITS, len(SUITS))))
    winds = dict(zip(range(1, 5), rng.sample(range(1, 5), 4)))
    dragons = dict(zip(range(1, 4), rng.sample(range(1, 4), 3)))
    reflect = rng.random() < 0.5

    # These examples depend on a specific suit, ranks or compass directions.
    if target_id in (126, 310):
        suits = {suit: suit for suit in SUITS}
    if target_id == 126:
        reflect = False
    if target_id == 310:
        winds[1], winds[3] = rng.sample((1, 3), 2)

    def change(tile: Tile) -> Tile:
        if tile.tile_type in suits:
            return Tile(suits[tile.tile_type], 10 - tile.value if reflect else tile.value)
        if tile.tile_type == TileType.WIND:
            return Tile(TileType.WIND, winds[tile.value])
        return Tile(TileType.DRAGON, dragons[tile.value])

    calls = [Call(call.call_type, [change(tile) for tile in call.tiles]) for call in base.calls]
    full = [change(tile) for tile in base.hand_tiles + [base.winning_tile]]
    forced_win = None
    if target_id in (101, 102):
        suit = full[0].tile_type
        counts = Counter(full)
        base_counts = {1: 3, 9: 3, **{value: 1 for value in range(2, 9)}}
        extra = next(Tile(suit, value) for value in range(1, 10)
                     if counts[Tile(suit, value)] > base_counts[value])
        full.remove(extra)
        replacement = Tile(suit, rng.randint(1, 9))
        full.append(replacement)
        forced_win = replacement if target_id == 101 else rng.choice(
            [tile for tile in full if tile != replacement])
    elif target_id in (121, 122):
        duplicated = next(tile for tile, amount in Counter(full).items() if amount == 2)
        replacement = rng.choice(list(Counter(full)))
        full.remove(duplicated)
        full.append(replacement)
        forced_win = replacement if target_id == 121 else rng.choice(
            [tile for tile in full if tile != replacement])
    elif target_id == 105:
        offset = rng.choice((-1, 0, 1))
        full = [Tile(tile.tile_type, tile.value + offset) for tile in full]
    source_explanations = find_all_explanations(base)
    pair = source_explanations[0].pair if source_explanations else None
    if pair and target_id not in (101, 102, 104, 105, 121, 122, 126, 310) and rng.random() < 0.8:
        old_pair = change(pair[0])
        counts = Counter(full + [tile for call in calls for tile in call.tiles])
        options = [tile for tile in ALL_TILES if tile != old_pair and counts[tile] <= 2]
        if options:
            full.remove(old_pair)
            full.remove(old_pair)
            full.extend([rng.choice(options)] * 2)

    winning = forced_win or rng.choice(full)
    full.remove(winning)
    notes = base.additional_notes.upper()
    self_drawn = rng.random() < 0.25
    if any(flag in notes for flag in ('+BOH', '+BOE', '+AQ')):
        self_drawn = True
    if '+RQ' in notes:
        self_drawn = False

    kept_calls = []
    for call in calls:
        if call.call_type in (CallType.QUAD, CallType.CONCEALED_QUAD):
            kind = (CallType.CONCEALED_QUAD if call.call_type == CallType.QUAD else CallType.QUAD)
            kept_calls.append(Call(kind if rng.random() < 0.5 else call.call_type, call.tiles))
        elif rng.random() < 0.35:
            full.extend(call.tiles)
        else:
            kept_calls.append(call)

    current = ParsedHand(kept_calls, full, winning, self_drawn, notes, 'english')
    if not validate_hand(current)[0]:
        return None
    explanations = find_all_explanations(current)
    if target_id not in (101, 102) and explanations and explanations[0].pattern_type not in ('7P', '13O'):
        for group in explanations[0].groups:
            if group.is_call or group.group_type not in ('straight', 'triplet') or rng.random() >= 0.35:
                continue
            if all(Counter(full)[tile] >= count for tile, count in Counter(group.tiles).items()):
                for tile in group.tiles:
                    full.remove(tile)
                kind = CallType.STRAIGHT if group.group_type == 'straight' else CallType.TRIPLET
                kept_calls.append(Call(kind, group.tiles))
    current = ParsedHand(kept_calls, sorted(full), winning, self_drawn, notes, 'english')
    return current if validate_hand(current)[0] else None


def template_case(base: ParsedHand, rng: random.Random, target_id: int, overrides: dict) -> dict | None:
    parsed = mutate_example(base, rng, target_id)
    if not parsed:
        return None
    explanations = find_all_explanations(parsed)
    if not explanations:
        return None
    explanation = explanations[0]
    shape = ('thirteen_orphans' if explanation.pattern_type == '13O' else
             'seven_pairs' if explanation.pattern_type == '7P' else 'standard')
    groups = []
    for group in explanation.groups:
        kind = 'kong' if group.group_type == 'quad' else group.group_type
        status = ('concealed_quad' if group.is_concealed_quad else
                  group.group_type if group.is_call else 'concealed')
        groups.append({'kind': kind, 'status': status, 'tiles': [str(tile) for tile in group.tiles]})
    pair = [str(tile) for tile in explanation.pair] if explanation.pair else None
    return build_case(0, parsed, shape, groups, pair, overrides)


def constrained_case(target_id: int, rng: random.Random, overrides: dict) -> dict | None:
    if target_id in (123, 402):
        quad_count = 3 if target_id == 123 else 2
        pair_tiles = rng.sample(ALL_TILES, 7 - quad_count)
        full = [tile for index, tile in enumerate(pair_tiles)
                for _ in range(4 if index < quad_count else 2)]
        winning = rng.choice(full)
        full.remove(winning)
        parsed = ParsedHand([], full, winning, rng.random() < 0.25, '', 'english')
        groups = [{'kind': 'pair', 'status': 'concealed', 'tiles': [str(tile)] * 2}
                  for index, tile in enumerate(pair_tiles)
                  for _ in range(2 if index < quad_count else 1)]
        return build_case(0, parsed, 'seven_pairs', groups, None, overrides)

    if target_id == 113:
        allowed = {Tile(TileType.BAMBOO, value) for value in (2, 3, 4, 6, 8)}
        allowed.add(Tile(TileType.DRAGON, 2))
        pairs = sorted(allowed)
        sequences = [tiles for tiles in STRAIGHTS if all(tile in allowed for tile in tiles)]
        triplet_tiles = pairs
    elif target_id == 217:
        allowed = {Tile(TileType.BAMBOO, value) for value in (2, 4, 5, 6, 8, 9)}
        allowed.update(Tile(TileType.DOT, value) for value in (1, 2, 3, 4, 5, 8, 9))
        allowed.add(Tile(TileType.DRAGON, 1))
        pairs = sorted(allowed)
        sequences = [tiles for tiles in STRAIGHTS if all(tile in allowed for tile in tiles)]
        triplet_tiles = pairs
    elif target_id in (206, 207, 208, 209, 210):
        rank = {206: 5, 207: 3, 208: 4, 209: 6, 210: 7}[target_id]
        pairs = [Tile(suit, rank) for suit in SUITS]
        sequences = [tiles for tiles in STRAIGHTS if any(tile.value == rank for tile in tiles)]
        triplet_tiles = pairs
    else:
        return None

    for _ in range(30):
        counts: Counter[Tile] = Counter()
        calls = []
        concealed = []
        groups = []
        for _ in range(4):
            straight = rng.random() < 0.5
            if straight:
                status = CallType.STRAIGHT if rng.random() < 0.3 else None
                candidates = sequences
            else:
                open_triplet = rng.random() < 0.6
                kong = rng.random() < (0.25 if open_triplet else 0.15)
                status = (CallType.QUAD if open_triplet else CallType.CONCEALED_QUAD) if kong else (
                    CallType.TRIPLET if open_triplet else None)
                candidates = [[tile] * (4 if kong else 3) for tile in triplet_tiles]
            legal = [tiles for tiles in candidates if all(
                counts[tile] + amount <= 4 for tile, amount in Counter(tiles).items())]
            if not legal:
                break
            tiles = rng.choice(legal)
            counts.update(tiles)
            groups.append({'kind': 'straight' if straight else ('kong' if len(tiles) == 4 else 'triplet'),
                           'status': status.value if status else 'concealed',
                           'tiles': [str(tile) for tile in tiles]})
            if status:
                calls.append(Call(status, tiles))
            else:
                concealed.extend(tiles)
        if len(groups) != 4:
            continue
        pair_options = [tile for tile in pairs if counts[tile] <= 2]
        if not pair_options:
            continue
        pair = rng.choice(pair_options)
        concealed.extend([pair, pair])
        winning = rng.choice(concealed)
        concealed.remove(winning)
        parsed = ParsedHand(calls, concealed, winning, rng.random() < 0.25, '', 'english')
        return build_case(0, parsed, 'standard', groups, [str(pair)] * 2, overrides)
    return None


def generate_by_fan(per_fan: int, seed: int, fan_ids: list[int], *,
                    allow_repeats: bool, match_stage: str, pool_size: int = 20_000,
                    max_attempts: int = 4_000) -> dict:
    rng = random.Random(seed)
    fans = load_fans_from_csv()
    rows = example_rows()
    if per_fan < 1 or not fan_ids or set(fan_ids) - set(fans):
        raise ValueError('Invalid fan targets or per-fan count')
    if match_stage not in ('scored', 'detected'):
        raise ValueError('match_stage must be scored or detected')
    overrides = compute_recursive_overrides(fans)
    buckets = {fan_id: [] for fan_id in fan_ids}
    for index in range(pool_size):
        case = make_case(index + 1, rng, overrides)
        for fan_id in case['fan_ids']:
            if fan_id in buckets and len(buckets[fan_id]) < per_fan:
                buckets[fan_id].append(case)

    cases = []
    target_stats = []
    for fan_id in fan_ids:
        selected = []
        seen = {}

        def add(case: dict, *, repeat: bool = False) -> bool:
            if case['error'] or not matches(case, fan_id, match_stage):
                return False
            key = case_key(case)
            if key in seen and not repeat:
                return False
            new = {**case, 'id': len(cases) + len(selected) + 1,
                   'target_fan_id': fan_id, 'target_fan_name': fans[fan_id].name_c,
                   'duplicate_of': seen.get(key) if repeat else None}
            selected.append(new)
            seen.setdefault(key, new['id'])
            return True

        for case in buckets[fan_id]:
            if len(selected) >= per_fan:
                break
            add(case)
        base, error = parse_hand(rows[fan_id]['examples'])
        if base is None:
            raise ValueError(f'Invalid example for fan {fan_id}: {error}')
        if len(selected) < per_fan:
            base_explanations = find_all_explanations(base)
            first = base_explanations[0]
            shape = ('thirteen_orphans' if first.pattern_type == '13O' else
                     'seven_pairs' if first.pattern_type == '7P' else 'standard')
            base_groups = [{'kind': 'kong' if group.group_type == 'quad' else group.group_type,
                            'status': 'concealed_quad' if group.is_concealed_quad else
                                      group.group_type if group.is_call else 'concealed',
                            'tiles': [str(tile) for tile in group.tiles]}
                           for group in first.groups]
            base_pair = [str(tile) for tile in first.pair] if first.pair else None
            add(build_case(0, base, shape, base_groups, base_pair, overrides))
        if fan_id in (113, 123, 206, 207, 208, 209, 210, 217, 402):
            for _ in range(max_attempts):
                if len(selected) >= per_fan:
                    break
                candidate = constrained_case(fan_id, rng, overrides)
                if candidate:
                    add(candidate)
        stale = 0
        for _ in range(max_attempts):
            if len(selected) >= per_fan or stale >= 600:
                break
            candidate = template_case(base, rng, fan_id, overrides)
            if candidate and add(candidate):
                stale = 0
            else:
                stale += 1
        unique_count = len(selected)
        if allow_repeats and selected:
            originals = selected.copy()
            while len(selected) < per_fan:
                add(rng.choice(originals), repeat=True)
        cases.extend(selected)
        target_stats.append({'id': fan_id, 'name': fans[fan_id].name_c,
                             'count': len(selected), 'unique': unique_count,
                             'shortfall': max(0, per_fan - len(selected))})

    source_files = [Path(__file__), ROOT / 'server/generate_hand_audit.py',
                    ROOT / 'server/scoring/api.py', ROOT / 'server/scoring/fan.py',
                    ROOT / 'server/scoring/parsing.py', FAN_CSV, ROOT / 'server/game/settle.py']
    source_hash = hashlib.sha256(b''.join(path.read_bytes() for path in source_files)).hexdigest()
    actual = {
        'standard': sum(case['shape'] == 'standard' for case in cases),
        'seven_pairs': sum(case['shape'] == 'seven_pairs' for case in cases),
        'thirteen_orphans': sum(case['shape'] == 'thirteen_orphans' for case in cases),
        'self_drawn': sum(case['self_drawn'] for case in cases),
        'ron': sum(not case['self_drawn'] for case in cases),
        'errors': sum(case['error'] is not None for case in cases),
        'repeated': sum(case['duplicate_of'] is not None for case in cases),
    }
    return {
        'schema_version': 1,
        'mode': 'targeted',
        'dataset_id': f'hand-audit-by-fan-{seed}-{per_fan}-{source_hash[:16]}',
        'seed': seed,
        'count': len(cases),
        'target_per_fan': per_fan,
        'target_count': len(fan_ids),
        'target_stats': target_stats,
        'match_stage': match_stage,
        'source_hash': source_hash,
        'actual': actual,
        'cases': cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--per-fan', type=int, default=200)
    parser.add_argument('--seed', type=int, default=20261024)
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/hand-audit-by-fan-20261024.json')
    parser.add_argument('--match-stage', choices=('scored', 'detected'), required=True)
    parser.add_argument('--repeats', choices=('allow', 'forbid'), required=True)
    parser.add_argument('--exclude-special', action='store_true')
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    if args.per_fan < 1:
        parser.error('--per-fan must be positive')
    if args.output.exists() and not args.force:
        parser.error(f'{args.output} already exists; use --force to replace it')
    special = {111, 112, 125, 407, 408, 409, 411, 412}
    fan_ids = [fan_id for fan_id in example_rows() if not args.exclude_special or fan_id not in special]
    dataset = generate_by_fan(args.per_fan, args.seed, fan_ids,
                              allow_repeats=args.repeats == 'allow', match_stage=args.match_stage)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix(args.output.suffix + '.tmp')
    with temp.open('w', encoding='utf-8') as handle:
        json.dump(dataset, handle, ensure_ascii=False, separators=(',', ':'))
    temp.replace(args.output)
    print(f"{args.output} | {dataset['count']} cases | {dataset['actual']}")
    shortfalls = [stat for stat in dataset['target_stats'] if stat['shortfall']]
    if shortfalls:
        print('shortfalls:', shortfalls)


if __name__ == '__main__':
    main()
