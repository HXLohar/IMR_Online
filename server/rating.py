"""Rating calculation for completed matchmaking matches."""
from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


def _load_table() -> list[dict]:
    path = Path(__file__).parent / 'scoring' / 'data' / 'rating.csv'
    with path.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    return [{
        'min_rating': int(row['min_rating']) * 10,
        'win': Decimal(row['win_per_100']),
        'deal_in': Decimal(row['deal_in_per_100']),
        'tsumo_loss': Decimal(row['tsumo_loss_per_100']),
        'rank_4': tuple(Decimal(row[f'rank_4_{place}']) for place in range(1, 5)),
        'rank_8': tuple(Decimal(row[f'rank_8_{place}']) for place in range(1, 5)),
    } for row in rows]


TABLE = _load_table()


def rating_row(rating_tenths: int) -> dict:
    return next(row for row in reversed(TABLE) if row['min_rating'] <= rating_tenths)


def rating_item(seat: int, kind: str, points: int, base: Decimal, ratings: dict[int, int]) -> dict:
    """Return one rounded item; ratings are start-of-match values in tenths."""
    raw = Decimal(points) * base / 100
    opponent_gap = sum(value for other, value in ratings.items() if other != seat) - 3 * ratings[seat]
    steps = min(10, abs(opponent_gap) // 1500)  # 3 opponents × 50 Rating × 10 tenths
    direction = (1 if opponent_gap > 0 else -1) if raw > 0 else (-1 if opponent_gap > 0 else 1)
    if opponent_gap == 0 or raw == 0:
        direction = 0
    factor = Decimal(1) + Decimal(direction * steps) / 20
    change_tenths = int((raw * factor * 10).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    return {'kind': kind, 'points': points, 'change_tenths': change_tenths}


def hand_items(result: dict, ratings: dict[int, int]) -> dict[int, list[dict]]:
    items: dict[int, list[dict]] = {seat: [] for seat in ratings}
    if result.get('type') == 'hand_result':
        for winner in result['winners']:
            seat = winner['seat']
            unit = min(winner['final_score'], 3000)
            multiplier = winner.get('payment_multiplier', 2 if winner.get('overtime') else 3)
            items[seat].append(rating_item(seat, 'win', unit * multiplier,
                                           rating_row(ratings[seat])['win'], ratings))
            if winner['win_type'] == 'tsumo':
                for other in winner.get('active_seats', ratings):
                    if other != seat:
                        items[other].append(rating_item(other, 'tsumo_loss', unit,
                                                        rating_row(ratings[other])['tsumo_loss'], ratings))
            else:
                payer = winner['from_seat']
                items[payer].append(rating_item(payer, 'deal_in', unit * multiplier,
                                                rating_row(ratings[payer])['deal_in'], ratings))
        if result.get('draw_payments') is not None:
            _append_draw_items(items, result['draw_payments'], ratings)
    elif result.get('type') == 'draw_result':
        _append_draw_items(items, result['payments'], ratings)
    return items


def _append_draw_items(items: dict[int, list[dict]], payments: dict, ratings: dict[int, int]) -> None:
    for raw_seat, payment in payments.items():
        seat = int(raw_seat)
        if seat not in ratings or not payment:
            continue
        kind = 'draw_gain' if payment > 0 else 'draw_loss'
        rate = rating_row(ratings[seat])['win' if payment > 0 else 'deal_in']
        items[seat].append(rating_item(seat, kind, min(abs(payment), 9000), rate, ratings))


def match_ratings(ratings: dict[int, int], items: dict[int, list[dict]],
                  scores: dict[int, int], length: int) -> dict[int, dict]:
    """Settle all items and the shared placement rewards, preserving tied places."""
    ordered = sorted(scores, key=lambda seat: scores[seat], reverse=True)
    rank_points: dict[int, Decimal] = {seat: Decimal(0) for seat in scores}
    if length in (4, 8):
        index = 0
        while index < len(ordered):
            group = [seat for seat in ordered[index:] if scores[seat] == scores[ordered[index]]]
            for seat in group:
                rank_values = rating_row(ratings[seat])['rank_4' if length == 4 else 'rank_8']
                rank_points[seat] = sum(rank_values[index:index + len(group)]) / len(group)
            index += len(group)

    settled = {}
    for seat, before in ratings.items():
        process = sum(item['change_tenths'] for item in items[seat])
        rank_item = rating_item(seat, 'rank', 100, rank_points[seat], ratings) if length != 1 else None
        rank = rank_item['change_tenths'] if rank_item else 0
        after = max(0, before + process + rank)
        settled[seat] = {
            'before_tenths': before,
            'process_tenths': process,
            'rank_tenths': rank,
            'floor_tenths': after - before - process - rank,
            'delta_tenths': after - before,
            'after_tenths': after,
            'items': items[seat],
        }
    return settled
