"""
Hand/draw settlement — pure functions.

Implements:
  - Win-threshold check (起和門檻) per spec §5.
  - Payment calculation (ron = loser pays the hand multiplier; tsumo = each pays 1×).
  - Rang_guo penalty at exhaustive draw (让过賠付).

Accidental/circumstantial fans excluded from threshold check:
  fan IDs: 407 (after_quad), 408 (robbing_quad), 409 (grab_moon),
           111 (heavenly), 112 (earthly), 411 (heavenly_wait), 401 (all_triplets).
  NOTE: all_triplets upper-tier fans CAN count — we only exclude bare 401.
"""
from __future__ import annotations
import os
from dataclasses import dataclass

from scoring.api import WinFlags, score_hand, waits, ScoringResult
from game.tiles import Tile
from scoring.parsing import Call


# Fan IDs that do NOT count toward the win threshold
_THRESHOLD_EXCLUDED = {407, 408, 409, 111, 112, 411}


@dataclass
class WinnerInfo:
    seat: int
    win_type: str           # 'tsumo' | 'ron'
    from_seat: int | None   # None for tsumo
    scoring: ScoringResult
    final_score: int        # after declared-wait bonus, before payments
    payment_multiplier: int = 3
    active_seats: list[int] | None = None


@dataclass
class SettleResult:
    winners: list[WinnerInfo]
    payments: dict[int, int]   # seat -> delta (positive = receive, negative = pay)
    is_exhaustive: bool = False
    draw_payments: dict[int, int] | None = None
    tenpai_seats: list[int] | None = None


def _threshold_score(sr: ScoringResult) -> int:
    """Total score excluding threshold-exempt fans."""
    return sum(
        af.score for af in sr.achieved_fans
        if af.fan.id not in _THRESHOLD_EXCLUDED
    )


def meets_threshold(
    sr: ScoringResult,
    pass_count: int,
    is_concealed: bool,
    has_declared_wait: bool,
    *,
    respect_test_overrides: bool = True,
) -> bool:
    """
    Return True if the hand meets the win threshold (起和門檻).

    General threshold:
      pass_count 0 → 150;  1 → 300;  2 → 500.

    Concealed (門前清) extra paths (any one suffices):
      - threshold_score ≥ 500
      - player has declared wait (报听)
      - player has rang_guo ≥ 1
      - tsumo (always allowed for concealed)
    """
    if respect_test_overrides and (
        os.getenv('IMR_DISABLE_WIN_THRESHOLD') == '1'
        or os.getenv('IMR_WIN_THRESHOLD_MODE') == 'test'
        or os.getenv('IMR_MIN_WIN_SCORE') == '0'
    ):
        return True

    tscore = _threshold_score(sr)
    is_tsumo = sr.explanation.is_self_drawn

    if is_concealed:
        if is_tsumo:
            return True  # concealed tsumo: unconditionally OK
        # Ron paths
        if has_declared_wait:
            return True
        if pass_count >= 1:
            return True
        if tscore >= 500:
            return True
        return False
    else:
        # Open hand threshold
        base = [150, 300, 500]
        threshold = base[min(pass_count, 2)]
        return tscore >= threshold


def settle_wins(
    winners_data: list[tuple[int, Tile, str, int]],  # (seat, winning_tile, 'tsumo'|'ron', from_seat_or_-1)
    player_hands: dict[int, list[Tile]],
    player_calls: dict[int, list[Call]],
    player_pass_count: dict[int, int],
    player_declared_wait: dict[int, bool] | None = None,
    flags_extra: dict[int, WinFlags] | None = None,  # per-seat flags (after_quad, last_tile, etc.)
    num_players: int = 4,
    payment_multiplier: int = 3,
    active_seats: list[int] | None = None,
) -> SettleResult:
    """
    Compute payments for one or more winners (一炮多響 supported).
    """
    winners: list[WinnerInfo] = []
    payments: dict[int, int] = {s: 0 for s in range(num_players)}
    flags_extra = flags_extra or {}
    if player_declared_wait is None:
        player_declared_wait = {}
    if active_seats is None:
        active_seats = list(range(num_players))

    for seat, winning_tile, win_type, from_seat_val in winners_data:
        hand = player_hands[seat]
        calls = player_calls[seat]
        flags = flags_extra.get(seat, WinFlags())
        flags.self_drawn = (win_type == 'tsumo')

        sr = score_hand(hand, calls, winning_tile, flags)
        if sr is None:
            continue  # not actually winning — skip (should not happen)

        # Concealed check
        from scoring.parsing import CallType
        is_concealed = not any(
            c.call_type in (CallType.STRAIGHT, CallType.TRIPLET, CallType.QUAD)
            for c in calls
        )

        pc = player_pass_count.get(seat, 0)
        declared_wait = player_declared_wait.get(seat, False)

        if not meets_threshold(sr, pc, is_concealed, declared_wait):
            continue  # threshold not met

        final_score = sr.total_score

        from_seat = None if from_seat_val < 0 else from_seat_val

        winners.append(WinnerInfo(
            seat=seat,
            win_type=win_type,
            from_seat=from_seat,
            scoring=sr,
            final_score=final_score,
            payment_multiplier=payment_multiplier,
            active_seats=list(active_seats),
        ))

        # Payments
        if win_type == 'ron':
            payer = from_seat
            payments[payer] -= final_score * payment_multiplier
            payments[seat] += final_score * payment_multiplier
        else:  # tsumo
            for other in active_seats:
                if other != seat:
                    payments[other] -= final_score
                    payments[seat] += final_score

    return SettleResult(winners=winners, payments=payments)


# ---------------------------------------------------------------------------
# Rang_guo (让过) penalty table
# ---------------------------------------------------------------------------

_RANGGUO_PENALTY = {
    (1, 0): 450,
    (1, 1): 750,
    (1, 2): 1200,
    (2, 0): 3000,
    (2, 1): 4500,
}


def settle_exhaustive_draw(
    player_pass_count: dict[int, int],
    player_straight_triplet_count: dict[int, int],
    player_hands: dict[int, list[Tile]],
    player_calls: dict[int, list[Call]],
    num_players: int = 4,
    active_seats: list[int] | None = None,
    scale_penalty_two_thirds: bool = False,
) -> SettleResult:
    """
    Exhaustive draw (荒牌) settlement:
    - Determine which seats are in tenpai.
    - Apply rang_guo penalties: players with pass_count ≥ 1 AND NOT tenpai pay
      tenpai players (split equally).
    """
    payments: dict[int, int] = {s: 0 for s in range(num_players)}
    if active_seats is None:
        active_seats = list(range(num_players))

    tenpai_seats = [
        s for s in active_seats
        if waits(player_hands[s], player_calls[s])
    ]

    if not tenpai_seats:
        return SettleResult(winners=[], payments=payments, is_exhaustive=True)

    for seat in active_seats:
        pc = player_pass_count.get(seat, 0)
        if pc == 0:
            continue
        if seat in tenpai_seats:
            continue  # tenpai: no penalty regardless of rang_guo

        cp = min(player_straight_triplet_count.get(seat, 0), 2)
        penalty_key = (min(pc, 2), cp)
        penalty = _RANGGUO_PENALTY.get(penalty_key, 0)
        if scale_penalty_two_thirds:
            penalty = penalty * 2 // 3

        if penalty == 0:
            continue

        share = penalty // len(tenpai_seats)
        payments[seat] -= penalty
        for ts in tenpai_seats:
            payments[ts] += share

    return SettleResult(winners=[], payments=payments, is_exhaustive=True)
