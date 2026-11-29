import asyncio
from types import SimpleNamespace

from game.settle import settle_exhaustive_draw, settle_wins
from game.tiles import tile_from_str, tiles_from_str
from game.wall import Wall
from game.fsm import GameState
from game.player_state import PlayerState
from progression import win_exp
from rating import hand_items
from scoring.api import WinFlags, score_hand


def test_overtime_wall_uses_up_to_ten_remaining_live_tiles():
    wall = Wall(order=list(range(136)))
    for _ in range(100):
        wall.draw()

    assert wall.remaining() == 35
    assert wall.start_overtime(10) == 10
    front = wall._draw_ptr
    back = wall._overtime_supp_ptr
    assert wall.draw() == wall._tiles[front]
    assert wall.draw_supplement() == wall._tiles[back]
    assert wall.remaining() == 8

    short_wall = Wall(order=list(range(136)))
    while short_wall.remaining() > 6:
        short_wall.draw()
    assert short_wall.start_overtime(10) == 6


def _winning_hand():
    hand = tiles_from_str('123b456b789b11c22c')
    tile = tile_from_str('2c')
    scoring = score_hand(hand, [], tile, WinFlags(self_drawn=True, declared_wait=True))
    assert scoring is not None
    return hand, tile, scoring.total_score


def test_overtime_tsumo_uses_one_score_from_two_active_opponents(monkeypatch):
    monkeypatch.setenv('IMR_WIN_THRESHOLD_MODE', 'test')
    hand, tile, _ = _winning_hand()
    result = settle_wins(
        winners_data=[(1, tile, 'tsumo', -1)],
        player_hands={seat: hand for seat in range(4)},
        player_calls={seat: [] for seat in range(4)},
        player_pass_count={seat: 0 for seat in range(4)},
        player_declared_wait={1: True},
        flags_extra={1: WinFlags(self_drawn=True, declared_wait=True)},
        payment_multiplier=2,
        active_seats=[1, 2, 3],
    )

    winner = result.winners[0]
    assert winner.final_score == _winning_hand()[2]
    assert result.payments == {0: 0, 1: winner.final_score * 2,
                               2: -winner.final_score, 3: -winner.final_score}


def test_overtime_double_ron_and_exhaustive_penalty_only_use_active_seats(monkeypatch):
    monkeypatch.setenv('IMR_WIN_THRESHOLD_MODE', 'test')
    hand, tile, _ = _winning_hand()
    wins = settle_wins(
        winners_data=[(0, tile, 'ron', 1), (3, tile, 'ron', 1)],
        player_hands={seat: hand for seat in range(4)},
        player_calls={seat: [] for seat in range(4)},
        player_pass_count={seat: 0 for seat in range(4)},
        payment_multiplier=2,
        active_seats=[0, 1, 3],
    )
    score = wins.winners[0].final_score
    assert len(wins.winners) == 2
    assert wins.payments == {0: score * 2, 1: -score * 4, 2: 0, 3: score * 2}

    tenpai = tiles_from_str('123b456b789b11c12c')
    bad = tiles_from_str('123b456b789b135cE')
    draw = settle_exhaustive_draw(
        player_pass_count={0: 0, 1: 1, 2: 0, 3: 0},
        player_straight_triplet_count={seat: 0 for seat in range(4)},
        player_hands={0: tenpai, 1: bad, 2: tenpai, 3: bad},
        player_calls={seat: [] for seat in range(4)},
        active_seats=[0, 1, 3],
        scale_penalty_two_thirds=True,
    )
    assert draw.payments[1] == -300
    assert draw.payments[2] == 0
    assert sum(draw.payments.values()) == 0


def test_overtime_entry_defers_the_private_result_and_rotates_from_winner():
    events = []

    async def send(seat, message):
        events.append(('send', seat, message))

    async def broadcast(message):
        events.append(('broadcast', message))

    players = [PlayerState(seat, f'P{seat}') for seat in range(4)]
    game = GameState(players, send, broadcast)

    class AvailableWall:
        def remaining(self):
            return 18

        def start_overtime(self, count):
            return min(count, self.remaining())

    game.wall = AvailableWall()
    next_turns = []

    async def begin_turn(seat):
        next_turns.append(seat)

    game._begin_player_turn = begin_turn
    tile = tile_from_str('5c')
    winner = SimpleNamespace(
        seat=2,
        final_score=900,
        scoring=SimpleNamespace(explanation=SimpleNamespace(winning_tile=tile)),
    )
    result = SimpleNamespace(winners=[winner], payments={seat: 0 for seat in range(4)},
                             is_exhaustive=False, draw_payments=None)

    asyncio.run(game._finish_or_start_overtime(result))

    assert game.overtime_active
    assert game.active_seats == {0, 1, 3}
    assert game.current_seat == 3
    assert next_turns == [3]
    started = next(message for kind, message in events if kind == 'broadcast'
                   and message['type'] == 'overtime_started')
    assert started['winner'] == {'seat': 2, 'tile': '5c', 'score': 900}
    assert 'hand' not in started['winner'] and 'fans' not in started['winner']


def test_overtime_rating_and_exp_use_two_times_the_hand_score():
    assert win_exp(500, self_drawn=False, mangan=False, payment_multiplier=2) == 1000
    ratings = {seat: 1000 for seat in range(4)}
    result = hand_items({
        'type': 'hand_result',
        'winners': [{
            'seat': 1, 'win_type': 'tsumo', 'final_score': 500,
            'payment_multiplier': 2, 'active_seats': [1, 2, 3],
        }],
    }, ratings)
    assert result[1][0]['points'] == 1000
    assert result[2][0]['points'] == result[3][0]['points'] == 500
    assert result[0] == []
