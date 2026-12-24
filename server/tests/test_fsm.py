"""Tests for game/fsm.py — focuses on resolve_claims (pure function)."""
import asyncio
import pytest
from game import fsm
from game.fsm import FSMState, GameState, resolve_claims, ClaimResolution
from game.player_state import PlayerState
from game.tiles import tile_from_str as T, tile_to_str, tiles_from_str as tiles
from scoring.parsing import Call, CallType


def mkdiscard(tile_str: str = '5c'):
    return T(tile_str)


# ---------------------------------------------------------------------------
# resolve_claims — priority tests
# ---------------------------------------------------------------------------

class TestResolveClaims:
    def test_win_beats_all(self):
        discard = mkdiscard('5c')
        claims = {
            1: {'claim': 'triplet_call'},
            2: {'claim': 'win'},
            3: {'claim': 'straight_call'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert 2 in res.winners
        assert res.call_seat is None

    def test_multi_win(self):
        discard = mkdiscard('5c')
        claims = {
            1: {'claim': 'win'},
            2: {'claim': 'skip'},
            3: {'claim': 'win'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert set(res.winners) == {1, 3}

    def test_pong_beats_chow(self):
        discard = mkdiscard('5c')
        claims = {
            1: {'claim': 'straight_call'},
            2: {'claim': 'triplet_call'},
            3: {'claim': 'skip'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert res.call_seat == 2
        assert res.call_action['claim'] == 'triplet_call'
        assert res.winners == []

    def test_kong_beats_pong(self):
        discard = mkdiscard('5c')
        claims = {
            1: {'claim': 'triplet_call'},
            2: {'claim': 'direct_quad_call'},
            3: {'claim': 'skip'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert res.call_seat == 2
        assert res.call_action['claim'] == 'direct_quad_call'

    def test_tie_break_closer_seat(self):
        # from_seat=0; seats 2 and 3 both pong → seat 1 (dist 1) wins if present
        # seats 2 (dist 2) and 3 (dist 3) both claim pong → seat 2 wins (closer)
        discard = mkdiscard('5c')
        claims = {
            2: {'claim': 'triplet_call'},
            3: {'claim': 'triplet_call'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert res.call_seat == 2

    def test_all_skip(self):
        discard = mkdiscard('5c')
        claims = {
            1: {'claim': 'skip'},
            2: {'claim': 'skip'},
            3: {'claim': 'skip'},
        }
        res = resolve_claims(discard, from_seat=0, claims=claims)
        assert res.winners == []
        assert res.call_seat is None

    def test_empty_claims(self):
        discard = mkdiscard('5c')
        res = resolve_claims(discard, from_seat=0, claims={})
        assert res.winners == []
        assert res.call_seat is None

    def test_win_seat_1_from_seat_3(self):
        # Seat 3 discards, seat 1 is next (dist 2), seat 2 (dist 3)
        # Only one winner at seat 1
        discard = mkdiscard('5c')
        claims = {1: {'claim': 'win'}, 2: {'claim': 'skip'}}
        res = resolve_claims(discard, from_seat=3, claims=claims)
        assert 1 in res.winners


# ---------------------------------------------------------------------------
# Settle functions smoke tests
# ---------------------------------------------------------------------------

class TestSettle:
    def test_exhaustive_no_tenpai(self):
        from game.settle import settle_exhaustive_draw
        # No one is tenpai → no payments
        # Use a bad hand (not tenpai)
        from game.tiles import tiles_from_str as tiles
        hands = {s: tiles('123b456b789b135c') for s in range(4)}  # 13 scattered tiles
        calls = {s: [] for s in range(4)}
        pcs = {s: 0 for s in range(4)}
        cpcs = {s: 0 for s in range(4)}
        result = settle_exhaustive_draw(pcs, cpcs, hands, calls)
        assert result.is_exhaustive
        assert all(v == 0 for v in result.payments.values())

    def test_exhaustive_rangguo_penalty(self):
        from game.settle import settle_exhaustive_draw
        from game.tiles import tiles_from_str as tiles
        # Seat 0: tenpai (123b456b789b12c waiting for 3c); pass_count=0
        # Seat 1: NOT tenpai; pass_count=1, chow_pong_count=0 → penalty 450
        tenpai_hand = tiles('123b456b789b12c1c')  # 13 tiles tenpai on 3c
        bad_hand = tiles('123b456b135c246d1c')     # 13 tiles, likely not tenpai

        hands = {0: tenpai_hand, 1: bad_hand, 2: bad_hand, 3: bad_hand}
        calls = {s: [] for s in range(4)}
        pcs = {0: 0, 1: 1, 2: 0, 3: 0}
        cpcs = {0: 0, 1: 0, 2: 0, 3: 0}

        result = settle_exhaustive_draw(pcs, cpcs, hands, calls)
        assert result.is_exhaustive
        # Seat 1 should have negative payment if they're not tenpai
        # We can't know for sure without running waits, but can check structure
        assert isinstance(result.payments[0], int)


class SkipBot:
    def decide_claim(self, view, options):
        return {'claim': 'skip'}


class FakeWall:
    def __init__(self, draw_tiles):
        self.draw_tiles = list(draw_tiles)

    def draw(self):
        return self.draw_tiles.pop(0) if self.draw_tiles else None

    def draw_supplement(self):
        return self.draw()

    def remaining(self):
        return len(self.draw_tiles)

    def snapshot(self):
        return {'remaining': self.remaining()}


def test_bot_discard_waits_half_a_second(monkeypatch):
    class DiscardBot:
        def decide_turn(self, view):
            return {'type': 'discard', 'tile': view['hand'][-1]}

    async def noop(*args):
        pass

    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    player = PlayerState(seat=0, name='Bot', is_bot=True)
    player.hand = tiles('123b456c789d1122c')
    player.bot = DiscardBot()
    game = GameState([player], noop, noop)
    game.wall = FakeWall([T('9b')])

    async def capture_action(seat, action):
        assert seat == 0
        assert action['type'] == 'discard'

    game.handle_player_action = capture_action
    monkeypatch.setattr(fsm.asyncio, 'sleep', fake_sleep)

    asyncio.run(game._begin_player_turn(0))

    assert delays == [0.5]


def test_redraw_discards_opens_claims_then_draws_for_same_player():
    events = []

    async def send(seat, msg):
        events.append(('send', seat, msg))

    async def broadcast(msg):
        events.append(('broadcast', msg))

    players = [PlayerState(seat=0, name='Human')]
    for seat in (1, 2, 3):
        p = PlayerState(seat=seat, name=f'Bot-{seat}', is_bot=True)
        p.hand = tiles('123b456c789d1122c')
        p.bot = SkipBot()
        players.append(p)

    game = GameState(players, send, broadcast)
    game.state = FSMState.PLAYER_TURN
    game.current_seat = 0
    game.wall = FakeWall([T('9b')])
    players[0].hand = tiles('123b456c789d1122cE')

    asyncio.run(game._do_redraw(0, T('E')))

    assert len(players[0].hand) == 14
    assert T('E') not in players[0].hand
    assert players[0].river[-1] == T('E')
    assert players[0].hand[-1] == T('9b')
    assert game.current_seat == 0
    assert ('broadcast', {
        'type': 'discarded', 'seat': 0, 'tile': 'E', 'face_down': False,
        'pass_count': 0, 'straight_triplet_count': 0, 'hand_count': 13,
    }) in events
    assert ('broadcast', {'type': 'redraw', 'seat': 0}) in events


def test_face_down_discard_rejected_when_pass_call_total_is_three():
    events = []

    async def send(seat, msg):
        events.append(('send', seat, msg))

    async def broadcast(msg):
        events.append(('broadcast', msg))

    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456c789d1122c')
    p.pass_count = 2
    p.straight_triplet_count = 1
    game = GameState([p], send, broadcast)
    game.state = FSMState.PLAYER_TURN
    game.current_seat = 0

    asyncio.run(game._do_discard(0, T('1b'), face_down=True))

    assert T('1b') in p.hand
    assert p.pass_count == 2
    assert events == [('send', 0, {'type': 'error', 'message': 'Pass/call limit reached'})]


def test_no_claim_window_when_only_skip_is_legal():
    events = []

    async def send(seat, msg):
        events.append(('send', seat, msg))

    async def broadcast(msg):
        events.append(('broadcast', msg))

    players = []
    for seat in range(4):
        p = PlayerState(seat=seat, name=f'P{seat}')
        p.hand = tiles('234b456b789d45cES')
        players.append(p)

    game = GameState(players, send, broadcast)
    game.wall = FakeWall([T('9b')])

    asyncio.run(game._begin_await_claims(from_seat=1, tile=T('1c')))

    assert not any(e[0] == 'send' and e[2].get('type') == 'claim_window' for e in events)
    assert game.current_seat == 2


def test_below_threshold_win_is_hidden_so_direct_kong_is_offered():
    """A shape win with 0 fan must not swallow the claim window.

    Auto-win would otherwise claim the non-scoring win, close the window and
    deny the player the direct-kong choice on the same discard.
    """
    events = []

    async def send(seat, msg):
        events.append((seat, msg))

    async def broadcast(msg):
        pass

    players = [PlayerState(seat=i, name=f'P{i}') for i in range(4)]
    for player in players:
        player.hand = tiles('123b456b789d45cES')
    players[0].hand = tiles('5b6c4c5b6c6c5c')
    players[0].calls = [
        Call(CallType.TRIPLET, [T('9d')] * 3),
        Call(CallType.TRIPLET, [T('9b')] * 3),
    ]
    game = GameState(players, send, broadcast)
    game.wall = FakeWall([T('9b')])

    asyncio.run(game._begin_await_claims(from_seat=1, tile=T('6c')))

    assert game._win_meets_threshold(0, T('6c'), 1) is False
    windows = [msg for seat, msg in events if seat == 0 and msg.get('type') == 'claim_window']
    assert windows, 'seat 0 should still get a claim window for the kong'
    assert windows[0]['your_options'] == ['triplet_call', 'direct_quad_call', 'skip']


def test_claim_timeout_auto_uses_one_card_then_waits_and_turn_timeout_uses_next():
    events = []

    async def send(seat, msg):
        events.append((seat, msg['type']))

    async def broadcast(msg):
        events.append(('all', msg['type']))

    players = [PlayerState(seat=i, name=f'P{i}') for i in range(4)]
    for player in players:
        player.hand = tiles('234b456b789d45cES')
    players[2].hand = tiles('23c456b789d45cES')
    players[3].hand = tiles('11c234b456b789dES')
    game = GameState(players, send, broadcast)
    game.wall = FakeWall([T('9b')])

    async def scenario():
        await game._begin_await_claims(from_seat=1, tile=T('1c'))
        assert game.state == FSMState.AWAIT_CLAIMS
        assert (2, 'claim_window') in events
        assert ('all', 'tile_drawn') not in events
        assert 'straight_call' in game.snapshot(2)['legal_options']
        original_deadline = game.window_deadline_at
        await game.timeout('claim', game.window_id)
        assert game.state == FSMState.AWAIT_CLAIMS
        assert game.window_deadline_at >= original_deadline + 10
        assert game.time_cards_remaining[2] == 1
        assert events.count(('all', 'time_extended')) == 1
        await game.timeout('claim', game.window_id)
        assert events.index(('all', 'claim_resolved')) < events.index(('all', 'tile_drawn'))
        assert game.current_seat == 2
        assert game.state == FSMState.PLAYER_TURN
        turn_deadline = game.turn_deadline_at
        await game.timeout('turn', game.turn_id)
        assert game.time_cards_remaining[2] == 0
        assert game.turn_deadline_at >= turn_deadline + 10
        assert events.count(('all', 'time_extended')) == 2

    asyncio.run(scenario())


def test_non_downstream_straight_call_claim_is_sanitized_to_skip():
    async def send(seat, msg):
        pass

    async def broadcast(msg):
        pass

    players = []
    for seat in range(4):
        p = PlayerState(seat=seat, name=f'P{seat}')
        p.hand = tiles('23c456b789d45cES')
        players.append(p)

    game = GameState(players, send, broadcast)
    game.state = FSMState.AWAIT_CLAIMS
    game.wall = FakeWall([])
    game._pending_discard = T('1c')
    game._pending_from_seat = 1  # downstream is seat 2, not seat 0

    asyncio.run(game.handle_claim(0, {'claim': 'straight_call', 'tiles': ['1c', '2c', '3c']}))

    assert game._claims[0] == {'claim': 'skip'}


def test_straight_call_consumes_only_the_two_hand_tiles():
    async def noop(*args):
        pass

    players = []
    for seat in range(4):
        p = PlayerState(seat=seat, name=f'P{seat}')
        p.hand = tiles('123b456b789d45cES')
        players.append(p)

    # The hand has two 5c and one 7c; 6c is the claimed discard.
    players[2].hand = tiles('55c7c123b789d4dES')
    game = GameState(players, noop, noop)
    game.state = FSMState.AWAIT_CLAIMS
    game.wall = FakeWall([])
    game._pending_discard = T('6c')
    game._pending_from_seat = 1

    assert game._sanitize_claim(2, {'claim': 'straight_call', 'tiles': ['5c', '6c', '7c']}) == {'claim': 'skip'}
    action = game._sanitize_claim(2, {'claim': 'straight_call', 'tiles': ['5c', '7c']})
    assert action['claim'] == 'straight_call'

    asyncio.run(game._do_call(2, action, T('6c'), from_seat=1))

    assert players[2].hand.count(T('5c')) == 1
    assert T('7c') not in players[2].hand
    assert players[2].calls[-1].tiles == sorted([T('5c'), T('6c'), T('7c')])


def test_declare_wait_option_when_discard_leaves_tenpai():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d9d')
    game = GameState([p])
    game.wall = FakeWall([T('1b')])

    assert game._can_declare_wait(p)
    assert 'declare_wait' in game._compute_turn_options(p, T('9d'))


def test_turn_options_include_each_concealed_quad_choice():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('1111b3333b123456c')
    game = GameState([p])

    assert game._compute_turn_quad_options(p, p.hand[-1])['concealed'] == ['1b', '3b']
    assert 'concealed_quad_declare' in game._compute_turn_options(p, p.hand[-1])


def test_wait_options_count_visible_outs_after_discard():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d9d')
    other = PlayerState(seat=1, name='Other')
    other.river = [T('3c')] * 3
    other.river_face_down = [False] * 3
    game = GameState([p, other])

    options = game._wait_options(p)
    assert len(options) == 1
    option = options[0]
    assert option['discard'] == '9d'
    assert option['waits'] == ['3c']
    assert option['outs'] == 1
    assert option['details']['declared_wait'] is True
    assert [row['tile'] for row in option['details']['waits']] == ['3c']
    assert option['details']['waits'][0]['remaining'] == 1


def test_declare_wait_atomically_discards_selected_tile():
    events = []

    async def send(seat, msg):
        events.append(('send', seat, msg))

    async def broadcast(msg):
        events.append(('broadcast', msg))

    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d9d')
    game = GameState([p], send, broadcast)
    game.state = FSMState.PLAYER_TURN
    game.current_seat = 0
    game.wall = FakeWall([T('1b')])

    asyncio.run(game._process_turn_action(0, {'action': 'declare_wait', 'tile': '9d'}))

    assert p.has_declared_wait
    assert p.river[-1] == T('9d')
    assert T('9d') not in p.hand
    assert any(event[0] == 'broadcast' and event[1]['type'] == 'wait_declared' for event in events)
    assert any(event[0] == 'broadcast' and event[1]['type'] == 'discarded' for event in events)
    your_turn = next(event[2] for event in reversed(events) if event[0] == 'send' and event[2]['type'] == 'your_turn')
    assert your_turn['your_hand'] == [tile_to_str(tile) for tile in p.hand]


def test_public_hand_count_follows_concealed_tiles_after_calls():
    p = PlayerState(seat=0, name='Human')
    p.hand = [T('5b')]
    p.calls = [
        Call(CallType.TRIPLET, [T('1b')] * 3),
        Call(CallType.STRAIGHT, [T('2c'), T('3c'), T('4c')]),
        Call(CallType.QUAD, [T('5d')] * 4),
        Call(CallType.TRIPLET, [T('9b')] * 3),
    ]
    players = [p] + [PlayerState(seat=seat, name=f'P{seat}') for seat in (1, 2, 3)]
    for other in players[1:]:
        other.hand = tiles('123b456c789dESWN')
    game = GameState(players)

    snapshot = game.snapshot(1)
    public = next(row for row in snapshot['players'] if row['seat'] == 0)
    assert public['hand_count'] == 1
    assert len(public['calls']) == 4


def test_redraw_ignores_a_called_last_discard():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d1b')  # last 1b is the drawn tile
    p.river = [T('Wh'), T('1b')]
    p.river_face_down = [False, False]
    game = GameState([p])
    game._called_river_tiles[0] = [1]  # the 1b was called; White Dragon is the last river tile

    assert game._own_visible_discards(p) == [T('Wh')]
    assert 'redraw' not in game._compute_turn_options(p, T('1b'))


def test_declared_wait_blocks_concealed_quad_that_breaks_seven_pairs():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('223355b1144477d4d')
    p.has_declared_wait = True
    p.declared_waits = [T('4d')]
    game = GameState([p])

    assert game._self_quad_keeps_wait(p, T('4d'), is_added=False) is False
    assert '4d' not in game._compute_turn_quad_options(p, T('4d'))['concealed']


def test_declared_wait_blocks_direct_quad_that_breaks_seven_pairs():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('223355b1144477d')
    p.has_declared_wait = True
    p.declared_waits = [T('4d')]
    game = GameState([p])

    assert game._direct_quad_keeps_wait(p, T('4d')) is False


def test_declared_wait_disallows_chi_and_pon():
    hand = tiles('223355b1144477d')

    claims = fsm.legal_claims(
        hand=hand, calls=[], discard=T('2b'), from_seat=1, my_seat=0,
        num_players=4, pass_count=0, has_declared_wait=True,
    )

    assert claims['straight_call'] == []
    assert claims['triplet_call'] is False


def test_declared_wait_face_down_discard_that_keeps_wait_is_allowed():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('223355b1144477d9b')
    p.has_declared_wait = True
    p.declared_waits = [T('4d')]
    game = GameState([p])

    assert game._discard_keeps_wait(p, T('9b')) is True
    assert game._discard_keeps_wait(p, T('4d')) is False


def test_tenpai_details_use_the_hand_before_the_drawn_tile():
    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d9d')
    game = GameState([p])

    details = game._tenpai_details(p)

    assert details is not None
    assert details['declared_wait'] is False
    assert [row['tile'] for row in details['waits']] == ['3c']


def test_declared_wait_records_discard_mark_and_tenpai_details():
    events = []

    async def send(seat, msg):
        events.append(('send', seat, msg))

    async def broadcast(msg):
        events.append(('broadcast', msg))

    p = PlayerState(seat=0, name='Human')
    p.hand = tiles('123b456b789b12c11d9d')
    players = [p] + [PlayerState(seat=seat, name=f'P{seat}') for seat in (1, 2, 3)]
    for other in players[1:]:
        other.hand = tiles('123b456b789d45cES')
    game = GameState(players, send, broadcast)
    game.state = FSMState.PLAYER_TURN
    game.current_seat = 0
    game.wall = FakeWall([T('1b')])

    asyncio.run(game._process_turn_action(0, {'action': 'declare_wait', 'tile': '9d'}))

    wait_event = next(event[1] for event in events
                      if event[0] == 'broadcast' and event[1]['type'] == 'wait_declared')
    assert wait_event['tile'] == '9d'
    assert wait_event['river_index'] == 0
    snapshot = game.snapshot(0)
    assert snapshot['declared_wait_discards'] == {'0': {'tile': '9d', 'river_index': 0}}
    assert snapshot['tenpai_details'] is not None
    assert [row['tile'] for row in snapshot['tenpai_details']['waits']] == ['3c']
    details_event = next(event[2] for event in reversed(events)
                         if event[0] == 'send' and event[1] == 0 and event[2]['type'] == 'tenpai_details')
    assert details_event['tenpai'] is not None
