import asyncio
import sqlite3
from datetime import datetime

from tests.registration import answer_question
import db
from game.fsm import GameState
from game.player_state import PlayerState
from multiplayer import Match, Seat
from progression import LEVEL_TOTALS, fan_level, level_progress, win_exp
from scoring.fan import load_fans_from_csv
from scoring.parsing import parse_hand


def test_levels_and_win_multipliers():
    assert len(LEVEL_TOTALS) == 100
    assert LEVEL_TOTALS[1] == 1400
    assert LEVEL_TOTALS[-1] == 32_267_000
    assert level_progress(0)['level'] == 1
    assert level_progress(1400)['level'] == 2
    assert level_progress(LEVEL_TOTALS[-1])['level'] == 100
    assert level_progress(LEVEL_TOTALS[-1])['level_progress'] == 1
    assert [fan_level(value) for value in (50, 200, 400, 800, 1200, 2000, 4000, 6000)] == list(range(1, 9))
    assert win_exp(800, True, False) == 3600
    assert win_exp(5000, True, True) == 37500


def test_updated_fan_values_match_workbook():
    fans = load_fans_from_csv()
    expected = {125: 5500, 119: 4500, 262: 1200, 264: 900, 205: 1500, 255: 1200,
                124: 2500, 302: 2500, 117: 3500, 116: 4500,
                301: 1500, 308: 800, 407: 400, 411: 800}
    assert {fan_id: fans[fan_id].value for fan_id in expected} == expected


def test_win_awards_are_daily_first_time_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'exp.sqlite3')
    db.init_db()
    user = db.create_user('winner', 'long enough password')
    now = datetime(2026, 11, 23)
    monkeypatch.setattr(db.time, 'gmtime', lambda: now.timetuple())
    winner = {'final_score': 800, 'win_type': 'tsumo', 'mangan': False,
              'fans': [{'id': 401, 'base_value': 300}, {'id': 407, 'base_value': 400}]}
    assert db.award_win('m1', 1, user['id'], winner) == 8000
    assert db.award_win('m1', 1, user['id'], winner) == 0
    assert db.award_win('m1', 2, user['id'], winner) == 4400
    assert db.award_win('m1', 3, user['id'], winner) == 4100
    assert db.award_win('m1', 4, user['id'], winner) == 3600
    now = datetime(2026, 11, 24)
    assert db.award_win('m2', 1, user['id'], winner) == 4800
    assert db.profile(user['id'])['total_exp'] == 24_900


