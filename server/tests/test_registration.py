from collections import Counter

import pytest
from fastapi.testclient import TestClient

import db
from app import app
from game import registration
from game.tiles import ALL_TILES, tile_from_str, tile_to_str
from scoring.parsing import find_decompositions
from tests.registration import answer_question


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'quiz.sqlite3')
    with TestClient(app) as client:
        yield client


def test_only_standard_two_and_three_way_questions():
    sizes = set()
    for _ in range(100):
        hand, choices, answers = registration.make_question()
        assert len(hand) == 13 and max(Counter(hand).values()) <= 4
        assert len(choices) == len(set(choices)) == 8
        assert set(answers) <= set(choices)
        assert len(answers) in (2, 3)
        sizes.add(len(answers))
        tiles = [tile_from_str(t) for t in hand]
        expected = {tile_to_str(t) for t in ALL_TILES
                    if tiles.count(t) < 4 and find_decompositions(tiles + [t], 4)}
        assert set(answers) == expected
    assert sizes == {2, 3}


def test_registration_requires_fresh_exact_answer(client):
    user = {'username': 'new_player', 'password': 'test-password'}
    url = '/api/auth/register'
    assert client.post(url, json=user).status_code == 422
    for mistake in ('missing', 'extra', 'duplicate'):
        response = client.post('/api/auth/registration-question')
        question = response.json()
        assert set(question) == {'challenge_id', 'hand', 'choices'}
        assert response.headers['cache-control'] == 'no-store'
        hand = [tile_from_str(t) for t in question['hand']]
        correct = [tile_to_str(t) for t in registration.waits(hand, [])]
        other = next(t for t in question['choices'] if t not in correct)
        errors = {'missing': correct[:-1], 'extra': correct + [other], 'duplicate': correct + correct[:1]}
        data = {**user, 'challenge_id': question['challenge_id'], 'selected_tiles': errors[mistake]}
        assert client.post(url, json=data).json()['detail'] == 'Incorrect waits'
        data['selected_tiles'] = correct
        assert client.post(url, json=data).json()['detail'] == 'Challenge expired'
    assert client.get('/api/me').status_code == 401
    data = {**user, **answer_question(client)}
    data['selected_tiles'].reverse()
    assert client.post(url, json=data).status_code == 200
    data['username'] = 'another'
    assert client.post(url, json=data).status_code == 400


def test_expiry_and_throttling(client, monkeypatch):
    monkeypatch.setattr(registration, 'MAX_PER_IP', 1)
    data = answer_question(client)
    assert client.post('/api/auth/registration-question').status_code == 429
    with db._connect() as conn:
        conn.execute('UPDATE registration_questions SET issued=issued-601')
    response = client.post('/api/auth/register', json={
        'username': 'expired', 'password': 'test-password', **data})
    assert response.status_code == 400
    assert answer_question(client)['challenge_id'] != data['challenge_id']
