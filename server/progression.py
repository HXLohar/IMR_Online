"""Player EXP rules and fan levels. Level costs are copied from Fan.xlsx."""
from __future__ import annotations

import json
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path

FAN_THRESHOLDS = (50, 200, 400, 800, 1200, 2000, 4000, 6000)
FIRST_FAN_MULTIPLIERS = (3, 4, 5, 6, 8, 10, 12, 15)
DAILY_WIN_BONUSES = (1200, 800, 500)
ACHIEVEMENT_REWARDS = {
    'sharp_instinct': 20_000,
    'phoenix_escape': 100_000,
    'cumulative_mangan': 15_000,
    'double_joy': 15_000,
}
LEVEL_COSTS = tuple(json.loads((Path(__file__).parent / 'scoring' / 'data' / 'level_exp.json').read_text(encoding='utf-8')))
LEVEL_TOTALS = (0, *accumulate(LEVEL_COSTS))


def fan_level(value: int) -> int:
    return bisect_right(FAN_THRESHOLDS, value)


def level_progress(total_exp: int) -> dict:
    level = min(100, bisect_right(LEVEL_TOTALS, total_exp))
    current = LEVEL_TOTALS[level - 1]
    next_total = LEVEL_TOTALS[level] if level < 100 else None
    return {
        'total_exp': total_exp,
        'level': level,
        'level_start_exp': current,
        'next_level_exp': next_total,
        'level_progress': (total_exp - current) / (next_total - current) if next_total else 1.0,
    }


def win_exp(final_score: int, self_drawn: bool, mangan: bool, payment_multiplier: int = 3) -> int:
    # Both bonuses use the same unmodified payment base, as in 15000 * 2.5.
    base = final_score * payment_multiplier
    return base + (base // 2 if self_drawn else 0) + (base if mangan else 0)
