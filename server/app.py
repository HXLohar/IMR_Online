"""FastAPI entry point for authenticated lobby and multiplayer games."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
import email_accounts
from pydantic import BaseModel, Field

from db import (achievements, authenticate, claim_achievement, create_session, create_user,
                delete_session, fan_catalog_stats, init_db, profile, replay_for_user, replays_for_user,
                user_from_session)
from multiplayer import Lobby
from game import registration
from progression import ACHIEVEMENT_REWARDS, fan_level
from scoring.fan import load_fans_from_csv
from scoring.parsing import parse_hand
from fairness import close_interrupted_matches, public_keys
from protocol.messages import parse_client_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title='IMR Online Server')
app.include_router(email_accounts.router)
app.add_middleware(CORSMiddleware, allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'], allow_credentials=True,
                   allow_methods=['*'], allow_headers=['*'])

connections: dict[int, WebSocket] = {}
player_sockets: dict[int, set[WebSocket]] = {}


async def send_user(user_id: int, msg: dict) -> None:
    ws = connections.get(user_id)
    if ws is not None:
        try:
            await ws.send_json(msg)
        except Exception:
            connections.pop(user_id, None)


async def broadcast_users(user_ids: list[int], msg: dict) -> None:
    targets = list(connections) if not user_ids else user_ids
    await asyncio.gather(*(send_user(uid, msg) for uid in targets), return_exceptions=True)


lobby = Lobby(send_user, broadcast_users)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=24, pattern=r'^[A-Za-z0-9_\-]+$')
    password: str = Field(min_length=8, max_length=128)


class Registration(Credentials):
    challenge_id: str = Field(min_length=32, max_length=32)
    selected_tiles: list[str] = Field(min_length=1, max_length=8)
    email: str | None = Field(default=None,max_length=254)
    language: email_accounts.Language = 'en'


def request_user(request: Request) -> dict:
    user = user_from_session(request.cookies.get('imr_session'))
    if not user:
        raise HTTPException(401, 'Login required')
    return user


def secure_cookie() -> bool:
    return os.getenv('IMR_SECURE_COOKIE', '').lower() in {'1', 'true', 'yes', 'on'}


@app.get('/healthz')
async def healthz():
    return {'status': 'ok'}


@app.on_event('startup')
async def startup() -> None:
    init_db()
    email_accounts.init()
    close_interrupted_matches()
    public_keys()


@app.get('/api/fairness')
async def get_fairness():
    from fastapi.responses import JSONResponse
    return JSONResponse(public_keys(), headers={'Cache-Control': 'no-store'})


@app.post('/api/auth/registration-question')
def registration_question(request: Request):
    from fastapi.responses import JSONResponse
    data = registration.issue(request.client.host if request.client else 'unknown')
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


@app.post('/api/auth/register')
def register(body: Registration, request: Request):
    registration.verify(request.client.host if request.client else 'unknown',
                        body.challenge_id, body.selected_tiles)
    email = email_accounts.normalize_email(body.email) if body.email and body.email.strip() else None
    try:
        user = create_user(body.username, body.password, email, body.language)
    except Exception as exc:
        if 'UNIQUE' in str(exc).upper():
            raise HTTPException(409, 'Username already exists')
        raise
    token = create_session(user['id'])
    response = {'user': user}
    from fastapi.responses import JSONResponse
    out = JSONResponse(response)
    out.set_cookie('imr_session', token, httponly=True, secure=secure_cookie(), samesite='lax', max_age=30 * 86400)
    return out


@app.post('/api/account/recovery/reset')
async def recover_password(body: email_accounts.RecoveryCode, request: Request):
    user_id = await run_in_threadpool(email_accounts.reset, body, request)
    for ws in tuple(player_sockets.get(user_id, ())):
        try:
            await ws.close(code=4401, reason='Password reset')
        except (RuntimeError, WebSocketDisconnect):
            pass
    return {'ok':True}


@app.post('/api/auth/login')
async def login(body: Credentials):
    user = await run_in_threadpool(authenticate,body.username,body.password)
    if not user:
        raise HTTPException(401, 'Invalid username or password')
    try:
        token = await run_in_threadpool(create_session,user['id'],password=body.password)
    except ValueError:
        raise HTTPException(401, 'Invalid username or password') from None
    from fastapi.responses import JSONResponse
    out = JSONResponse({'user': user})
    out.set_cookie('imr_session', token, httponly=True, secure=secure_cookie(), samesite='lax', max_age=30 * 86400)
    return out


@app.post('/api/auth/logout')
async def logout(request: Request):
    token = request.cookies.get('imr_session')
    if token:
        delete_session(token)
    from fastapi.responses import JSONResponse
    out = JSONResponse({'ok': True})
    out.delete_cookie('imr_session')
    return out


@app.get('/api/me')
async def me(request: Request):
    user = request_user(request)
    return {'user': user, 'profile': profile(user['id'])}


@app.get('/api/profile')
async def get_profile(request: Request):
    return profile(request_user(request)['id'])


def fan_example_payload(notation: str) -> dict | None:
    """Turn a fan.csv example notation into tiles the fan catalog can render."""
    parsed, _error = parse_hand((notation or '').strip())
    if parsed is None:
        return None
    return {
        'calls': [str(call) for call in parsed.calls],
        'hand': [str(tile) for tile in parsed.hand_tiles],
        'winning_tile': str(parsed.winning_tile) if parsed.winning_tile else '',
        'self_drawn': bool(parsed.is_self_drawn),
        'notes': parsed.additional_notes,
    }


@app.get('/api/fans')
async def get_fans(request: Request):
    user = user_from_session(request.cookies.get('imr_session'))
    catalog = load_fans_from_csv()
    levels = {fan.id: fan_level(fan.value) for fan in catalog.values()}
    if user is None:
        return {'personal_stats': False, 'fans': [
            {'id': fan.id, 'name_c': fan.name_c, 'name_e': fan.name_e,
             'value': fan.value, 'level': levels[fan.id],
             'desc_c': fan.desc_c, 'desc_e': fan.desc_e, 'hand_format': fan.hand_format,
             'example': fan_example_payload(fan.examples)}
            for fan in sorted(catalog.values(), key=lambda fan: (-fan.value, fan.id))
        ]}
    stats = fan_catalog_stats(user['id'], levels)
    return {'personal_stats': True, 'player_count': stats['player_count'], 'level_stats': stats['level_stats'], 'fans': [
        {'id': fan.id, 'name_c': fan.name_c, 'name_e': fan.name_e,
         'value': fan.value, 'level': levels[fan.id], 'count': stats['counts'].get(fan.id, 0),
         'regular_count': stats['regular_counts'].get(fan.id, 0),
         'overtime_count': stats['overtime_counts'].get(fan.id, 0),
         'players': stats['fan_players'].get(fan.id, 0),
         'desc_c': fan.desc_c, 'desc_e': fan.desc_e, 'hand_format': fan.hand_format,
         'example': fan_example_payload(fan.examples)}
        for fan in sorted(catalog.values(), key=lambda fan: (-fan.value, fan.id))
    ]}


@app.get('/api/leaderboard/winning-hands')
def winning_hands(page: int = Query(1, ge=1, le=5), ranked_only: bool = False, exclude_overtime: bool = False):
    from db import winning_hands_leaderboard
    return winning_hands_leaderboard(page, ranked_only, exclude_overtime)


@app.get('/api/achievements')
async def get_achievements(request: Request):
    return {'achievements': achievements(request_user(request)['id'])}


@app.post('/api/achievements/{achievement_id}/claim')
async def claim_user_achievement(achievement_id: str, request: Request):
    user_id = request_user(request)['id']
    if achievement_id not in ACHIEVEMENT_REWARDS:
        raise HTTPException(404, 'Unknown achievement')
    try:
        earned = claim_achievement(user_id, achievement_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {'earned': earned, 'profile': profile(user_id), 'achievements': achievements(user_id)}


@app.get('/api/replays/{match_id}')
async def get_replay(match_id: str, request: Request):
    replay = replay_for_user(match_id, request_user(request)['id'])
    if not replay:
        raise HTTPException(404, 'Replay not found')
    return replay


@app.get('/api/replays')
async def list_replays(request: Request):
    return {'replays': replays_for_user(request_user(request)['id'])}


async def room_state(room) -> None:
    await lobby.notify_room(room)


async def handle_ws_message(user: dict, msg: dict) -> None:
    msg = parse_client_message(msg).model_dump(exclude_none=True)
    user_id = user['id']
    kind = msg.get('type')
    if kind == 'create_room':
        room = await lobby.create_room(user_id, user['username'], int(msg.get('length', 1)), 'private')
        await room_state(room)
    elif kind == 'join_room':
        room = await lobby.join_room(user_id, user['username'], msg.get('room_id'), msg.get('code'))
        await room_state(room)
        if room.id == '63549000':
            await lobby.start_test_room(room)
    elif kind == 'set_room_config':
        room = await lobby.set_config(user_id, int(msg.get('length', 1)), {}, msg.get('no_elimination'),
                                      msg.get('overtime'))
        await room_state(room)
    elif kind == 'start_room':
        await lobby.start_room(user_id)
    elif kind == 'queue_join':
        await lobby.queue(user_id, user['username'], int(msg.get('length', 1)))
    elif kind == 'queue_leave':
        length = int(msg.get('length', 1))
        await lobby.leave_queue(user_id, length)
    elif kind == 'practice_start':
        await lobby.start_practice(user_id, user['username'], bool(msg.get('overtime', True)))
    elif kind == 'sample_start':
        await lobby.start_sample(user_id, user['username'], msg['sample_id'])
    elif kind == 'leave_room':
        await lobby.leave_room(user_id)
    elif kind == 'return_room':
        await lobby.return_to_room(user_id)
    elif kind == 'continue_hand':
        match = lobby.matches.get(lobby.user_match.get(user_id, ''))
        if match:
            match.continue_hand(user_id, int(msg['hand']))
    elif kind == 'discard':
        match = lobby.matches.get(lobby.user_match.get(user_id, ''))
        if match:
            await match.action(user_id, {'action': 'discard', 'tile': msg.get('tile'),
                                         'face_down': msg.get('face_down', False),
                                         'turn_id': msg.get('turn_id')})
    elif kind == 'self_action':
        match = lobby.matches.get(lobby.user_match.get(user_id, ''))
        if match:
            await match.action(user_id, msg)
    elif kind == 'claim':
        match = lobby.matches.get(lobby.user_match.get(user_id, ''))
        if match:
            await match.claim(user_id, msg)
    elif kind == 'resume':
        match = lobby.matches.get(lobby.user_match.get(user_id, ''))
        if match:
            await match.resume_state(user_id)
        else:
            await send_user(user_id, {'type': 'match_lost', 'reason': 'server_restart'})
    else:
        await send_user(user_id, {'type': 'error', 'message': f'Unknown message type: {kind}'})


@app.websocket('/ws')
async def websocket_endpoint(ws: WebSocket) -> None:
    session_token = ws.cookies.get('imr_session')
    user = user_from_session(session_token)
    if not user:
        await ws.close(code=4401, reason='Login required')
        return
    await ws.accept()
    connections[user['id']] = ws
    player_sockets.setdefault(user['id'], set()).add(ws)
    try:
        await send_user(user['id'], {'type': 'session', 'user': user, 'profile': profile(user['id'])})
        await send_user(user['id'], lobby.snapshot())
        await lobby.connect_user(user['id'])
        existing_match = lobby.matches.get(lobby.user_match.get(user['id'], ''))
        if existing_match:
            await existing_match.resume_state(user['id'])
        while True:
            data = json.loads(await ws.receive_text())
            if not user_from_session(session_token):
                await ws.close(code=4401, reason='Login required')
                return
            try:
                await handle_ws_message(user, data)
            except (ValueError, TypeError) as exc:
                await send_user(user['id'], {'type': 'error', 'message': str(exc)})
            except Exception:
                logger.exception('Error handling websocket message')
                await send_user(user['id'], {'type': 'error', 'message': 'Request failed'})
    except (WebSocketDisconnect, json.JSONDecodeError):
        pass
    finally:
        sockets = player_sockets[user['id']]
        sockets.discard(ws)
        if not sockets:
            player_sockets.pop(user['id'], None)
        is_current = connections.get(user['id']) is ws
        if is_current:
            connections.pop(user['id'], None)
            existing_match = lobby.matches.get(lobby.user_match.get(user['id'], ''))
            if existing_match:
                await existing_match.disconnect_user(user['id'])
            else:
                await lobby.disconnect_user(user['id'])


dist_index = Path(__file__).parent.parent / 'client' / 'dist' / 'index.html'
if dist_index.exists():
    app.mount('/assets', StaticFiles(directory=dist_index.parent / 'assets'), name='assets')
    app.mount('/tiles', StaticFiles(directory=dist_index.parent / 'tiles'), name='tiles')

    auth_hero = dist_index.parent / 'auth-hero.png'
    if auth_hero.exists():
        @app.get('/auth-hero.png')
        async def auth_hero_file():
            return FileResponse(auth_hero)

    lobby_background = dist_index.parent / 'lobby-bg.png'
    if lobby_background.exists():
        @app.get('/lobby-bg.png')
        async def lobby_background_file():
            return FileResponse(lobby_background)

    time_card = dist_index.parent / 'time-card.png'
    if time_card.exists():
        @app.get('/time-card.png')
        async def time_card_file():
            return FileResponse(time_card)

    battle_mark = dist_index.parent / 'imr-battle-mark.png'
    if battle_mark.exists():
        @app.get('/imr-battle-mark.png')
        async def battle_mark_file():
            return FileResponse(battle_mark)

    @app.get('/')
    async def index():
        return FileResponse(dist_index)

    @app.get('/fairness.html')
    async def fairness_page():
        return FileResponse(dist_index.parent / 'fairness.html')

    @app.get('/board-editor.html')
    async def board_editor_page():
        return FileResponse(dist_index.parent / 'board-editor.html')
