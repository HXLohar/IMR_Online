import asyncio
from unittest.mock import AsyncMock

import pytest

from game.fsm import GameState, FSMState
from game.player_state import PlayerState
from game.tiles import tile_from_str as T
from game.wall import Wall
from scoring.parsing import Call, CallType


def game_with_quads(counts, remaining=20):
    players = [PlayerState(i, f'Player {i}') for i in range(4)]
    for player, count in zip(players, counts):
        player.hand = [T('E'), T('E')]
        player.calls = [Call(CallType.CONCEALED_QUAD if i % 2 else CallType.QUAD, [T(f'{i+1}c')] * 4) for i in range(count)]
    game = GameState(players, AsyncMock(), AsyncMock())
    game.wall = Wall(seed=42)
    game.wall._draw_ptr = game.wall._supp_ptr - remaining
    game.state = FSMState.PLAYER_TURN
    game._begin_player_turn = AsyncMock()
    game._send_tenpai_details = AsyncMock()
    return game


def test_combined_four_quads_does_not_block_dfd():
    for counts in [(1,1,1,1), (2,2,0,0), (3,1,0,0)]:
        game = game_with_quads(counts)
        assert all(game._can_discard_face_down(p) for p in game.players)


def test_single_four_quad_holder_blocks_only_other_players():
    game = game_with_quads([4,0,0,0])
    game.players[1].pass_count = 1
    assert [game._can_discard_face_down(p) for p in game.players] == [True,False,False,False]
    asyncio.run(game._do_discard(1, T('E'), True))
    assert game.players[1].pass_count == 1 and len(game.players[1].hand) == 2
    assert not game.players[1].river
    game.send.assert_awaited_once()
    asyncio.run(game._do_discard(0, T('E'), True))
    assert game.players[0].pass_count == 1 and game.players[0].river_face_down == [True]
    # Existing DFDs remain intact, and snapshots advertise the restriction.
    assert game.players[1].pass_count == 1
    assert game.snapshot(1)['can_discard_face_down'] is False


def test_two_four_quad_holders_block_everyone():
    game = game_with_quads([4,0,4,0])
    assert not any(game._can_discard_face_down(p) for p in game.players)


def test_four_quad_holder_still_blocks_after_entering_overtime_spectator_seat():
    game = game_with_quads([4,0,0,0])
    game.overtime_active = True
    game.active_seats.discard(0)
    assert not game._can_discard_face_down(game.players[1])


def test_three_quads_and_a_triplet_do_not_count_as_four_quads():
    game = game_with_quads([3,0,0,0])
    game.players[0].calls.append(Call(CallType.TRIPLET, [T('7c')] * 3))
    assert all(game._can_discard_face_down(p) for p in game.players)


@pytest.mark.parametrize('overtime', [False, True])
def test_final_tile_rejects_dfd_without_mutating_discard(overtime):
    game = game_with_quads([0,0,0,0], remaining=0)
    game.overtime_active = overtime
    game.current_seat = 0
    assert not game.snapshot(0)['can_discard_face_down']
    asyncio.run(game.handle_player_action(0, {'action':'discard','tile':'E','face_down':True}))
    assert len(game.players[0].hand) == 2
    assert game.players[0].pass_count == 0 and not game.players[0].river
    game.send.assert_awaited_once()


def test_new_hand_does_not_inherit_four_quad_block():
    game = game_with_quads([4,0,0,0])
    assert not game._can_discard_face_down(game.players[1])
    for player in game.players:
        player.reset_for_new_hand()
    assert all(game._can_discard_face_down(p) for p in game.players)