def test_profile_records_hands_ron_tsumo_and_top_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'profile.sqlite3')
    db.init_db()
    user = db.create_user('stats_user', 'long enough password')
    uid = user['id']

    ron = {'scope': 'all', 'message': {'type': 'hand_result', 'winners': [{
        'seat': 0, 'win_type': 'ron', 'final_score': 3000, 'payment_multiplier': 2,
        'overtime': True, 'winning_tile': '3b',
        'hand': ['1b', '2b', '3b'], 'calls': [],
        'fans': [{'id': 101, 'name': '大三元', 'name_e': 'Daisangen', 'value': 3000,
                  'base_value': 3000, 'level': 5}],
    }]}}
    tsumo = {'scope': 'all', 'message': {'type': 'hand_result', 'winners': [{
        'seat': 0, 'win_type': 'tsumo', 'final_score': 2500, 'payment_multiplier': 3,
        'overtime': False, 'winning_tile': '4b',
        'hand': ['2b', '2b', '3b', '3b'], 'calls': [],
        'fans': [
            {'id': 102, 'name': '三槓', 'name_e': 'Three Kans', 'value': 1200,
             'base_value': 1200, 'level': 4},
            {'id': 103, 'name': '槓上開花', 'name_e': 'Kong Flower', 'value': 1300,
             'base_value': 1300, 'level': 4},
        ],
    }]}}
    draw = {'scope': 'all', 'message': {'type': 'draw_result'}}
    replay = [ron, tsumo, draw]
    results = [{'seat': 0, 'name': 'stats_user', 'score': 25000, 'rank': 1}]
    players = [{'user_id': uid, 'seat': 0, 'score': 25000, 'rank': 1}]

    db.save_match('room-stats', 'room', 4, replay, results, players, {})
    profile = db.profile(uid)
    assert profile['games'] == 1
    assert profile['hands'] == 3
    assert profile['ron_wins'] == 1
    assert profile['tsumo_wins'] == 1
    assert profile['wins'] == 1
    assert profile['average_score'] == 25000
    assert [w['base_score'] for w in profile['top_wins']] == [3000, 2500]
    assert [w['score'] for w in profile['top_wins']] == [6000, 7500]
    assert profile['top_wins'][0]['fans'][0]['name_c'] == '大三元'

    db.save_match('test-stats', 'test', 4, replay, results, players, {})
    after = db.profile(uid)
    assert after['games'] == 1
    assert after['hands'] == 3
    assert after['ron_wins'] == 1
    assert after['tsumo_wins'] == 1

    # The internal test room (63549000) is the special case that counts, while
    # the sample test mode and practice mode do not.
    db.save_match('test-room-stats', 'test_room', 4, replay, results, players, {})
    test_room_profile = db.profile(uid)
    assert test_room_profile['games'] == 2
    assert test_room_profile['hands'] == 6
    assert test_room_profile['ron_wins'] == 2
    assert test_room_profile['tsumo_wins'] == 2
    db.save_match('practice-stats', 'practice', 1, replay, results, players, {})
    practice_profile = db.profile(uid)
    assert practice_profile['games'] == 2
    assert practice_profile['hands'] == 6
    assert practice_profile['ron_wins'] == 2
    assert practice_profile['tsumo_wins'] == 2

    # Simulate the one-time migration over existing match records for every user.
    second = db.create_user('second_user', 'long enough password')
    with db._connect() as conn:
        conn.execute('DELETE FROM profile_hand_stats')
        conn.execute("DELETE FROM data_migrations WHERE id='profile_hand_stats_v1'")
    db.init_db()
    restored = db.profile(uid)
    assert restored['hands'] == 6
    assert restored['ron_wins'] == 2
    assert restored['tsumo_wins'] == 2
    assert [w['base_score'] for w in restored['top_wins']] == [3000, 3000, 2500]
    other = db.profile(second['id'])
    assert other['hands'] == 0
    assert other['ron_wins'] == 0
    assert other['tsumo_wins'] == 0
    assert other['top_wins'] == []


def test_achievements_require_claim_once(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'achievements.sqlite3')
    db.init_db()
    user = db.create_user('winner', 'long enough password')
    uid = user['id']
    assert db.unlock_achievements(uid, ['sharp_instinct', 'phoenix_escape']) == ['sharp_instinct', 'phoenix_escape']
    assert db.unlock_achievements(uid, ['sharp_instinct']) == []
    assert db.profile(uid)['total_exp'] == 0
    assert db.claim_achievement(uid, 'sharp_instinct') == 20_000
    assert db.profile(uid)['total_exp'] == 20_000
    try:
        db.claim_achievement(uid, 'sharp_instinct')
        assert False, 'duplicate claim accepted'
    except ValueError:
        pass
    assert db.achievements(uid)[0]['claimed_at'] is not None


def test_existing_users_table_migrates(tmp_path, monkeypatch):
    path = tmp_path / 'old.sqlite3'
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, created_at REAL)')
        conn.execute("INSERT INTO users VALUES (1, 'old', 'unused', 0)")
    monkeypatch.setattr(db, 'DB_PATH', path)
    db.init_db()
    assert db.profile(1)['total_exp'] == 0


