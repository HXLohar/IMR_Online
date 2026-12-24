"""Curated, non-recorded multiplayer sample games for QA and demonstrations."""
from __future__ import annotations

import random
from typing import Any

from game.tiles import ALL_TILES, tile_from_str
from game.wall import Wall


SAMPLE_GAMES: dict[str, dict[str, Any]] = {
    'double_ron': {
        'turn': 'normal',
        'dealer': 0,
        'draw_count': 0,
        'normal_wall': True,
        'live_draws': ['5d'],
        'hands': [
            ['2b', '3b', '5b', '6b', '8b', '2c', '3c', '5c', '6c', '8c', '2d', '3d', 'R'],
            ['1b', '1b', '4b', '4b', '7b', '7b', '9b', '9b', 'E', 'E', 'S', 'S', 'R'],
            ['1d', '3d', '5d', '7d', '9d', '2b', '4b', '6b', '8b', '1c', '3c', '6c', '9c'],
            ['1c', '1c', '4c', '4c', '7c', '7c', '9c', '9c', 'W', 'W', 'N', 'N', 'R'],
        ],
        'calls': {},
        'rivers': {},
        'pass_counts': {},
        'straight_triplet_counts': {},
        'declared_waits': {},
    },
    'quad_last_tile': {
        'turn': 'normal',
        'turn_seat': 2,
        'dealer': 0,
        'draw_count': 82,
        'live_draws': ['2d'],
        'supplement_draws': ['Wh'],
        'hands': [
            ['G', 'G', 'G', '1b', '2b', '3b', '4c', '5c', '6c', '7d', '8d', '9d', 'Wh'],
            ['2b', '2b', '5b', '5b', '8b', '8b', '2c', '2c', '5c', '5c', '8c', '8c', 'Wh'],
            ['G', '1b', '1b', '4b', '4b', '7b', '7b', '1c', '1c', '4c', '4c', '7c', '7c'],
            ['3b', '3b', '6b', '6b', '9b', '9b', '3c', '3c', '6c', '6c', '9c', '9c', 'Wh'],
        ],
        'calls': {},
        'rivers': {},
        'pass_counts': {},
        'straight_triplet_counts': {},
        'declared_waits': {},
    },
    'pass_tenpai_closed': {
        'turn': 'preloaded',
        'turn_seat': 0,
        'dealer': 0,
        'draw_count': 83,
        'hands': [
            ['2b', '5b', '8b', '2c', '5c', '8c', '3d', '6d', '9d', 'E', 'S', 'W', 'N', 'G'],
            ['1b', '3b', '4b', '6b', '7b', '9b', '1c', '3c', '6c', '9c', '2d', '5d', '8d'],
            ['1b', '1b', '4b', '4b', '7b', '7b', '1c', '1c', '4c', '4c', '7c', '7c', 'Wh'],
            ['2b', '5b', '8b', '2c', '5c', '8c', '1d', '4d', '7d', 'E', 'W', 'Wh', 'R'],
        ],
        'calls': {},
        'rivers': {0: [{'tile': '3b', 'face_down': True}, {'tile': '6b', 'face_down': True}]},
        'pass_counts': {0: 2},
        'straight_triplet_counts': {},
        'declared_waits': {},
    },
    'pass_tenpai_open': {
        'turn': 'preloaded',
        'turn_seat': 0,
        'dealer': 0,
        'draw_count': 83,
        'hands': [
            ['1b', '4b', '7b', '2c', '5c', '8c', '3d', '9d'],
            ['1b', '1b', '4b', '4b', '7b', '7b', '9b', '9b', 'E', 'E', 'S', 'S', 'R'],
            ['2b', '5b', '6b', '2c', '5c', '6c', '1d', '2d', '6d', 'E', 'W', 'Wh', 'G'],
            ['1c', '1c', '4c', '4c', '7c', '7c', '9c', '9c', 'W', 'W', 'N', 'N', 'R'],
        ],
        'calls': {
            0: [
                {'type': 'straight_call', 'tiles': ['3d', '4d', '5d'], 'from_seat': 3, 'claimed_tile': '3d'},
                {'type': 'direct_quad_call', 'tiles': ['8b', '8b', '8b', '8b'], 'from_seat': 3, 'claimed_tile': '8b'},
            ],
        },
        'rivers': {0: [{'tile': '1d', 'face_down': True}, {'tile': '8d', 'face_down': True}]},
        'pass_counts': {0: 2},
        'straight_triplet_counts': {0: 1},
        'declared_waits': {},
    },
}


def build_sample_wall(sample_id: str, setup: dict[str, Any]) -> Wall:
    """Build a physical tile permutation that fits the visible sample state."""
    used = [tile_from_str(tile) for hand in setup['hands'] for tile in hand]
    for calls in setup.get('calls', {}).values():
        used.extend(tile_from_str(tile) for call in calls for tile in call['tiles'])
    for rivers in setup.get('rivers', {}).values():
        used.extend(tile_from_str(river['tile']) for river in rivers if river.get('tile'))

    remaining = list(ALL_TILES) * 4
    for tile in used:
        remaining.remove(tile)

    live_draws = [tile_from_str(tile) for tile in setup.get('live_draws', [])]
    supplement_draws = [tile_from_str(tile) for tile in setup.get('supplement_draws', [])]
    forced = live_draws + supplement_draws
    for tile in forced:
        remaining.remove(tile)

    random.Random(f'imr-sample:{sample_id}').shuffle(remaining)
    ordered_tiles = used + forced + remaining
    indexes_by_tile = {
        tile: [index + copy * len(ALL_TILES) for copy in range(4)]
        for index, tile in enumerate(ALL_TILES)
    }
    order = [indexes_by_tile[tile].pop() for tile in ordered_tiles]
    wall = Wall(order=order)
    wall._draw_ptr = len(used)
    if setup.get('normal_wall'):
        wall._supp_ptr = len(ALL_TILES) * 4 - 1
    elif live_draws:
        wall._supp_ptr = len(used) + len(live_draws)
    else:
        wall._supp_ptr = len(used)
    return wall
