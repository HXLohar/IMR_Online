"""Small SQLite persistence layer for accounts, sessions, matches and replays."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from scoring.api import catalog_fan
from progression import (ACHIEVEMENT_REWARDS, DAILY_WIN_BONUSES,
                         FIRST_FAN_MULTIPLIERS, fan_level, level_progress)

DB_PATH = Path(os.getenv('IMR_DB_PATH', Path(__file__).with_name('imr.sqlite3')))
REAL_MODES = ('matchmaking', 'room', 'test_room')


@contextmanager
def _connect():
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            created_at REAL NOT NULL,
            total_exp INTEGER NOT NULL DEFAULT 0,
            rating_tenths INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS registration_questions (
            token TEXT PRIMARY KEY,
            ip TEXT NOT NULL,
            issued REAL NOT NULL,
            answer TEXT
        );
        CREATE INDEX IF NOT EXISTS registration_ip ON registration_questions(ip);
        CREATE INDEX IF NOT EXISTS registration_issued ON registration_questions(issued);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS matches (
            id TEXT PRIMARY KEY,
            mode TEXT NOT NULL,
            length INTEGER NOT NULL,
            created_at REAL NOT NULL,
            finished_at REAL,
            replay_json TEXT NOT NULL,
            results_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS match_players (
            match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id),
            seat INTEGER NOT NULL,
            score INTEGER NOT NULL,
            rank INTEGER NOT NULL,
            rating_before_tenths INTEGER,
            rating_delta_tenths INTEGER,
            rating_after_tenths INTEGER,
            PRIMARY KEY (match_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_match_players_user ON match_players(user_id);
        CREATE TABLE IF NOT EXISTS fairness_keys (
            hash TEXT PRIMARY KEY,
            secret TEXT NOT NULL,
            created_at REAL NOT NULL,
            retired_at REAL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS fairness_one_current_key
            ON fairness_keys((1)) WHERE retired_at IS NULL;
        CREATE TABLE IF NOT EXISTS fairness_counts (
            user_id INTEGER PRIMARY KEY,
            games_played INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fairness_matches (
            match_id TEXT PRIMARY KEY,
            key_hash TEXT NOT NULL REFERENCES fairness_keys(hash),
            context_json TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at REAL NOT NULL,
            finished_at REAL
        );
        CREATE TABLE IF NOT EXISTS exp_awarded_hands (
            match_id TEXT NOT NULL,
            hand_no INTEGER NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id),
            award_day TEXT NOT NULL,
            PRIMARY KEY (match_id, hand_no, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_exp_awarded_day
            ON exp_awarded_hands(user_id, award_day);
        CREATE TABLE IF NOT EXISTS first_won_fans (
            user_id INTEGER NOT NULL REFERENCES users(id),
            fan_id INTEGER NOT NULL,
            PRIMARY KEY (user_id, fan_id)
        );
        CREATE TABLE IF NOT EXISTS fan_win_counts (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            fan_id INTEGER NOT NULL,
            win_count INTEGER NOT NULL,
            overtime_win_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, fan_id)
        );
        CREATE TABLE IF NOT EXISTS profile_hand_stats (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            hands INTEGER NOT NULL DEFAULT 0,
            ron_wins INTEGER NOT NULL DEFAULT 0,
            tsumo_wins INTEGER NOT NULL DEFAULT 0,
            top_wins_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS data_migrations (
            id TEXT PRIMARY KEY
        );
        CREATE TABLE IF NOT EXISTS user_achievements (
            user_id INTEGER NOT NULL REFERENCES users(id),
            achievement_id TEXT NOT NULL,
            unlocked_at REAL NOT NULL,
            claimed_at REAL,
            PRIMARY KEY (user_id, achievement_id)
        );
        ''')
        if 'total_exp' not in {row['name'] for row in conn.execute('PRAGMA table_info(users)')}:
            conn.execute('ALTER TABLE users ADD COLUMN total_exp INTEGER NOT NULL DEFAULT 0')
        if 'rating_tenths' not in {row['name'] for row in conn.execute('PRAGMA table_info(users)')}:
            conn.execute('ALTER TABLE users ADD COLUMN rating_tenths INTEGER NOT NULL DEFAULT 0')
        player_columns = {row['name'] for row in conn.execute('PRAGMA table_info(match_players)')}
        for column in ('rating_before_tenths', 'rating_delta_tenths', 'rating_after_tenths'):
            if column not in player_columns:
                conn.execute(f'ALTER TABLE match_players ADD COLUMN {column} INTEGER')
        if not conn.execute("SELECT 1 FROM data_migrations WHERE id='fan_win_counts_v1'").fetchone():
            import json
            counts: dict[tuple[int, int], int] = {}
            for row in conn.execute('''
                SELECT mp.user_id, mp.seat, m.replay_json
                FROM match_players mp JOIN matches m ON m.id = mp.match_id
            '''):
                for event in json.loads(row['replay_json']):
                    message = event.get('message', {})
                    if event.get('scope') != 'all' or message.get('type') != 'hand_result':
                        continue
                    for winner in message.get('winners', []):
                        if winner.get('seat') == row['seat']:
                            for fan in winner.get('fans', []):
                                key = (row['user_id'], fan['id'])
                                counts[key] = counts.get(key, 0) + 1
            conn.executemany('INSERT INTO fan_win_counts (user_id, fan_id, win_count) VALUES (?, ?, ?)',
                             [(user_id, fan_id, count) for (user_id, fan_id), count in counts.items()])
            conn.execute("INSERT INTO data_migrations VALUES ('fan_win_counts_v1')")
        fan_count_columns = {row['name'] for row in conn.execute('PRAGMA table_info(fan_win_counts)')}
        if 'overtime_win_count' not in fan_count_columns:
            conn.execute('ALTER TABLE fan_win_counts ADD COLUMN overtime_win_count INTEGER NOT NULL DEFAULT 0')
        if not conn.execute("SELECT 1 FROM data_migrations WHERE id='fan_branches_v1'").fetchone():
            for old, parent in ((266, 264), (115, 116), (121, 122)):
                conn.execute("""INSERT INTO fan_win_counts (user_id, fan_id, win_count, overtime_win_count)
                                SELECT user_id, ?, win_count, overtime_win_count FROM fan_win_counts
                                WHERE fan_id = ? ON CONFLICT(user_id, fan_id) DO UPDATE SET
                                win_count = win_count + excluded.win_count,
                                overtime_win_count = overtime_win_count + excluded.overtime_win_count""",
                             (parent, old))
                conn.execute("""INSERT OR IGNORE INTO first_won_fans
                                SELECT user_id, ? FROM first_won_fans WHERE fan_id = ?""", (parent, old))
                conn.execute('DELETE FROM fan_win_counts WHERE fan_id = ?', (old,))
                conn.execute('DELETE FROM first_won_fans WHERE fan_id = ?', (old,))
            conn.execute("INSERT INTO data_migrations VALUES ('fan_branches_v1')")
        if not conn.execute("SELECT 1 FROM data_migrations WHERE id='profile_hand_stats_v1'").fetchone():
            _backfill_profile_hand_stats(conn)
            conn.execute("INSERT INTO data_migrations VALUES ('profile_hand_stats_v1')")
        from leaderboard import initialize
        initialize(conn)


def award_win(match_id: str, hand_no: int, user_id: int, winner: dict,
              include_sources: bool = False) -> int | dict:
    """Grant one eligible winning hand, including first-fan and daily bonuses."""
    day = time.strftime('%Y-%m-%d', time.gmtime())
    with _connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        previous = conn.execute('SELECT COUNT(*) FROM exp_awarded_hands WHERE user_id=? AND award_day=?',
                                (user_id, day)).fetchone()[0]
        inserted = conn.execute('INSERT OR IGNORE INTO exp_awarded_hands VALUES (?, ?, ?, ?)',
                                (match_id, hand_no, user_id, day))
        if not inserted.rowcount:
            return {'earned': 0, 'sources': []} if include_sources else 0
        payment_multiplier = 2 if winner.get('overtime') else 3
        base_exp = winner['final_score'] * payment_multiplier
        earned = base_exp
        sources = [{'type': 'win', 'score': winner['final_score'],
                    'multiplier': payment_multiplier, 'earned': base_exp}]
        if winner['win_type'] == 'tsumo':
            tsumo_exp = base_exp // 2
            earned += tsumo_exp
            if tsumo_exp:
                sources.append({'type': 'tsumo_bonus', 'earned': tsumo_exp})
        if winner['mangan']:
            earned += base_exp
            sources.append({'type': 'mangan_bonus', 'earned': base_exp})
        if previous < len(DAILY_WIN_BONUSES):
            daily_exp = DAILY_WIN_BONUSES[previous]
            earned += daily_exp
            sources.append({'type': 'daily_bonus', 'earned': daily_exp})
        for fan in winner['fans']:
            overtime = 1 if winner.get('overtime') else 0
            conn.execute('''INSERT INTO fan_win_counts (user_id, fan_id, win_count, overtime_win_count)
                            VALUES (?, ?, 1, ?)
                            ON CONFLICT(user_id, fan_id) DO UPDATE SET
                                win_count = fan_win_counts.win_count + 1,
                                overtime_win_count = fan_win_counts.overtime_win_count + excluded.overtime_win_count''',
                         (user_id, fan['id'], overtime))
            first = conn.execute('INSERT OR IGNORE INTO first_won_fans VALUES (?, ?)',
                                 (user_id, fan['id']))
            if first.rowcount:
                # Branches share the catalog entry and its one-time reward.
                parent = catalog_fan(fan['id'])
                value = parent.value if parent else fan['base_value']
                level = fan_level(value)
                multiplier = FIRST_FAN_MULTIPLIERS[level - 1]
                first_fan_exp = value * multiplier
                earned += first_fan_exp
                sources.append({'type': 'first_fan', 'fan_id': fan['id'],
                                'fan_name': parent.name_c if parent else fan.get('name', ''),
                                'fan_name_e': parent.name_e if parent else fan.get('name_e', ''),
                                'score': value, 'multiplier': multiplier,
                                'earned': first_fan_exp})
        conn.execute('UPDATE users SET total_exp = total_exp + ? WHERE id = ?', (earned, user_id))
    return {'earned': earned, 'sources': sources} if include_sources else earned


def unlock_achievements(user_id: int, achievement_ids: list[str]) -> list[str]:
    unlocked = []
    with _connect() as conn:
        for achievement_id in achievement_ids:
            if achievement_id not in ACHIEVEMENT_REWARDS:
                raise ValueError('Unknown achievement')
            result = conn.execute('INSERT OR IGNORE INTO user_achievements VALUES (?, ?, ?, NULL)',
                                  (user_id, achievement_id, time.time()))
            if result.rowcount:
                unlocked.append(achievement_id)
    return unlocked


def achievements(user_id: int) -> list[dict]:
    with _connect() as conn:
        rows = {row['achievement_id']: row for row in conn.execute(
            'SELECT achievement_id, unlocked_at, claimed_at FROM user_achievements WHERE user_id=?',
            (user_id,))}
    return [{'id': key, 'reward': reward,
             'unlocked_at': rows[key]['unlocked_at'] if key in rows else None,
             'claimed_at': rows[key]['claimed_at'] if key in rows else None}
            for key, reward in ACHIEVEMENT_REWARDS.items()]


def claim_achievement(user_id: int, achievement_id: str) -> int:
    if achievement_id not in ACHIEVEMENT_REWARDS:
        raise ValueError('Unknown achievement')
    with _connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        result = conn.execute('UPDATE user_achievements SET claimed_at=? '
                              'WHERE user_id=? AND achievement_id=? AND claimed_at IS NULL',
                              (time.time(), user_id, achievement_id))
        if not result.rowcount:
            raise ValueError('Achievement unavailable')
        reward = ACHIEVEMENT_REWARDS[achievement_id]
        conn.execute('UPDATE users SET total_exp=total_exp+? WHERE id=?', (reward, user_id))
    return reward


def _password_hash(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return 'scrypt$' + base64.urlsafe_b64encode(salt).decode() + '$' + base64.urlsafe_b64encode(digest).decode()


def _password_matches(password: str, encoded: str) -> bool:
    try:
        _, salt_s, digest_s = encoded.split('$', 2)
        salt = base64.urlsafe_b64decode(salt_s.encode())
        expected = base64.urlsafe_b64decode(digest_s.encode())
        actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def create_user(username: str, password: str, email: str | None = None, language: str | None = None) -> dict:
    with _connect() as conn:
        cur = conn.execute(
            'INSERT INTO users(username, password_hash, created_at) VALUES (?, ?, ?)',
            (username, _password_hash(password), time.time()),
        )
        if email:
            conn.execute('INSERT INTO account_email(user_id,email) VALUES(?,?)',(cur.lastrowid,email))
        if language is not None:
            conn.execute('INSERT INTO account_preferences VALUES(?,?)',(cur.lastrowid,language))
        return {'id': cur.lastrowid, 'username': username}


def authenticate(username: str, password: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute('SELECT id, username, password_hash FROM users WHERE username = ?', (username,)).fetchone()
    if row is None or not _password_matches(password, row['password_hash']):
        return None
    return {'id': row['id'], 'username': row['username']}


def create_session(user_id: int, days: int = 30, *, password: str | None = None) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _connect() as conn:
        if password is not None:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT password_hash FROM users WHERE id=?',(user_id,)).fetchone()
            if not row or not _password_matches(password,row[0]):
                raise ValueError('Password changed before session issuance')
        conn.execute('DELETE FROM sessions WHERE expires_at < ?', (time.time(),))
        conn.execute('INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)',
                     (token_hash, user_id, time.time() + days * 86400))
    return token


def delete_session(token: str) -> None:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _connect() as conn:
        conn.execute('DELETE FROM sessions WHERE token_hash = ?', (token_hash,))


def user_from_session(token: str | None) -> dict | None:
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _connect() as conn:
        row = conn.execute('''
            SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
        ''', (token_hash, time.time())).fetchone()
    return dict(row) if row else None


def ratings_for_users(user_ids: list[int]) -> dict[int, int]:
    if not user_ids:
        return {}
    with _connect() as conn:
        placeholders = ','.join('?' for _ in user_ids)
        rows = conn.execute(f'SELECT id, rating_tenths FROM users WHERE id IN ({placeholders})', user_ids)
        found = {row['id']: row['rating_tenths'] for row in rows}
    return {user_id: found.get(user_id, 0) for user_id in user_ids}


def _profile_top_wins_sort_key(win: dict) -> tuple[int, int, int]:
    return (-int(win.get('base_score', 0)), -int(win.get('score', 0)),
            -int(win.get('finished_at', 0)))


def _replay_hand_stats(replay: object, seat: int, match_id: str = '',
                       finished_at: float = 0) -> tuple[int, int, int, list[dict]]:
    hands = 0
    ron_wins = 0
    tsumo_wins = 0
    top_wins: list[dict] = []
    if not isinstance(replay, list):
        return hands, ron_wins, tsumo_wins, top_wins
    for event in replay:
        if not isinstance(event, dict) or event.get('scope') != 'all':
            continue
        message = event.get('message') or {}
        if message.get('type') not in ('hand_result', 'draw_result'):
            continue
        hands += 1
        for winner in message.get('winners') or []:
            if winner.get('seat') != seat:
                continue
            win_type = winner.get('win_type')
            if win_type == 'ron':
                ron_wins += 1
            elif win_type == 'tsumo':
                tsumo_wins += 1
            else:
                continue
            base_score = int(winner.get('final_score') or 0)
            if base_score <= 0:
                continue
            multiplier = int(winner.get('payment_multiplier')
                             or (2 if winner.get('overtime') else 3))
            top_wins.append({
                'match_id': match_id,
                'finished_at': finished_at,
                'win_type': win_type,
                'overtime': bool(winner.get('overtime') or multiplier == 2),
                'hand': list(winner.get('hand') or []),
                'calls': list(winner.get('calls') or []),
                'winning_tile': winner.get('winning_tile') or '',
                'fans': [{
                    'id': fan.get('id'),
                    'name_c': fan.get('name') or '',
                    'name_e': fan.get('name_e') or '',
                    'value': fan.get('value') or fan.get('base_value') or 0,
                    'base_value': fan.get('base_value') or 0,
                    'level': fan.get('level') or 1,
                } for fan in winner.get('fans') or []],
                'base_score': base_score,
                'multiplier': multiplier,
                'score': base_score * multiplier,
            })
    return hands, ron_wins, tsumo_wins, top_wins


def _merge_profile_hand_stats(conn: sqlite3.Connection, user_id: int, hands: int,
                              ron_wins: int, tsumo_wins: int, wins: list[dict]) -> None:
    row = conn.execute('''SELECT hands, ron_wins, tsumo_wins, top_wins_json
                          FROM profile_hand_stats WHERE user_id = ?''', (user_id,)).fetchone()
    existing: list[dict] = []
    if row:
        try:
            parsed = json.loads(row['top_wins_json'])
            if isinstance(parsed, list):
                existing = parsed
        except (TypeError, ValueError):
            existing = []
    merged = [*existing, *wins]
    merged.sort(key=_profile_top_wins_sort_key)
    payload = json.dumps(merged[:3], ensure_ascii=False)
    if row:
        conn.execute('''UPDATE profile_hand_stats
                        SET hands = hands + ?, ron_wins = ron_wins + ?,
                            tsumo_wins = tsumo_wins + ?, top_wins_json = ?
                        WHERE user_id = ?''',
                     (hands, ron_wins, tsumo_wins, payload, user_id))
    else:
        conn.execute('''INSERT INTO profile_hand_stats
                        (user_id, hands, ron_wins, tsumo_wins, top_wins_json)
                        VALUES (?, ?, ?, ?, ?)''',
                     (user_id, hands, ron_wins, tsumo_wins, payload))


def _backfill_profile_hand_stats(conn: sqlite3.Connection | None = None) -> None:
    if conn is None:
        with _connect() as own_conn:
            _backfill_profile_hand_stats(own_conn)
        return
    users = [row['id'] for row in conn.execute('SELECT id FROM users')]
    placeholders = ','.join('?' for _ in REAL_MODES)
    rows = conn.execute(f'''
        SELECT mp.user_id, mp.seat, m.id, m.finished_at, m.replay_json
        FROM match_players mp JOIN matches m ON m.id = mp.match_id
        WHERE m.mode IN ({placeholders})
    ''', REAL_MODES).fetchall()
    stats: dict[int, dict] = {}
    for row in rows:
        try:
            replay = json.loads(row['replay_json'])
        except (TypeError, ValueError):
            continue
        hands, ron_wins, tsumo_wins, wins = _replay_hand_stats(
            replay, row['seat'], row['id'], row['finished_at'] or 0)
        agg = stats.setdefault(row['user_id'], {
            'hands': 0, 'ron_wins': 0, 'tsumo_wins': 0, 'top_wins': [],
        })
        agg['hands'] += hands
        agg['ron_wins'] += ron_wins
        agg['tsumo_wins'] += tsumo_wins
        agg['top_wins'].extend(wins)
    conn.execute('DELETE FROM profile_hand_stats')
    for user_id in users:
        agg = stats.get(user_id) or {
            'hands': 0, 'ron_wins': 0, 'tsumo_wins': 0, 'top_wins': [],
        }
        top_wins = sorted(agg['top_wins'], key=_profile_top_wins_sort_key)[:3]
        conn.execute('''INSERT INTO profile_hand_stats
                        (user_id, hands, ron_wins, tsumo_wins, top_wins_json)
                        VALUES (?, ?, ?, ?, ?)''',
                     (user_id, agg['hands'], agg['ron_wins'], agg['tsumo_wins'],
                      json.dumps(top_wins, ensure_ascii=False)))


def save_match(match_id: str, mode: str, length: int, replay: list[dict], results: list[dict],
               players: list[dict], rating_changes: dict[int, dict] | None = None) -> bool:
    import json
    rating_changes = rating_changes or {}
    with _connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM matches WHERE id=?', (match_id,)).fetchone():
            return False
        now = time.time()
        conn.execute('INSERT INTO matches VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (match_id, mode, length, now, now, json.dumps(replay), json.dumps(results)))
        conn.executemany(
            '''INSERT INTO match_players(match_id, user_id, seat, score, rank,
               rating_before_tenths, rating_delta_tenths, rating_after_tenths)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            [(match_id, p['user_id'], p['seat'], p['score'], p['rank'],
              rating_changes[p['user_id']]['before_tenths'] if p['user_id'] in rating_changes else None,
              rating_changes[p['user_id']]['delta_tenths'] if p['user_id'] in rating_changes else None,
              rating_changes[p['user_id']]['after_tenths'] if p['user_id'] in rating_changes else None)
             for p in players],
        )
        from leaderboard import record
        record(conn, match_id, mode, replay, players, now)
        if mode in REAL_MODES:
            for p in players:
                user_id = p.get('user_id')
                seat = p.get('seat')
                if user_id is None or seat is None:
                    continue
                hands, ron_wins, tsumo_wins, wins = _replay_hand_stats(
                    replay, int(seat), match_id, now)
                _merge_profile_hand_stats(conn, int(user_id), hands, ron_wins, tsumo_wins, wins)
        for user_id, change in rating_changes.items():
            updated = conn.execute('UPDATE users SET rating_tenths=? WHERE id=? AND rating_tenths=?',
                                   (change['after_tenths'], user_id, change['before_tenths']))
            if updated.rowcount != 1:
                raise ValueError('Rating changed during match')
    return True


def profile(user_id: int) -> dict:
    import json

    with _connect() as conn:
        user = conn.execute('SELECT total_exp, rating_tenths FROM users WHERE id=?', (user_id,)).fetchone()
        exp = user['total_exp']
        placeholders = ','.join('?' for _ in REAL_MODES)
        rows = conn.execute(f'''
            SELECT mp.score, mp.rank, mp.rating_delta_tenths, mp.seat,
                   m.id, m.mode, m.length, m.finished_at
            FROM match_players mp JOIN matches m ON m.id = mp.match_id
            WHERE mp.user_id = ? AND m.mode IN ({placeholders})
            ORDER BY m.finished_at DESC
        ''', (user_id, *REAL_MODES)).fetchall()
        stat = conn.execute('''SELECT hands, ron_wins, tsumo_wins, top_wins_json
                               FROM profile_hand_stats WHERE user_id = ?''',
                            (user_id,)).fetchone()

    ranked_games = len(rows)
    wins = sum(1 for r in rows if r['rank'] == 1 and sum(1 for x in rows if x['id'] == r['id'] and x['rank'] == 1) == 1)
    draws = sum(1 for r in rows if r['rank'] == 1 and sum(1 for x in rows if x['id'] == r['id'] and x['rank'] == 1) > 1)

    hands = int(stat['hands']) if stat else 0
    ron_wins = int(stat['ron_wins']) if stat else 0
    tsumo_wins = int(stat['tsumo_wins']) if stat else 0
    top_wins: list[dict] = []
    if stat:
        try:
            parsed = json.loads(stat['top_wins_json'])
            if isinstance(parsed, list):
                top_wins = parsed
        except (TypeError, ValueError):
            top_wins = []
    top_wins.sort(key=_profile_top_wins_sort_key)
    recent = [{key: row[key] for key in
               ('score', 'rank', 'rating_delta_tenths', 'id', 'mode', 'length', 'finished_at')}
              for row in rows[:20]]

    return {
        **level_progress(exp),
        'rating': user['rating_tenths'] / 10,
        'games': ranked_games, 'wins': wins, 'draws': draws, 'losses': ranked_games - wins - draws,
        'win_rate': round(wins / ranked_games, 4) if ranked_games else 0,
        'average_score': round(sum(r['score'] for r in rows) / ranked_games, 2) if ranked_games else 0,
        'hands': hands,
        'rounds': round(hands / 4, 2),
        'ron_wins': ron_wins,
        'tsumo_wins': tsumo_wins,
        'top_wins': top_wins[:3],
        'recent': recent,
    }


def replay_for_user(match_id: str, user_id: int) -> dict | None:
    import json
    with _connect() as conn:
        allowed = conn.execute('''SELECT rating_before_tenths, rating_delta_tenths, rating_after_tenths
                                  FROM match_players WHERE match_id = ? AND user_id = ?''', (match_id, user_id)).fetchone()
        row = conn.execute('SELECT * FROM matches WHERE id = ?', (match_id,)).fetchone()
    if not allowed or not row:
        return None
    return {**dict(row), **dict(allowed), 'replay': json.loads(row['replay_json']),
            'results': json.loads(row['results_json'])}


def replays_for_user(user_id: int) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute('''
            SELECT m.id, m.mode, m.length, m.finished_at, mp.score, mp.rank,
                   mp.rating_before_tenths, mp.rating_delta_tenths, mp.rating_after_tenths
            FROM match_players mp JOIN matches m ON m.id = mp.match_id
            WHERE mp.user_id = ? AND m.mode != 'test' ORDER BY m.finished_at DESC LIMIT 50
        ''', (user_id,)).fetchall()
    return [dict(row) for row in rows]


def fan_catalog_stats(user_id: int, fan_levels: dict[int, int]) -> dict:
    level_fans: dict[int, set[int]] = {}
    for fan_id, level in fan_levels.items():
        level_fans.setdefault(level, set()).add(fan_id)
    with _connect() as conn:
        player_count = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        rows = conn.execute('''SELECT user_id, fan_id, win_count, overtime_win_count
                               FROM fan_win_counts WHERE win_count > 0''').fetchall()
    counts: dict[int, int] = {}
    overtime_counts: dict[int, int] = {}
    fan_players: dict[int, int] = {}
    level_players: dict[int, set[int]] = {}
    user_level_fans: dict[tuple[int, int], set[int]] = {}
    for row in rows:
        fan_id, player_id = row['fan_id'], row['user_id']
        level = fan_levels.get(fan_id)
        if level is None:
            continue
        if player_id == user_id:
            counts[fan_id] = row['win_count']
            overtime_counts[fan_id] = row['overtime_win_count']
        fan_players[fan_id] = fan_players.get(fan_id, 0) + 1
        level_players.setdefault(level, set()).add(player_id)
        user_level_fans.setdefault((level, player_id), set()).add(fan_id)
    return {
        'player_count': player_count,
        'counts': counts,
        'overtime_counts': overtime_counts,
        'regular_counts': {fan_id: count - overtime_counts.get(fan_id, 0)
                           for fan_id, count in counts.items()},
        'fan_players': fan_players,
        'level_stats': {
            level: {
                'some': len(level_players.get(level, set())),
                'all': sum(fans <= user_level_fans.get((level, player_id), set())
                           for player_id in level_players.get(level, set())),
            }
            for level, fans in level_fans.items()
        },
    }


def winning_hands_leaderboard(page: int = 1, ranked_only: bool = False, exclude_overtime: bool = False) -> dict:
    from leaderboard import query
    with _connect() as conn:
        return query(conn, page, ranked_only, exclude_overtime)
