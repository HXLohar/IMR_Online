"""Use the real challenge flow in integration tests."""
from game.tiles import tile_from_str, tile_to_str
from scoring.api import waits


def answer_question(client):
    response = client.post('/api/auth/registration-question')
    assert response.status_code == 200
    question = response.json()
    hand = [tile_from_str(tile) for tile in question['hand']]
    return {'challenge_id': question['challenge_id'],
            'selected_tiles': [tile_to_str(tile) for tile in waits(hand, [])]}
