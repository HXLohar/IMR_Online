import json

import db


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'leaderboard.sqlite3')
    db.init_db()
    return db.create_user('winner', 'long enough password')['id']


def save(user, match, score=500, mode='room', overtime=False, when=1):
    replay = [{'scope': 'all', 'recorded_at': when, 'message': {'type': 'hand_result', 'winners': [
        {'seat': 0, 'final_score': score, 'win_type': 'ron', 'overtime': overtime,
         'hand': ['1c'], 'winning_tile': '1c', 'calls': [], 'fans': []},
        {'seat': 1, 'final_score': 999999, 'win_type': 'ron'}]}}]
    return db.save_match(match, mode, 1, replay, [], [{'user_id': user, 'seat': 0, 'score': 10000, 'rank': 1}])


def test_filters_ties_and_idempotency(tmp_path, monkeypatch):
    user = setup(tmp_path, monkeypatch)
    save(user, 'later', when=20)
    save(user, 'earlier', when=10, mode='matchmaking')
    save(user, 'ot', score=800, mode='matchmaking', overtime=True)
    save(user, 'practice', score=700, mode='practice')
    assert not save(user, 'later')
    rows = db.winning_hands_leaderboard()['items']
    assert [r['score'] for r in rows] == [800, 700, 500, 500]
    assert rows[2]['achieved_at'] == 10
    assert len(db.winning_hands_leaderboard(ranked_only=True)['items']) == 2
    assert len(db.winning_hands_leaderboard(exclude_overtime=True)['items']) == 3
    assert len(db.winning_hands_leaderboard(ranked_only=True, exclude_overtime=True)['items']) == 1


def test_pagination_and_backfill(tmp_path, monkeypatch):
    user = setup(tmp_path, monkeypatch)
    for i in range(107):
        save(user, str(i), score=100+i)
    page = db.winning_hands_leaderboard(5)
    assert page['total'] == 100 and page['pages'] == 5
    assert len(page['items']) == 20
    assert [r['rank'] for r in page['items']] == list(range(81, 101))
    with db._connect() as conn:
        conn.execute('DELETE FROM leaderboard_wins')
        conn.execute("DELETE FROM data_migrations WHERE id='leaderboard_wins_v1'")
    db.init_db()
    db.init_db()
    assert db.winning_hands_leaderboard()['items'][0]['score'] == 206
    with db._connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM leaderboard_wins').fetchone()[0] == 107


def test_historical_tie_uses_completion_time(tmp_path, monkeypatch):
    user = setup(tmp_path, monkeypatch)
    save(user, 'first')
    save(user, 'second')
    with db._connect() as conn:
        for match, timestamp in [('first', 10), ('second', 20)]:
            replay = json.loads(conn.execute('SELECT replay_json FROM matches WHERE id=?', (match,)).fetchone()[0])
            del replay[0]['recorded_at']
            conn.execute('UPDATE matches SET finished_at=?,replay_json=? WHERE id=?', (timestamp,json.dumps(replay),match))
        conn.execute('DELETE FROM leaderboard_wins')
        conn.execute("DELETE FROM data_migrations WHERE id='leaderboard_wins_v1'")
    db.init_db()
    assert [w['achieved_at'] for w in db.winning_hands_leaderboard()['items']] == [10,20]


def test_api_defaults_and_validation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import app
    user = setup(tmp_path, monkeypatch)
    save(user, 'public', overtime=True)
    with TestClient(app) as client:
        response = client.get('/api/leaderboard/winning-hands')
        assert response.status_code == 200
        assert len(response.json()['items']) == 1
        assert client.get('/api/leaderboard/winning-hands?exclude_overtime=true').json()['items'] == []
        assert client.get('/api/leaderboard/winning-hands?page=6').status_code == 422
        assert client.get('/api/leaderboard/winning-hands?page=0').status_code == 422
        assert client.get('/api/leaderboard/winning-hands?ranked_only=invalid').status_code == 422


def test_first_overtime_winner_keeps_original_achievement_time(tmp_path, monkeypatch):
    user = setup(tmp_path, monkeypatch)
    replay = [
        {'scope': 'all', 'recorded_at': 10, 'message': {'type': 'overtime_started', 'winner': {'seat': 0}}},
        {'scope': 'all', 'recorded_at': 30, 'message': {'type': 'hand_result', 'winners': [
            {'seat': 0, 'final_score': 500, 'overtime': False, 'win_type': 'ron'}]}},
        {'scope': 'all', 'recorded_at': 50, 'message': {'type': 'hand_result', 'winners': [
            {'seat': 0, 'final_score': 500, 'overtime': False, 'win_type': 'tsumo'}]}},
    ]
    db.save_match('overtime-start', 'matchmaking', 4, replay, [], [{'user_id':user,'seat':0,'score':10000,'rank':1}])
    assert [w['achieved_at'] for w in db.winning_hands_leaderboard()['items']] == [10,50]
