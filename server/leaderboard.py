"""Persistent, paginated winning hands. Public data only, never private replays."""
import json
import math


def initialize(conn):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS leaderboard_wins (
            id INTEGER PRIMARY KEY,
            match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
            event_index INTEGER NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            score INTEGER NOT NULL,
            achieved_at REAL NOT NULL,
            ranked INTEGER NOT NULL,
            overtime INTEGER NOT NULL,
            payload TEXT NOT NULL,
            UNIQUE(match_id, event_index, user_id)
        );
        CREATE INDEX IF NOT EXISTS leaderboard_score
            ON leaderboard_wins(score DESC, achieved_at, id);
    ''')
    if not conn.execute("SELECT 1 FROM data_migrations WHERE id='leaderboard_wins_v1'").fetchone():
        for match in conn.execute('SELECT * FROM matches ORDER BY finished_at, rowid').fetchall():
            try:
                replay = json.loads(match['replay_json'])
            except (ValueError, TypeError):
                continue
            players = [dict(p) for p in conn.execute('SELECT user_id, seat FROM match_players WHERE match_id=?', (match['id'],))]
            record(conn, match['id'], match['mode'], replay, players, match['finished_at'] or match['created_at'])
        conn.execute("INSERT INTO data_migrations VALUES ('leaderboard_wins_v1')")


def record(conn, match_id, mode, replay, players, finished_at):
    users = {p['seat']: p['user_id'] for p in players if p.get('user_id') is not None}
    first_wins = {}
    for index, event in enumerate(replay):
        message = event.get('message', {})
        if event.get('scope') == 'all' and message.get('type') == 'overtime_started':
            first_wins[(message.get('winner') or {}).get('seat')] = event.get('recorded_at') or finished_at
        if event.get('scope') != 'all' or message.get('type') != 'hand_result':
            continue
        for winner in message.get('winners', []):
            user_id = users.get(winner.get('seat'))
            score = int(winner.get('final_score') or 0)
            if user_id is None or score <= 0:
                continue
            overtime = bool(winner.get('overtime') or winner.get('payment_multiplier') == 2)
            payload = {key: winner.get(key) for key in ('hand', 'calls', 'winning_tile', 'fans', 'win_type')}
            payload['mode'] = mode
            conn.execute('''INSERT OR IGNORE INTO leaderboard_wins
                (match_id,event_index,user_id,score,achieved_at,ranked,overtime,payload)
                VALUES (?,?,?,?,?,?,?,?)''', (match_id,index,user_id,score,
                    first_wins.get(winner.get('seat'), event.get('recorded_at') or finished_at), int(mode == 'matchmaking'), int(overtime), json.dumps(payload)))
        first_wins.clear()


def query(conn, page=1, ranked_only=False, exclude_overtime=False):
    where = 'WHERE 1=1'
    if ranked_only:
        where += ' AND w.ranked=1'
    if exclude_overtime:
        where += ' AND w.overtime=0'
    count = conn.execute(f'SELECT COUNT(*) FROM leaderboard_wins w {where}').fetchone()[0]
    total = min(100, count)
    pages = max(1, math.ceil(total / 20))
    page = max(1, min(page, pages))
    offset = (page - 1) * 20
    rows = conn.execute(f'''SELECT w.*, u.username FROM leaderboard_wins w
        JOIN users u ON u.id=w.user_id {where}
        ORDER BY w.score DESC, w.achieved_at, w.id LIMIT 20 OFFSET ?''', (offset,))
    items = [{**json.loads(row['payload']), 'rank': offset + i + 1,
              'username': row['username'], 'score': row['score'],
              'achieved_at': row['achieved_at'], 'ranked': bool(row['ranked']),
              'overtime': bool(row['overtime'])} for i, row in enumerate(rows)]
    return {'items': items, 'page': page, 'pages': pages, 'page_size': 20, 'total': total}
