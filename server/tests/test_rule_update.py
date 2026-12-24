"""Scoring branches, opening quad, first-win credit and hidden claim pauses."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import db
from game.fsm import GameState
from game.player_state import PlayerState
from game.tiles import tile_from_str as T, tiles_from_str
from scoring.fan import calculate_score, load_fans_from_csv
from scoring.parsing import analyze_hand, Call, CallType


def best(hand):
    return max((calculate_score(e) for e in analyze_hand(hand)['explanations']),
               key=lambda score: score.total_score)


def test_branches_and_mangan():
    fans = load_fans_from_csv()
    assert not {115, 121, 266}.intersection(fans)
    assert all(f.is_excellence == (f.value >= 2000) for f in fans.values())
    for hand, expected in [
        ('2223334445b777d + 5b*', {124: 2500, 264: 800}),
        ('[4444b][666b]5557778b + 8b*', {116: 5500}),
        ('19b 19c 19d ESWNRGWh + 9d*', {122: 3500}),
        ('[222b][333b]444b789c 5b + 5b', {264: 1600}),
        ('[222b][333b]444b789c R + R', {264: 900}),
    ]:
        scored = best(hand)
        assert {a.fan.id: a.score for a in scored.achieved_fans} == expected
    assert fans[264].value == 900 and fans[116].value == 4500


def game():
    return GameState([PlayerState(i, str(i)) for i in range(4)], AsyncMock(), AsyncMock())


@pytest.mark.parametrize('previous', [False, True])
def test_quad_supplement_uses_only_own_discard_history(previous):
    g = game()
    g.wall = SimpleNamespace(remaining=lambda: 20, draw_supplement=lambda: T('1b'))
    g.players[0].river = [T('E')]
    p = g.players[1]
    p.hand = tiles_from_str('23456b77c')
    p.calls = [Call(CallType.CONCEALED_QUAD, [T('9c')] * 4), Call(CallType.QUAD, [T('E')] * 4)]
    if previous:
        p.river, p.river_face_down = [T('1d')], [False]
    asyncio.run(g._begin_quad_draw(1))
    preview = next(c.args[1] for c in g.send.await_args_list if c.args[1]['type'] == 'your_turn')
    assert 'tsumo' in preview['options']
    g._end_hand = AsyncMock()
    asyncio.run(g._do_tsumo(1, T('1b')))
    winner = g._end_hand.await_args.args[0].winners[0]
    assert preview['win_score'] == winner.final_score
    ids = {a.fan.id for a in winner.scoring.achieved_fans}
    if previous:
        assert 407 in ids and 125 not in ids
    else:
        assert ids == {125, 252}
        assert winner.final_score == 5800


def test_pause_history_eligibility_and_cap(monkeypatch):
    g = game()
    g.wall = SimpleNamespace(remaining=lambda: 20)
    monkeypatch.setattr('game.fsm.secrets.randbelow', lambda n: 0 if n == 100 else n - 1)
    for p in g.players:
        p.river = [T('1c')] * 3
    p.river.pop()
    assert g._claim_delay(T('1b'), False) == 0
    p.river.append(T('2c'))
    assert g._claim_delay(T('2b'), True) == 0
    g._claim_options = {1: ['skip'], 2: ['win', 'skip']}
    assert g._claim_delay(T('3b'), False) == 0
    g._claim_options[2] = ['skip']
    assert g._claim_delay(T('3b'), False) == 0
    for tile in ('4b', '5b', '6b', '7b', '8b'):
        assert g._claim_delay(T(tile), False) == 4
    assert g._claim_delay(T('9b'), False) == 0


def test_first_branch_pays_parent_once_and_merges_history(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'progress.sqlite3')
    db.init_db()
    uid = db.create_user('branch', 'long enough password')['id']

    def rewards(n, value):
        winner = dict(final_score=value, win_type='ron', mangan=False,
                      fans=[dict(id=264, base_value=value)])
        result = db.award_win('match', n, uid, winner, include_sources=True)
        return [s for s in result['sources'] if s['type'] == 'first_fan']

    first, = rewards(1, 1600)
    assert first['score'] == 900 and first['fan_id'] == 264 and first['earned'] == 5400
    assert not rewards(2, 900)
    with db._connect() as conn:
        conn.execute("DELETE FROM data_migrations WHERE id='fan_branches_v1'")
        conn.execute('INSERT INTO fan_win_counts VALUES (?,266,3,1)', (uid,))
        conn.execute('INSERT INTO first_won_fans VALUES (?,266)', (uid,))
    db.init_db()
    db.init_db()
    with db._connect() as conn:
        assert [tuple(r) for r in conn.execute('SELECT * FROM fan_win_counts')] == [(uid, 264, 5, 1)]
        assert [tuple(r) for r in conn.execute('SELECT * FROM first_won_fans')] == [(uid, 264)]


def test_pause_precedes_resolution_and_never_opens_a_fake_claim(monkeypatch):
    g = game()
    g.wall = SimpleNamespace(remaining=lambda: 20)
    for player in g.players:
        player.hand = tiles_from_str('123b456b111cEE78d')
        player.river = [T('9b')] * 3
    events = []

    async def sleep(seconds):
        events.append(seconds)

    async def broadcast(message):
        events.append(message['type'])

    async def advance():
        events.append('advance')

    g.broadcast = broadcast
    g._continue_after_no_claim = advance
    monkeypatch.setattr('game.fsm.secrets.randbelow', lambda n: 0)
    monkeypatch.setattr('game.fsm.asyncio.sleep', sleep)
    asyncio.run(g._begin_await_claims(0, T('R')))
    assert events == [1.5, 'claim_resolved', 'advance']
    g.send.assert_not_awaited()


@pytest.mark.parametrize('hand', [
    '[123c]456789c EEE W + W',
    '123456789c WWW E + E',
    '[EEEE]123456789c W + W',
    '[WWWW*]123456789c E + E',
])
def test_great_wall_suppresses_its_components(hand):
    result = best(hand)
    assert {202, 304, 258, 310} <= {fan.id for fan in result.detected_fans}
    scores = {a.fan.id: a.score for a in result.achieved_fans}
    assert scores[310] == 1200
    assert not {202, 304, 258}.intersection(scores)


@pytest.mark.parametrize('hand', [
    '123456789b EEE W + W',
    '123456789c EEE S + S',
    '123456789c NNN W + W',
    '123456678c EEE W + W',
])
def test_great_wall_requires_characters_dragon_and_both_winds(hand):
    assert 310 not in {a.fan.id for a in best(hand).achieved_fans}


@pytest.mark.parametrize('hand, qualifies', [
    ('[7777c][8888c][9999c]11c78b + 9b', False),  # 98 Characters, despite 24 Bamboo
    ('[7777c][8888c][9999c]22cEE + E', True),  # 100 plus an honor triplet
    ('[7777c][8888c][9999c]111c E + E', False),  # 99
    ('[7777c][8888c][9999c]22c34d + 5d', True),  # 100
    ('[7777c*][8888c][9999c]33c34d + 5d', True),  # 102
    ('[7777d][8888d][9999d]22d34c + 5c', False),
    ('[666c][777c][888c]999c5c + 5c', True),  # 100 without quads
    ('7777888899996c + 6c', True),  # 108, seven pairs
])
def test_million_lions_counts_only_character_tiles(hand, qualifies):
    results = [calculate_score(e) for e in analyze_hand(hand)['explanations']]
    assert results
    for result in results:
        fans = {a.fan.id: a.fan for a in result.achieved_fans}
        assert (126 in fans) is qualifies
        if qualifies:
            assert fans[126].value == 4000 and fans[126].is_excellence
