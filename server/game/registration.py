"""Single-use registration puzzles, independent of hand scoring and game state."""
from collections import Counter
import secrets
import time

from fastapi import HTTPException

import db
from game.tiles import ALL_TILES, tile_to_str
from scoring.api import waits
from scoring.parsing import ParsedHand, find_classic_explanations

TTL_SECONDS = 600
MAX_PER_IP = 10
_rng = secrets.SystemRandom()
_runs = [ALL_TILES[i:i+3] for i in range(27) if i % 9 < 7]


def make_question() -> tuple[list[str], list[str], list[str]]:
    # Start with a two-sided run, a double pair or a five-tile run. Other
    # groups can change the waits, so verify every completion before use.
    for _ in range(32):
        target = _rng.choice((2, 3))
        length = 5 if target == 3 else 2
        start = 9 * _rng.randrange(3) + _rng.randint(1, 8 - length)
        hand = ALL_TILES[start:start+length] + [_rng.choice(ALL_TILES)] * 2
        if target == 2 and _rng.randrange(2):
            hand[:2] = [_rng.choice(ALL_TILES)] * 2
        while len(hand) < 13:
            hand.extend(_rng.choice(_runs) if _rng.randrange(2) else [_rng.choice(ALL_TILES)] * 3)
        counts = Counter(hand)
        if max(counts.values()) > 4:
            continue
        answers = waits(hand, [])
        if len(answers) != target:
            continue
        # Reject any additional wait that only wins as seven pairs or orphans.
        if not all(find_classic_explanations(ParsedHand([], hand, t, True, '', 'english'))
                   for t in answers):
            continue
        others = [t for t in ALL_TILES if counts[t] < 4 and t not in answers]
        nearby = [t for t in others if t in counts or any(
            not t.is_honor() and t.tile_type == h.tile_type and abs(t.value-h.value) <= 2
            for h in counts)]
        choices = answers + _rng.sample(nearby if len(nearby) >= 8 - target else others, 8 - target)
        _rng.shuffle(choices)
        return ([tile_to_str(t) for t in sorted(hand)], [tile_to_str(t) for t in choices],
                sorted(tile_to_str(t) for t in answers))
    raise HTTPException(503, 'Challenge unavailable')


def issue(ip: str) -> dict:
    now = time.time()
    token = secrets.token_urlsafe(24)
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DELETE FROM registration_questions WHERE issued <= ?', (now - TTL_SECONDS,))
        count = conn.execute('SELECT COUNT(*) FROM registration_questions WHERE ip=?', (ip,)).fetchone()[0]
        if count >= MAX_PER_IP or conn.execute('SELECT COUNT(*) FROM registration_questions').fetchone()[0] >= 4096:
            raise HTTPException(429, 'Challenge rate limit')
        # Reserve the attempt before generating a hand, outside the write lock.
        conn.execute('INSERT INTO registration_questions(token, ip, issued) VALUES (?,?,?)', (token, ip, now))
    hand, choices, answers = make_question()
    with db._connect() as conn:
        conn.execute('UPDATE registration_questions SET answer=? WHERE token=?', (','.join(answers), token))
    return {'challenge_id': token, 'hand': hand, 'choices': choices}


def verify(ip: str, token: str, selected: list[str]) -> None:
    with db._connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute("""SELECT answer FROM registration_questions
                              WHERE token=? AND ip=? AND issued>? AND answer IS NOT NULL""",
                           (token, ip, time.time() - TTL_SECONDS)).fetchone()
        if not row:
            raise HTTPException(400, 'Challenge expired')
        conn.execute('UPDATE registration_questions SET answer=NULL WHERE token=?', (token,))
    # Commit consumption even when the selection is wrong. Keep the rate-limit record.
    if sorted(selected) != row['answer'].split(','):
        raise HTTPException(400, 'Incorrect waits')
