"""Action-scoped missed ron, permanent discard restrictions and added-quad timing."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from game.fsm import FSMState, GameState
from game.player_state import PlayerState
from game.tiles import tile_from_str as T, tiles_from_str as tiles
from scoring.api import WinFlags, score_hand
from scoring.parsing import Call, CallType


@pytest.fixture
def game():
    players = [PlayerState(seat=i, name=f'P{i}') for i in range(4)]
    for player in players:
        player.hand = tiles('234b456b789d45cES')
    # Waits on 3/6/9 characters: 200, 200, 500 with declared wait.
    players[0].hand = tiles('12345678b111cEE')
    players[0].has_declared_wait = True
    g = GameState(players, AsyncMock(), AsyncMock(), overtime_enabled=False)
    g.wall = SimpleNamespace(remaining=lambda: 20)
    g._continue_after_no_claim = AsyncMock()
    return g


def miss(game, tile, claim='skip'):
    game._pending_discard = T(tile)
    game._pending_from_seat = 1
    game._claim_options = {0: ['win', 'skip']}
    game._claims = {0: {'claim': claim}}
    asyncio.run(game._resolve_claims_phase())


def test_equal_score_blocked_but_higher_score_allowed(game):
    assert all(game._win_meets_threshold(0, T(t), 1) for t in ('3b', '6b', '9b'))
    miss(game, '3b')
    p = game.players[0]
    assert p.missed_ron_score == 100
    assert p.missed_ron_tiles == {T('3b')}
    assert not game._win_meets_threshold(0, T('3b'), 1)
    assert not game._win_meets_threshold(0, T('6b'), 1)
    assert game._win_meets_threshold(0, T('9b'), 1)
    miss(game, '9b')
    assert p.missed_ron_score == 400
    assert p.missed_ron_tiles == {T('3b'), T('9b')}
    assert not any(game._win_meets_threshold(0, T(t), 1) for t in ('3b', '6b', '9b'))


def test_same_tile_blocked_even_with_last_tile_bonus(game):
    miss(game, '3b')
    game.wall = SimpleNamespace(remaining=lambda: 0)
    assert not game._win_meets_threshold(0, T('3b'), 1)
    assert not game._win_meets_threshold(0, T('6b'), 1)
    assert game._win_meets_threshold(0, T('9b'), 1)


@pytest.mark.parametrize('last_tile,robbing_quad', [(True, False), (False, True), (True, True)])
def test_circumstantial_bonus_does_not_raise_missed_ron_score(game, last_tile, robbing_quad):
    game.wall = SimpleNamespace(remaining=lambda: 0 if last_tile else 20)
    game._pending_robbing_quad = robbing_quad
    miss(game, '3b')
    assert game.players[0].missed_ron_score == 100
    assert not game._win_meets_threshold(0, T('6b'), 1)
    game._pending_robbing_quad = False
    game.wall = SimpleNamespace(remaining=lambda: 20)
    assert game._win_meets_threshold(0, T('9b'), 1)


@pytest.mark.parametrize('robbing_quad', [False, True])
def test_six_nine_dot_wait_below_threshold_can_use_last_tile_or_rob_quad(game, robbing_quad):
    p = game.players[0]
    p.hand = tiles('123b456b111cEE78d')
    p.has_declared_wait = False
    assert not game._win_meets_threshold(0, T('6d'), 1)
    miss(game, '6d')
    assert p.missed_ron_score is None  # no legal ron was available
    game.wall = SimpleNamespace(remaining=lambda: 20 if robbing_quad else 0)
    game._pending_robbing_quad = robbing_quad
    assert game._win_meets_threshold(0, T('9d'), 1)
    miss(game, '9d')
    assert p.missed_ron_score == 100
    p.draw(T('9d'))
    game._turn_flags = WinFlags(self_drawn=True, last_tile=True)
    assert game._win_meets_threshold(0, T('9d'))


def test_draw_clears_temporary_limits_but_not_own_discards(game):
    p = game.players[0]
    p.river = [T('6b')]
    p.river_face_down = [False]
    miss(game, '3b')
    p.draw(T('2d'))
    p.discard(T('2d'))
    assert p.missed_ron_score is None
    assert not p.missed_ron_tiles
    assert game._win_meets_threshold(0, T('3b'), 1)
    assert not game._win_meets_threshold(0, T('6b'), 1)


def test_meld_clears_temporary_limits(game):
    p = game.players[0]
    miss(game, '3b')
    p.add_call(Call(CallType.TRIPLET, [T('1c')] * 3))
    assert p.missed_ron_score is None
    assert not p.missed_ron_tiles
    assert not p.has_drawn


def test_unoffered_win_is_not_recorded(game):
    game._pending_discard = T('3b')
    game._claim_options = {0: ['skip']}
    game._claims = {0: {'claim': 'skip'}}
    asyncio.run(game._resolve_claims_phase())
    assert game.players[0].missed_ron_score is None


def test_meld_instead_of_offered_win_records_miss(game):
    game._do_call = AsyncMock()
    miss(game, '3b', 'triplet_call')
    assert game.players[0].missed_ron_score == 100
    game._do_call.assert_awaited_once()


def test_timeout_records_offered_win(game):
    game.state = FSMState.AWAIT_CLAIMS
    game._pending_discard = T('3b')
    game._pending_from_seat = 1
    game._claim_options = {0: ['win', 'skip'], 2: ['skip'], 3: ['skip']}
    game.time_cards_remaining = {s: 0 for s in range(4)}
    asyncio.run(game.timeout('claim', game.window_id))
    assert game.players[0].missed_ron_score == 100


@pytest.mark.parametrize('claimed,face_down', [(False, False), (True, False), (False, True)])
def test_own_discard_blocks_ron_including_claimed_or_face_down(game, claimed, face_down):
    p = game.players[0]
    p.river = [T('3b')]
    p.river_face_down = [face_down]
    if claimed:
        game._called_river_tiles = {0: [0]}
    assert not game._win_meets_threshold(0, T('3b'), 1)
    assert game._win_meets_threshold(0, T('6b'), 1)
    game._pending_discard = T('3b')
    game._pending_from_seat = 1
    game._claim_options = {0: ['win', 'skip']}
    assert game._sanitize_claim(0, {'claim': 'win'}) == {'claim': 'skip'}


def test_supreme_nine_gates_exempts_discard_history_only(game):
    p = game.players[0]
    p.hand = tiles('1112345678999b')
    p.river = [T('5b')]
    p.river_face_down = [False]
    assert game._win_meets_threshold(0, T('5b'), 1)
    miss(game, '5b')
    assert not game._win_meets_threshold(0, T('5b'), 1)


def test_ordinary_nine_gates_has_no_discard_exception(game):
    p = game.players[0]
    p.hand = tiles('1112345678995b')
    p.river = [T('9b')]
    p.river_face_down = [False]
    assert not game._win_meets_threshold(0, T('9b'), 1)


@pytest.mark.parametrize('discard', ['1b', '9c', 'E', 'Wh'])
def test_thirteen_sided_orphans_any_terminal_or_honor_discard_blocks_all_ron(game, discard):
    p = game.players[0]
    p.hand = tiles('19b19c19dESWNRGWh')
    assert game._win_meets_threshold(0, T('S'), 1)
    p.river = [T(discard)]
    p.river_face_down = [False]
    game._called_river_tiles = {0: [0]}
    assert not game._win_meets_threshold(0, T('S'), 1)
    p.draw(T('S'))
    game._turn_flags = WinFlags(self_drawn=True)
    assert game._win_meets_threshold(0, T('S'))


def test_thirteen_sided_orphans_nonterminal_discard_is_allowed(game):
    p = game.players[0]
    p.hand = tiles('19b19c19dESWNRGWh')
    p.river = [T('5b')]
    assert game._win_meets_threshold(0, T('S'), 1)


def test_self_draw_ignores_both_ron_limits(game):
    p = game.players[0]
    p.river = [T('3b')]
    p.missed_ron_score = 99999
    p.missed_ron_tiles = {T('3b')}
    p.hand.append(T('3b'))
    game._turn_flags = WinFlags(self_drawn=True)
    assert game._win_meets_threshold(0, T('3b'))


def test_robbed_quad_uses_same_ron_limits_and_skip_is_available(game):
    game.players[0].river = [T('3b')]
    asyncio.run(game._begin_quad_rob_window(1, T('3b')))
    assert game._claim_options[0] == ['skip']
    game.players[0].river.clear()
    asyncio.run(game._begin_quad_rob_window(1, T('3b')))
    assert game._claim_options[0] == ['win', 'skip']


def test_added_quad_after_call_rejected_even_by_direct_request(game):
    p = game.players[0]
    p.has_declared_wait = False
    p.hand = tiles('123b456c789dE')
    p.add_call(Call(CallType.TRIPLET, [T('E')] * 3))
    assert not game._compute_turn_quad_options(p, p.hand[-1])['upgraded']
    asyncio.run(game._process_turn_action(0, {'action': 'upgraded_quad_declare', 'tile': 'E'}))
    assert game._pending_upgraded_quad is None
    assert p.hand.count(T('E')) == 1
    assert game.send.await_args.args[1]['type'] == 'error'
    p.draw(T('2d'))
    assert game._compute_turn_quad_options(p, p.hand[-1])['upgraded'] == ['E']
    game._begin_quad_rob_window = AsyncMock()
    asyncio.run(game._process_turn_action(0, {'action': 'upgraded_quad_declare', 'tile': 'E'}))
    game._begin_quad_rob_window.assert_awaited_once_with(0, T('E'))


def test_supplement_draw_offers_another_added_quad(game):
    p = game.players[0]
    p.has_declared_wait = False
    p.hand = tiles('123b456c789dE')
    p.add_call(Call(CallType.TRIPLET, [T('E')] * 3))
    p.missed_ron_score = 500
    p.missed_ron_tiles = {T('3b')}
    game.wall = SimpleNamespace(draw_supplement=lambda: T('2d'), remaining=lambda: 19)
    asyncio.run(game._begin_quad_draw(0))
    message = next(call.args[1] for call in game.send.await_args_list if call.args[1]['type'] == 'your_turn')
    assert 'upgraded_quad_declare' in message['options']
    assert message['quad_options']['upgraded'] == ['E']
    assert p.has_drawn
    assert p.missed_ron_score is None


def test_reset_for_new_hand_clears_restrictions(game):
    p = game.players[0]
    miss(game, '3b')
    p.has_drawn = True
    p.reset_for_new_hand()
    assert not p.has_drawn
    assert p.missed_ron_score is None
    assert not p.missed_ron_tiles


def test_reconnect_after_call_does_not_offer_added_quad(game):
    p = game.players[0]
    p.has_declared_wait = False
    p.hand = tiles('123b456c789dE')
    p.add_call(Call(CallType.TRIPLET, [T('E')] * 3))
    game.state = FSMState.PLAYER_TURN
    game.current_seat = 0
    game.wall.snapshot = lambda: {'remaining': 20}
    snapshot = game.snapshot(0)
    assert snapshot['legal_options'] == ['discard']
    assert snapshot['quad_options']['upgraded'] == []
    assert snapshot['drawn_tile'] is None


def test_redraw_resets_missed_ron_and_allows_added_quad(game):
    p = game.players[0]
    p.has_declared_wait = False
    p.hand = tiles('123b456c789dE')
    p.add_call(Call(CallType.TRIPLET, [T('E')] * 3))
    p.draw(T('E'))
    p.missed_ron_score = 500
    p.missed_ron_tiles = {T('3b')}
    game.wall = SimpleNamespace(draw=lambda: T('2d'), remaining=lambda: 19)
    game._continue_after_no_claim = GameState._continue_after_no_claim.__get__(game)
    asyncio.run(game._do_redraw(0, T('E')))
    assert p.has_drawn
    assert p.missed_ron_score is None
    assert not p.missed_ron_tiles
    assert game._compute_turn_quad_options(p, p.hand[-1])['upgraded'] == ['E']


@pytest.mark.parametrize('last_tile,robbing_quad', [(False, False), (True, False), (False, True)])
def test_claim_score_preview_includes_settlement_bonuses_and_survives_reconnect(game, last_tile, robbing_quad):
    game.wall = SimpleNamespace(remaining=lambda: 0 if last_tile else 20,
                                snapshot=lambda: {'remaining': 0 if last_tile else 20})
    if robbing_quad:
        asyncio.run(game._begin_quad_rob_window(1, T('3b')))
    else:
        asyncio.run(game._begin_await_claims(1, T('3b')))
    message = next(call.args[1] for call in game.send.await_args_list
                   if call.args[0] == 0 and call.args[1]['type'] == 'claim_window')
    expected = score_hand(game.players[0].hand, [], T('3b'),
                          WinFlags(declared_wait=True, last_tile=last_tile, robbing_quad=robbing_quad))
    assert message['win_score'] == expected.total_score
    assert game.snapshot(0)['win_score'] == expected.total_score


def test_tsumo_score_preview_includes_supplement_and_last_tile_bonuses(game):
    p = game.players[0]
    p.hand = tiles('12345678bEE')
    p.calls = [Call(CallType.QUAD, [T('1c')] * 4)]
    p.draw(T('3b'))
    game._turn_flags = WinFlags(self_drawn=True, after_quad=True, last_tile=True)
    expected = score_hand(p.hand[:-1], p.calls, T('3b'),
                          WinFlags(self_drawn=True, declared_wait=True, after_quad=True, last_tile=True))
    assert game._win_preview_score(0, T('3b')) == expected.total_score
