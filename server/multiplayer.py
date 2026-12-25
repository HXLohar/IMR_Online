"""In-memory lobby/match coordination for the single-server deployment."""
from __future__ import annotations

import asyncio
import os
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from bots.auto_call_bot import AutoCallBot
from bots.efficiency_bot import EfficiencyBot
from db import award_win, profile, ratings_for_users, save_match, unlock_achievements
from fairness import begin_match, finish_match, wall_hash, wall_order
from game.fsm import GameState, FSMState
from game.player_state import PlayerState
from game.sample_games import SAMPLE_GAMES
from game.tiles import tile_to_str
from rating import hand_items, match_ratings

SendUser = Callable[[int, dict], Awaitable[None]]
BroadcastUsers = Callable[[list[int], dict], Awaitable[None]]
TEST_ROOM_ID = '63549000'


class _ForcedDiscardBot(EfficiencyBot):
    def __init__(self, tile: str):
        self.tile = tile
        self.pending = True

    def decide_turn(self, view: dict) -> dict:
        if self.pending and self.tile in view.get('hand', []):
            self.pending = False
            return {'type': 'discard', 'action': 'discard', 'tile': self.tile, 'face_down': False}
        return super().decide_turn(view)


@dataclass
class Seat:
    user_id: int | None = None
    username: str = ''
    bot: str | None = None
    connected: bool = False

    @property
    def is_bot(self) -> bool:
        return self.bot is not None

    def payload(self, seat: int) -> dict:
        return {'seat': seat, 'user_id': self.user_id, 'name': self.username or self.bot or 'Open',
                'is_bot': self.is_bot, 'bot': self.bot, 'connected': self.connected or self.is_bot}


@dataclass
class Room:
    id: str
    owner_id: int | None
    owner_name: str
    length: int = 1
    visibility: str = 'private'
    code: str | None = None
    no_elimination: bool = False
    overtime: bool = True
    seats: list[Seat] = field(default_factory=lambda: [Seat() for _ in range(4)])

    def __post_init__(self) -> None:
        if self.owner_id is not None:
            self.seats[0] = Seat(self.owner_id, self.owner_name)

    def users(self) -> list[int]:
        return [s.user_id for s in self.seats if s.user_id is not None]

    def view(self) -> dict:
        return {'id': self.id, 'owner_id': self.owner_id, 'owner_name': self.owner_name,
                'length': self.length, 'visibility': self.visibility, 'code': self.code,
                'no_elimination': self.no_elimination, 'overtime': self.overtime,
                'seats': [s.payload(i) for i, s in enumerate(self.seats)]}