def test_catalog_and_claim_http_routes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import app

    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'api.sqlite3')
    with TestClient(app) as client:
        assert client.get('/api/fans').status_code == 401
        user = client.post('/api/auth/register', json={**answer_question(client),
            'username': 'catalog_user', 'password': 'long enough password',
        }).json()['user']
        fans = client.get('/api/fans').json()['fans']
        assert len(fans) == 81
        assert next(fan for fan in fans if fan['id'] == 264)['level'] == 4
        example_fan = next(fan for fan in fans if fan['id'] == 103)
        assert example_fan['desc_c'] and example_fan['desc_e']
        assert example_fan['example']['winning_tile'] == '3b'
        assert example_fan['example']['hand']
        assert client.get('/api/profile').json()['level'] == 1
        assert len(client.get('/api/achievements').json()['achievements']) == 4
        assert client.post('/api/achievements/sharp_instinct/claim').status_code == 409
        db.unlock_achievements(user['id'], ['sharp_instinct'])
        claimed = client.post('/api/achievements/sharp_instinct/claim')
        assert claimed.status_code == 200
        assert claimed.json()['profile']['total_exp'] == 20_000
        assert client.post('/api/achievements/sharp_instinct/claim').status_code == 409


def test_match_awards_eligible_modes_and_unlocks_win_achievements(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'match.sqlite3')
    monkeypatch.setenv('IMR_HAND_PAUSE_SECONDS', '0')
    db.init_db()
    user = db.create_user('winner', 'long enough password')
    sent = []

    async def send(uid, msg):
        sent.append((uid, msg))

    async def broadcast(*_):
        pass

    async def no_deal():
        pass

    result = {'type': 'hand_result', 'winners': [{
        'seat': 0, 'final_score': 3000, 'win_type': 'tsumo', 'mangan': True,
        'cumulative_mangan': True,
        'fans': [{'id': 407, 'base_value': 400}, {'id': 409, 'base_value': 500}],
    }]}
    seats = [Seat(user['id'], 'winner'), Seat(bot='discard_only'),
             Seat(bot='discard_only'), Seat(bot='discard_only')]

    async def play(mode, match_id):
        match = Match(match_id, mode, 2, seats, send, broadcast)
        match.hand_no = 1
        monkeypatch.setattr(match, '_prepare_wall', lambda: None)
        monkeypatch.setattr(match.game, '_deal', no_deal)
        await match._hand_complete(result)

    asyncio.run(play('practice', 'practice'))
    assert db.profile(user['id'])['total_exp'] == 0
    asyncio.run(play('room', 'room'))
    assert db.profile(user['id'])['total_exp'] == 28_200
    unlocked = {item['id'] for item in db.achievements(user['id']) if item['unlocked_at']}
    assert unlocked == {'cumulative_mangan', 'double_joy'}
    assert any(msg['type'] == 'progression_award' for _, msg in sent)


def test_face_down_discard_counts_only_eligible_opponents(monkeypatch):
    monkeypatch.delenv('IMR_DISABLE_WIN_THRESHOLD', raising=False)
    monkeypatch.delenv('IMR_WIN_THRESHOLD_MODE', raising=False)
    monkeypatch.delenv('IMR_MIN_WIN_SCORE', raising=False)
    high, _ = parse_hand('19b 19c 19d ESWNRRWh + G')
    low, _ = parse_hand('123b456c789d111cG + G')
    players = [PlayerState(seat=i, name=str(i)) for i in range(4)]
    players[0].hand = [high.winning_tile]
    for i, hand in enumerate((high, high, low), start=1):
        players[i].hand = list(hand.hand_tiles)
    awarded = []

    async def send(*_):
        pass

    async def achievement(seat, ids):
        awarded.append((seat, ids))

    game = GameState(players, send, send, achievement_fn=achievement)
    game._begin_player_turn = send
    asyncio.run(game._do_discard(0, high.winning_tile, True))
    assert awarded == [(0, ['sharp_instinct'])]
    players[0].hand = [high.winning_tile]
    players[3].hand = list(high.hand_tiles)
    asyncio.run(game._do_discard(0, high.winning_tile, True))
    assert awarded[-1] == (0, ['sharp_instinct', 'phoenix_escape'])