class Match:
    def __init__(self, match_id: str, mode: str, length: int, seats: list[Seat], send_user: SendUser,
                 broadcast_users: BroadcastUsers, finished_fn: Callable[[str, list[int]], Awaitable[None]] | None = None,
                 no_elimination: bool = False, return_room: Room | None = None,
                 sample_id: str | None = None, overtime: bool = True):
        self.id = match_id
        self.mode = mode
        self.length = length
        self.seats = seats
        self.send_user = send_user
        self.broadcast_users = broadcast_users
        self.finished_fn = finished_fn
        self.no_elimination = no_elimination if mode == 'room' else False
        self.return_room = return_room
        self.sample_id = sample_id
        self.overtime_enabled = overtime
        self.rating_start: dict[int, int] = {}
        self.rating_items: dict[int, list[dict]] = {seat: [] for seat in range(4)}
        self.hand_no = 0
        self._server_key: str | None = None
        self.fairness: dict | None = None
        self.replay: list[dict] = []
        self.finished = False
        self._continue_hand = asyncio.Event()
        self._advance_task: asyncio.Task | None = None
        self.offline_since: dict[int, float] = {}
        self.offline_used: dict[int, float] = {}
        self.takeover: set[int] = set()
        self._offline_tasks: dict[int, asyncio.Task] = {}
        self._lock = asyncio.Lock()
        players: list[PlayerState] = []
        for seat, slot in enumerate(seats):
            p = PlayerState(seat=seat, name=slot.username or slot.bot or f'Seat {seat}', is_bot=slot.is_bot)
            if slot.bot == 'auto_call':
                p.bot = AutoCallBot()
            elif slot.bot == 'discard_only':
                from bots.discard_only_bot import DiscardOnlyBot
                p.bot = DiscardOnlyBot()
            else:
                p.bot = EfficiencyBot()
            p.score = 10_000
            players.append(p)
        self.game = GameState(players, self._send_seat, self._broadcast,
                              hand_complete_fn=self._hand_complete, timeout_fn=self._game_timeout,
                              achievement_fn=self._achievement_unlocked, overtime_enabled=overtime)
        self.game.time_cards_remaining = [{1: 2, 4: 3, 8: 4}.get(length, 2)] * len(seats)

    def user_ids(self) -> list[int]:
        return [s.user_id for s in self.seats if s.user_id is not None]

    async def _send_seat(self, seat: int, msg: dict) -> None:
        self.replay.append({'scope': 'seat', 'seat': seat, 'message': msg})
        user_id = self.seats[seat].user_id
        if user_id is not None:
            await self.send_user(user_id, msg)
        if seat in self.offline_since and msg.get('type') == 'your_turn' and seat not in self._offline_tasks:
            await self._broadcast({'type': 'match_paused', 'seat': seat,
                                   'seconds_left': max(0, 60 - self.offline_used.get(seat, 0))})
            self._offline_tasks[seat] = asyncio.create_task(self._takeover_after_timeout(seat))
        if seat in self.offline_since and msg.get('type') == 'claim_window':
            claim = 'win' if 'win' in msg.get('your_options', []) else 'skip'
            asyncio.create_task(self.game.handle_claim(seat, {'claim': claim}))

    async def _broadcast(self, msg: dict) -> None:
        self.replay.append({'scope': 'all', 'message': msg, 'recorded_at': time.time()})
        await self.broadcast_users(self.user_ids(), msg)
        if msg.get('type') == 'overtime_started':
            for seat in msg.get('spectator_seats', []):
                task = self._offline_tasks.pop(seat, None)
                if task is not None:
                    task.cancel()
                self.offline_since.pop(seat, None)

    async def start(self) -> None:
        async with self._lock:
            if self.hand_no:
                return
            self.hand_no = 1
            if self.mode == 'sample':
                if self.sample_id not in SAMPLE_GAMES:
                    raise ValueError('Unknown sample game')
                setup = SAMPLE_GAMES[self.sample_id]
                self.game.dealer = int(setup['dealer'])
                if self.sample_id == 'quad_last_tile':
                    self.game.players[2].bot = _ForcedDiscardBot('G')
                await self._broadcast({
                    'type': 'match_started', 'match_id': self.id, 'length': 1, 'mode': 'sample',
                    'overtime': self.overtime_enabled,
                    'fairness': None, 'dealer': self.game.dealer,
                    'players': [{**slot.payload(i), 'score': self.game.players[i].score}
                                for i, slot in enumerate(self.seats)],
                })
                await self.game.start_sample(self.sample_id)
                return
            if self.mode == 'matchmaking':
                user_ratings = ratings_for_users(self.user_ids())
                self.rating_start = {seat: user_ratings.get(slot.user_id, 0)
                                     for seat, slot in enumerate(self.seats)}
            self._server_key, self.fairness = begin_match(self.id, [slot.payload(i) for i, slot in enumerate(self.seats)])
            self._prepare_wall()
            await self._broadcast({'type': 'match_started', 'match_id': self.id, 'length': self.length, 'mode': self.mode,
                                   'fairness': self.fairness, 'overtime': self.overtime_enabled,
                                   'players': [{**slot.payload(i), 'score': self.game.players[i].score}
                                               for i, slot in enumerate(self.seats)]})
            await self.game.start()

    def _prepare_wall(self) -> None:
        assert self.fairness is not None and self._server_key is not None
        self.fairness = {**self.fairness, 'hand': self.hand_no, 'dealer': self.game.dealer}
        self.game._wall_order = wall_order(self._server_key, self.fairness)
        self.fairness['wall_hash'] = wall_hash(self.game._wall_order)

    async def _game_timeout(self, kind: str, serial: int) -> None:
        async with self._lock:
            if not self.finished:
                await self.game.timeout(kind, serial)

    async def _hand_complete(self, result: dict) -> None:
        if self.mode == 'matchmaking' and result.get('type') in ('hand_result', 'draw_result'):
            for seat, items in hand_items(result, self.rating_start).items():
                self.rating_items[seat].extend(items)
        if (self.mode in ('matchmaking', 'room', 'test_room')
                and result.get('type') == 'hand_result'):
            for winner in result['winners']:
                seat = winner['seat']
                user_id = self.seats[seat].user_id
                if user_id is None:
                    continue
                award = award_win(self.id, self.hand_no, user_id, winner, include_sources=True)
                earned = int(award['earned'])
                if earned:
                    await self._send_seat(seat, {'type': 'progression_award', 'earned': earned,
                                                 'sources': award['sources'],
                                                 'profile': profile(user_id)})
                fan_ids = {fan['id'] for fan in winner['fans']}
                achievements = []
                if winner['cumulative_mangan']:
                    achievements.append('cumulative_mangan')
                if {407, 409} <= fan_ids:
                    achievements.append('double_joy')
                await self._achievement_unlocked(seat, achievements)
        bankrupt = not self.no_elimination and any(player.score < 0 for player in self.game.players)
        if self.hand_no < self.length and not bankrupt:
            pause = max(0.0, float(os.getenv('IMR_HAND_PAUSE_SECONDS', '5')))
            if pause:
                self._advance_task = asyncio.create_task(self._advance_after_pause(pause))
            else:
                await self._advance_hand()
            return

        self.finished = True
        ordered = sorted(enumerate(self.game.players), key=lambda pair: pair[1].score, reverse=True)
        ranks: dict[int, int] = {}
        for index, (seat, player) in enumerate(ordered):
            ranks[seat] = 1 + sum(other.score > player.score for other in self.game.players)
        results = [{'seat': seat, 'name': self.game.players[seat].name, 'score': self.game.players[seat].score,
                    'rank': ranks[seat]} for seat in range(4)]
        players = [{'user_id': slot.user_id, 'seat': seat, 'score': self.game.players[seat].score,
                    'rank': ranks[seat]} for seat, slot in enumerate(self.seats) if slot.user_id is not None]
        rating_by_seat = (match_ratings(self.rating_start, self.rating_items,
                          {seat: player.score for seat, player in enumerate(self.game.players)}, self.length)
                          if self.mode == 'matchmaking' else {})
        rating_changes = {slot.user_id: rating_by_seat[seat] for seat, slot in enumerate(self.seats)
                          if slot.user_id is not None and seat in rating_by_seat}
        saved = False
        if self.mode != 'sample':
            saved = save_match(self.id, self.mode, self.length, self.replay, results, players, rating_changes)
            finish_match(self.id)
        if saved:
            for seat, change in rating_by_seat.items():
                user_id = self.seats[seat].user_id
                if user_id is not None:
                    await self.send_user(user_id, {'type': 'rating_result', 'match_id': self.id, **change})
        if self.finished_fn:
            await self.finished_fn(self.id, self.user_ids())
        await self._broadcast({'type': 'match_finished', 'match_id': self.id, 'results': results,
                               'formal': self.mode == 'matchmaking',
                               'ended_early': bankrupt and self.hand_no < self.length})

    async def _advance_after_pause(self, pause: float) -> None:
        try:
            await asyncio.wait_for(self._continue_hand.wait(), pause)
        except asyncio.TimeoutError:
            pass
        async with self._lock:
            if not self.finished:
                await self._advance_hand()

    async def _advance_hand(self) -> None:
        self._continue_hand.clear()
        self.hand_no += 1
        if self.length in (4, 8) and self.hand_no in (3, 5, 7):
            for seat in range(len(self.seats)):
                self.game.time_cards_remaining[seat] += 1
                await self.game.send(seat, {
                    'type': 'time_cards_updated',
                    'cards_remaining': self.game.time_cards_remaining[seat],
                })
        self.game.dealer = (self.game.dealer + 1) % 4
        self._prepare_wall()
        self.game.state = FSMState.WAITING
        await self._broadcast({'type': 'next_hand', 'hand': self.hand_no, 'total_hands': self.length,
                               'fairness': self.fairness,
                               'dealer': self.game.dealer})
        await self.game._deal()

    async def _achievement_unlocked(self, seat: int, achievement_ids: list[str]) -> None:
        if self.mode not in ('matchmaking', 'room', 'test_room') or not achievement_ids:
            return
        user_id = self.seats[seat].user_id
        if user_id is None:
            return
        unlocked = unlock_achievements(user_id, achievement_ids)
        if unlocked:
            await self._send_seat(seat, {'type': 'achievements_unlocked', 'ids': unlocked})

    async def action(self, user_id: int, action: dict) -> None:
        seat = next((i for i, slot in enumerate(self.seats) if slot.user_id == user_id), None)
        if seat is None:
            return
        async with self._lock:
            if action.get('turn_id') != self.game.turn_id:
                await self.send_user(user_id, {'type': 'error', 'message': 'Expired turn'})
                return
            if self.game.turn_deadline_at is not None and time.time() >= self.game.turn_deadline_at:
                await self.send_user(user_id, {'type': 'error', 'message': 'Expired turn'})
                return
            await self.game.handle_player_action(seat, action)

    def continue_hand(self, user_id: int, hand_no: int) -> None:
        is_player = any(slot.user_id == user_id for slot in self.seats)
        if hand_no == self.hand_no and self.hand_no < self.length and is_player:
            self._continue_hand.set()

    async def claim(self, user_id: int, action: dict) -> None:
        seat = next((i for i, slot in enumerate(self.seats) if slot.user_id == user_id), None)
        if seat is not None:
            async with self._lock:
                if action.get('window_id') != self.game.window_id:
                    await self.send_user(user_id, {'type': 'error', 'message': 'Expired claim window'})
                    return
                if self.game.window_deadline_at is not None and time.time() >= self.game.window_deadline_at:
                    await self.send_user(user_id, {'type': 'error', 'message': 'Expired claim window'})
                    return
                await self.game.handle_claim(seat, action)

    async def disconnect_user(self, user_id: int) -> None:
        async with self._lock:
            seat = next((i for i, slot in enumerate(self.seats) if slot.user_id == user_id), None)
            if seat is None or self.finished:
                return
            self.seats[seat].connected = False
            if seat not in self.game.active_seats:
                return
            self.offline_since[seat] = asyncio.get_running_loop().time()
            if seat not in self._offline_tasks:
                await self._broadcast({'type': 'match_paused', 'seat': seat,
                                       'seconds_left': max(0, 60 - self.offline_used.get(seat, 0))})
                self._offline_tasks[seat] = asyncio.create_task(self._takeover_after_timeout(seat))

    async def reconnect_user(self, user_id: int) -> None:
        async with self._lock:
            await self._reconnect_user_locked(user_id)

    async def _reconnect_user_locked(self, user_id: int) -> None:
        seat = next((i for i, slot in enumerate(self.seats) if slot.user_id == user_id), None)
        if seat is None:
            return
        self.seats[seat].connected = True
        task = self._offline_tasks.pop(seat, None)
        if task:
            task.cancel()
        if seat in self.offline_since:
            elapsed = asyncio.get_running_loop().time() - self.offline_since.pop(seat)
            if self.game.current_seat == seat:
                self.offline_used[seat] = self.offline_used.get(seat, 0) + elapsed
            await self._broadcast({'type': 'match_resumed', 'seat': seat})
        self.takeover.discard(seat)
        self.game.players[seat].is_bot = self.seats[seat].is_bot

    async def _takeover_after_timeout(self, seat: int) -> None:
        remaining = max(0, 60 - self.offline_used.get(seat, 0))
        try:
            await asyncio.sleep(remaining)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if seat not in self.offline_since or self.finished:
                return
            self.takeover.add(seat)
            self.offline_used[seat] = 60
            self.offline_since.pop(seat, None)
            self.game.players[seat].is_bot = True
            await self._broadcast({'type': 'player_takeover', 'seat': seat})
            if self.game.current_seat == seat and self.game.state == FSMState.PLAYER_TURN:
                p = self.game.players[seat]
                if p.hand:
                    await self.game.handle_player_action(seat, {
                        'action': 'discard', 'tile': tile_to_str(p.hand[-1]),
                    })

    async def resume_state(self, user_id: int) -> None:
        async with self._lock:
            seat = next((i for i, slot in enumerate(self.seats) if slot.user_id == user_id), None)
            if seat is None:
                return
            await self._reconnect_user_locked(user_id)
            snapshot = self.game.snapshot(seat)
            snapshot.update({
                'fairness': self.fairness,
                'match_id': self.id,
                'hand': self.hand_no,
                'total_hands': self.length,
                'mode': self.mode,
                'overtime': self.overtime_enabled,
                'takeover_seats': sorted(self.takeover),
                'players': [{**slot.payload(i), **snapshot['players'][i],
                             'is_bot': slot.is_bot or self.game.players[i].is_bot,
                             'connected': slot.connected or slot.is_bot}
                            for i, slot in enumerate(self.seats)],
            })
            await self.send_user(user_id, {'type': 'match_snapshot', **snapshot})
            await self.send_user(user_id, {'type': 'match_resume', 'match_id': self.id,
                                           'hand': self.hand_no, 'snapshot': snapshot})


class Lobby:
    def __init__(self, send_user: SendUser, broadcast_users: BroadcastUsers):
        self.send_user = send_user
        self.broadcast_users = broadcast_users
        self.rooms: dict[str, Room] = {}
        self.matches: dict[str, Match] = {}
        self.queues: dict[int, list[tuple[int, str]]] = {1: [], 4: [], 8: []}
        self.user_room: dict[int, str] = {}
        self.user_match: dict[int, str] = {}
        self.connected_users: set[int] = set()
        self._ensure_test_room()

    def _ensure_test_room(self) -> Room:
        existing = self.rooms.get(TEST_ROOM_ID)
        if existing is not None:
            return existing
        room = Room(TEST_ROOM_ID, None, 'Internal test', 1, 'private', TEST_ROOM_ID,
                    overtime=False)
        room.seats[1] = Seat(username='Bot_A', bot='efficiency')
        room.seats[2] = Seat(username='Bot_B', bot='efficiency')
        self.rooms[TEST_ROOM_ID] = room
        return room

    def snapshot(self) -> dict:
        test_room = self.rooms.get(TEST_ROOM_ID)
        counts = {str(length): {'waiting': len(queue), 'playing': 0}
                  for length, queue in self.queues.items()}
        for match in self.matches.values():
            if match.mode == 'matchmaking' and not match.finished:
                counts[str(match.length)]['playing'] += len(match.user_ids())
        return {'type': 'lobby_state', 'rooms': [test_room.view()] if test_room else [],
                'match_counts': counts}

    def queued_length(self, user_id: int) -> int | None:
        return next((length for length, queue in self.queues.items()
                     if any(uid == user_id for uid, _ in queue)), None)

    async def notify_lobby(self) -> None:
        # The application broadcasts this to currently connected users.
        await self.broadcast_users([], self.snapshot())

    async def notify_room(self, room: Room) -> None:
        await self.broadcast_users(room.users(), {'type': 'room_state', 'room': room.view()})

    def room_for(self, user_id: int) -> Room | None:
        return self.rooms.get(self.user_room.get(user_id, ''))

    async def connect_user(self, user_id: int) -> None:
        self.connected_users.add(user_id)
        length = self.queued_length(user_id)
        if length:
            await self.send_user(user_id, {'type': 'queue_joined', 'length': length, 'size': len(self.queues[length])})
        room = self.room_for(user_id)
        if room is None:
            return
        for seat in room.seats:
            if seat.user_id == user_id:
                seat.connected = True
                break
        await self.notify_room(room)

    async def disconnect_user(self, user_id: int) -> None:
        self.connected_users.discard(user_id)
        queue_changed = False
        for length in self.queues:
            filtered = [(uid, name) for uid, name in self.queues[length] if uid != user_id]
            queue_changed = queue_changed or len(filtered) != len(self.queues[length])
            self.queues[length] = filtered
        room = self.room_for(user_id)
        if room is None:
            if queue_changed:
                await self.notify_lobby()
            return
        for seat in room.seats:
            if seat.user_id == user_id:
                seat.connected = False
                break
        await self.notify_room(room)

    async def create_room(self, user_id: int, username: str, length: int, visibility: str) -> Room:
        if user_id in self.user_room or user_id in self.user_match or self.queued_length(user_id):
            raise ValueError('Already in a room')
        if length not in (1, 4, 8):
            raise ValueError('Invalid room settings')
        visibility = 'private'
        room_id = str(secrets.randbelow(90_000_000) + 10_000_000)
        while room_id in self.rooms:
            room_id = str(secrets.randbelow(90_000_000) + 10_000_000)
        room = Room(room_id, user_id, username, length, visibility, secrets.token_urlsafe(6))
        room.seats[0].connected = user_id in self.connected_users
        self.rooms[room_id] = room
        self.user_room[user_id] = room_id
        await self.notify_lobby()
        return room

    async def start_practice(self, user_id: int, username: str, overtime: bool = True) -> Match:
        if user_id in self.user_room or user_id in self.user_match or self.queued_length(user_id):
            raise ValueError('Already in a room')
        seats = [
            Seat(user_id, username),
            Seat(username='Bot_A', bot='efficiency'),
            Seat(username='Bot_B', bot='efficiency'),
            Seat(username='Bot_C', bot='efficiency'),
        ]
        match = self._make_match('practice', 1, seats, overtime=overtime)
        self.matches[match.id] = match
        self.user_match[user_id] = match.id
        await match.start()
        return match

    async def start_sample(self, user_id: int, username: str, sample_id: str) -> Match:
        if sample_id not in SAMPLE_GAMES:
            raise ValueError('Unknown sample game')
        if user_id in self.user_room or user_id in self.user_match or self.queued_length(user_id):
            raise ValueError('Already in a room')
        seats = [
            Seat(user_id, username),
            Seat(username='Bot_A', bot='efficiency'),
            Seat(username='Bot_B', bot='efficiency'),
            Seat(username='Bot_C', bot='efficiency'),
        ]
        seats[0].connected = user_id in self.connected_users
        match = self._make_match('sample', 1, seats, sample_id=sample_id, overtime=False)
        self.matches[match.id] = match
        self.user_match[user_id] = match.id
        await match.start()
        return match

    async def start_test_room(self, room: Room) -> Match | None:
        if room.id != TEST_ROOM_ID or any(slot.user_id is None and not slot.is_bot for slot in room.seats):
            return None
        match = self._make_match('test_room', room.length, room.seats, room.no_elimination,
                                 overtime=room.overtime)
        self.rooms.pop(room.id, None)
        for uid in room.users():
            self.user_room.pop(uid, None)
            self.user_match[uid] = match.id
        self.matches[match.id] = match
        self._ensure_test_room()
        await self.notify_lobby()
        await match.start()
        return match

    async def join_room(self, user_id: int, username: str, room_id: str | None = None, code: str | None = None) -> Room:
        if user_id in self.user_room or user_id in self.user_match or self.queued_length(user_id):
            raise ValueError('Already in a room')
        room = next((r for r in self.rooms.values() if (room_id and r.id == room_id) or (code and r.code == code)), None)
        if room is None:
            raise ValueError('Room not found')
        seat = next((s for s in room.seats if s.user_id is None and not s.is_bot), None)
        if seat is None:
            raise ValueError('Room is full')
        seat.user_id, seat.username = user_id, username
        seat.connected = user_id in self.connected_users
        self.user_room[user_id] = room.id
        await self.notify_lobby()
        return room

    async def set_config(self, user_id: int, length: int, bots: dict[str, str | None],
                         no_elimination: bool | None = None, overtime: bool | None = None) -> Room:
        room = self._owned_room(user_id)
        if room.length not in (1, 4, 8) or length not in (1, 4, 8):
            raise ValueError('Invalid length')
        room.length = length
        if no_elimination is not None:
            room.no_elimination = no_elimination
        if overtime is not None:
            room.overtime = overtime
        for key, bot in bots.items():
            seat = int(key)
            if seat <= 0 or seat >= 4 or bot not in (None, 'efficiency', 'auto_call', 'discard_only'):
                raise ValueError('Invalid bot setting')
            slot = room.seats[seat]
            if slot.user_id is not None:
                raise ValueError('Seat is occupied')
            slot.bot = bot
            slot.username = ''
            slot.connected = False
        await self.notify_lobby()
        return room

    async def leave_room(self, user_id: int) -> None:
        room_id = self.user_room.pop(user_id, None)
        room = self.rooms.get(room_id or '')
        if room is None:
            return
        if room.owner_id == user_id:
            user_ids = room.users()
            for uid in user_ids:
                self.user_room.pop(uid, None)
            del self.rooms[room.id]
            for uid in user_ids:
                await self.send_user(uid, {'type': 'room_closed', 'room_id': room.id, 'reason': 'owner_left'})
        else:
            for slot in room.seats:
                if slot.user_id == user_id:
                    slot.user_id, slot.username, slot.connected = None, '', False
                    break
            await self.notify_room(room)
            await self.send_user(user_id, {'type': 'room_left', 'room_id': room.id})
        await self.notify_lobby()

    async def leave_queue(self, user_id: int, length: int) -> None:
        self.queues.get(length, [])[:] = [(uid, name) for uid, name in self.queues.get(length, []) if uid != user_id]
        await self.send_user(user_id, {'type': 'queue_left', 'length': length})
        await self.notify_lobby()

    async def start_room(self, user_id: int) -> Match:
        room = self._owned_room(user_id)
        if any(slot.user_id is None and not slot.is_bot for slot in room.seats):
            raise ValueError('Fill every seat before starting')
        match = self._make_match('room', room.length, room.seats, room.no_elimination,
                                 return_room=room, overtime=room.overtime)
        del self.rooms[room.id]
        for uid in room.users():
            self.user_room.pop(uid, None)
            self.user_match[uid] = match.id
        self.matches[match.id] = match
        await self.notify_lobby()
        await match.start()
        return match

    async def queue(self, user_id: int, username: str, length: int) -> Match | None:
        if (length not in (1, 4) or user_id in self.user_room or user_id in self.user_match
                or self.queued_length(user_id) not in (None, length)):
            raise ValueError('Invalid queue request')
        if not any(uid == user_id for uid, _ in self.queues[length]):
            self.queues[length].append((user_id, username))
        if len(self.queues[length]) < 4:
            await self.send_user(user_id, {'type': 'queue_joined', 'length': length, 'size': len(self.queues[length])})
            await self.notify_lobby()
            return None
        users = self.queues[length][:4]
        del self.queues[length][:4]
        seats = [Seat(uid, name) for uid, name in users]
        match = self._make_match('matchmaking', length, seats)
        self.matches[match.id] = match
        for uid, _ in users:
            self.user_match[uid] = match.id
        await match.start()
        await self.notify_lobby()
        return match

    def _make_match(self, mode: str, length: int, seats: list[Seat], no_elimination: bool = False,
                    return_room: Room | None = None, sample_id: str | None = None,
                    overtime: bool = True) -> Match:
        return Match(uuid.uuid4().hex, mode, length, seats, self.send_user, self.broadcast_users,
                     self._match_finished, no_elimination, return_room, sample_id, overtime)

    async def _match_finished(self, match_id: str, user_ids: list[int]) -> None:
        match = self.matches.pop(match_id, None)
        for uid in user_ids:
            if self.user_match.get(uid) == match_id:
                self.user_match.pop(uid, None)
        if match and match.mode == 'matchmaking':
            await self.notify_lobby()
        room = match.return_room if match and match.mode == 'room' else None
        if room is not None:
            self.rooms[room.id] = room
            for seat in room.seats:
                seat.connected = seat.is_bot or seat.user_id in self.connected_users
                if seat.user_id is not None:
                    self.user_room[seat.user_id] = room.id

    async def return_to_room(self, user_id: int) -> None:
        room = self.room_for(user_id)
        if room is None:
            raise ValueError('No room to return to')
        await self.send_user(user_id, {'type': 'room_state', 'room': room.view()})

    def _owned_room(self, user_id: int) -> Room:
        room_id = self.user_room.get(user_id)
        room = self.rooms.get(room_id or '')
        if room is None or room.owner_id != user_id:
            raise ValueError('Only the room owner can do that')
        return room
