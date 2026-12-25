"""
Turn / claim state machine for IMR Online.

States: WAITING → DEALING → PLAYER_TURN → AWAIT_CLAIMS → KONG_DRAW
        → HAND_END | EXHAUSTIVE_DRAW → MATCH_END

All state is held on the GameState object.  The FSM exposes two public methods:
  - handle_player_action(seat, action) → list[Event]
  - handle_claim(seat, claim_action) → list[Event]

Events are plain dicts that the room layer forwards to WebSocket clients.
The resolve_claims() helper is a pure function for easy unit-testing.
"""
from __future__ import annotations
import asyncio
import secrets
from collections import deque
import os
import time
from copy import copy
from dataclasses import dataclass
from enum import Enum, auto
from typing import Callable, Awaitable

from game.tiles import Tile, tile_from_str, tile_to_str
from game.wall import Wall
from game.sample_games import SAMPLE_GAMES, build_sample_wall
from game.player_state import PlayerState
from game.legal import (
    can_straight_call, can_triplet_call, can_direct_quad_call,
    can_upgraded_quad_declare, can_concealed_quad_declare,
    can_win_on_discard, can_win_self_drawn,
    can_add_straight_triplet_call, can_add_pass, legal_claims,
)
from game.redraw import is_redraw_eligible
from game.settle import settle_wins, settle_exhaustive_draw, meets_threshold
from scoring.parsing import Call, CallType
from scoring.api import WinFlags, ScoringResult, waits, score_hand
from progression import fan_level
from scoring.fan import MANGAN, check_121_all_waits_thirteen_orphans

STRAIGHT_CALL = 'straight_call'


def _bot_delay() -> float:
    return max(0.0, float(os.getenv('IMR_BOT_DELAY_SECONDS', '0.5')))
TRIPLET_CALL = 'triplet_call'
DIRECT_QUAD_CALL = 'direct_quad_call'
UPGRADED_QUAD_DECLARE = 'upgraded_quad_declare'
CONCEALED_QUAD_DECLARE = 'concealed_quad_declare'
DECLARE_WAIT = 'declare_wait'

# ---------------------------------------------------------------------------
# State enum
# ---------------------------------------------------------------------------

class FSMState(Enum):
    WAITING = auto()
    DEALING = auto()
    PLAYER_TURN = auto()
    AWAIT_CLAIMS = auto()
    KONG_DRAW = auto()
    HAND_END = auto()
    EXHAUSTIVE_DRAW = auto()
    MATCH_END = auto()


# ---------------------------------------------------------------------------
# Claim resolution (pure function — unit-testable)
# ---------------------------------------------------------------------------

@dataclass
class ClaimResolution:
    winners: list[int]    # seats declaring win (多响)
    call_seat: int | None # seat making straight/triplet/quad call (None if no call)
    call_action: dict | None


def resolve_claims(
    discard: Tile,
    from_seat: int,
    claims: dict[int, dict],   # seat -> {'claim': str, ...}
    num_players: int = 4,
    active_seats: list[int] | None = None,
) -> ClaimResolution:
    """
    Resolve competing claims according to IMR priority:
      win > direct quad call > triplet call > straight call
    Ties in same priority → smallest circular distance from from_seat (next seat wins).
    Multi-win (一炮多響): ALL win claims succeed simultaneously.
    """
    winners = [s for s, c in claims.items() if c.get('claim') == 'win']
    if winners:
        return ClaimResolution(winners=winners, call_seat=None, call_action=None)

    def priority(claim: str) -> int:
        return {DIRECT_QUAD_CALL: 3, TRIPLET_CALL: 2, STRAIGHT_CALL: 1}.get(claim, 0)

    best_prio = 0
    best_seat: int | None = None
    best_action: dict | None = None

    for seat, action in claims.items():
        claim = action.get('claim', 'skip')
        p = priority(claim)
        if p == 0:
            continue
        if p > best_prio:
            best_prio = p
            best_seat = seat
            best_action = action
        elif p == best_prio:
            # Tie-break: closer to from_seat (circular)
            if active_seats is None:
                dist_new = (seat - from_seat) % num_players
                dist_cur = (best_seat - from_seat) % num_players
            else:
                order = sorted(active_seats, key=lambda candidate: (candidate - from_seat) % num_players)
                dist_new = order.index(seat)
                dist_cur = order.index(best_seat)
            if dist_new < dist_cur:
                best_seat = seat
                best_action = action

    return ClaimResolution(winners=[], call_seat=best_seat, call_action=best_action)


# ---------------------------------------------------------------------------
# GameState
# ---------------------------------------------------------------------------

class GameState:
    def __init__(
        self,
        players: list[PlayerState],
        send_fn: Callable[[int, dict], Awaitable[None]] | None = None,
        broadcast_fn: Callable[[dict], Awaitable[None]] | None = None,
        seed: int | None = None,
        hand_complete_fn: Callable[[dict], Awaitable[None]] | None = None,
        timeout_fn: Callable[[str, int], Awaitable[None]] | None = None,
        achievement_fn: Callable[[int, list[str]], Awaitable[None]] | None = None,
        overtime_enabled: bool = True,
    ):
        self.players = players
        self.num_players = len(players)
        self.send = send_fn or (lambda seat, msg: None)
        self.broadcast = broadcast_fn or (lambda msg: None)
        self._seed = seed
        self._wall_order: list[int] | None = None
        self.hand_complete_fn = hand_complete_fn
        self.timeout_fn = timeout_fn
        self.achievement_fn = achievement_fn
        self.overtime_enabled = overtime_enabled

        self.state = FSMState.WAITING
        self.wall: Wall | None = None
        self.current_seat: int = 0
        self.dealer: int = 0

        # Pending discard info during AWAIT_CLAIMS
        self._pending_discard: Tile | None = None
        self._pending_from_seat: int = 0
        self._claims: dict[int, dict] = {}     # seat -> claim action
        self._claims_received: int = 0
        self._claim_options: dict[int, list[str]] = {}
        self._no_claim_next_seat: int | None = None
        self._no_claim_quad_draw_seat: int | None = None

        # Monotonic IDs make late client messages harmless, while wall-clock
        # deadlines are sent to clients for reconnect-safe display.
        self.turn_id = 0
        self.turn_deadline_at: float | None = None
        self.window_id = 0
        self.window_deadline_at: float | None = None
        self._timeout_task: asyncio.Task | None = None
        self.time_cards_remaining = [2] * self.num_players
        self._extension_used: set[int] = set()
        self._turn_flags = WinFlags()
        self._opening_wait: dict[int, bool] = {}
        self._recent_discards: deque[Tile] = deque(maxlen=5)
        self._delay_count = 0
        self._draw_count = 0
        self._pending_robbing_quad = False
        self._pending_upgraded_quad: tuple[int, Tile] | None = None
        self._called_river_tiles: dict[int, list[int]] = {}
        self.overtime_active = False
        self.active_seats = set(range(self.num_players))
        self._overtime_result = None

    def _next_active_seat(self, seat: int) -> int:
        for offset in range(1, self.num_players + 1):
            candidate = (seat + offset) % self.num_players
            if candidate in self.active_seats:
                return candidate
        raise RuntimeError('No active seats remain')

    def _cancel_timeout(self) -> None:
        task = self._timeout_task
        self._timeout_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        self.turn_deadline_at = None
        self.window_deadline_at = None

    def _open_turn_clock(self, seconds: float = 10.0) -> None:
        self._cancel_timeout()
        self._extension_used.clear()
        self.turn_id += 1
        self.turn_deadline_at = time.time() + seconds
        if self.timeout_fn:
            self._timeout_task = asyncio.create_task(self._timeout_after('turn', self.turn_id, seconds))

    def _open_claim_clock(self, seconds: float) -> None:
        self._cancel_timeout()
        self._extension_used.clear()
        self.window_id += 1
        self.window_deadline_at = time.time() + seconds
        if self.timeout_fn:
            self._timeout_task = asyncio.create_task(self._timeout_after('claim', self.window_id, seconds))

    async def _timeout_after(self, kind: str, serial: int, seconds: float) -> None:
        try:
            await asyncio.sleep(seconds)
            if self.timeout_fn:
                await self.timeout_fn(kind, serial)
        except asyncio.CancelledError:
            return

    async def timeout(self, kind: str, serial: int) -> None:
        """Apply a timeout only if its serial still names the live phase."""
        if kind == 'turn' and self.state == FSMState.PLAYER_TURN and serial == self.turn_id:
            seat = self.current_seat
            if await self._auto_extend_after_timeout(kind, serial, seat):
                return
            p = self.players[self.current_seat]
            self._cancel_timeout()
            await self.broadcast({'type': 'turn_timeout', 'seat': self.current_seat, 'turn_id': serial})
            if p.hand:
                await self._do_discard(self.current_seat, p.hand[-1], False)
        elif kind == 'claim' and self.state == FSMState.AWAIT_CLAIMS and serial == self.window_id:
            pending_seat = None
            for offset in range(1, self.num_players):
                candidate = (self._pending_from_seat + offset) % self.num_players
                options = self._claim_options.get(candidate, [])
                if (candidate in self.active_seats and candidate not in self._claims
                        and any(option != 'skip' for option in options)
                        and self.time_cards_remaining[candidate] > 0):
                    pending_seat = candidate
                    break
            if pending_seat is not None and await self._auto_extend_after_timeout(kind, serial, pending_seat):
                return
            self._cancel_timeout()
            await self.broadcast({'type': 'claim_timeout', 'window_id': serial})
            for seat in self.active_seats:
                if seat != self._pending_from_seat and seat not in self._claims:
                    self._claims[seat] = {'claim': 'skip'}
                    self._claims_received += 1
            await self._resolve_claims_phase()

    async def _auto_extend_after_timeout(self, phase: str, serial: int, seat: int) -> bool:
        """Automatically spend one card on the first timeout of a decision."""
        if self._extension_used or self.time_cards_remaining[seat] <= 0:
            return False
        if phase == 'turn':
            if self.state != FSMState.PLAYER_TURN or serial != self.turn_id or seat != self.current_seat:
                return False
            deadline = self.turn_deadline_at
        elif phase == 'claim':
            if (self.state != FSMState.AWAIT_CLAIMS or serial != self.window_id
                    or seat not in self._claim_options or seat in self._claims
                    or not any(option != 'skip' for option in self._claim_options[seat])):
                return False
            deadline = self.window_deadline_at
        else:
            return False
        if deadline is None:
            return False

        self.time_cards_remaining[seat] -= 1
        self._extension_used.add(seat)
        self._cancel_timeout()
        new_deadline = max(deadline, time.time()) + 10
        if phase == 'claim':
            self.window_deadline_at = new_deadline
        else:
            self.turn_deadline_at = new_deadline
        if self.timeout_fn:
            self._timeout_task = asyncio.create_task(
                self._timeout_after(phase, serial, max(0, new_deadline - time.time())))
        await self.broadcast({
            'type': 'time_extended', 'phase': phase, 'seat': seat,
            'serial': serial, 'deadline_at_ms': int(new_deadline * 1000),
        })
        await self.send(seat, {
            'type': 'time_cards_updated', 'cards_remaining': self.time_cards_remaining[seat],
        })
        return True

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Transition WAITING → DEALING → PLAYER_TURN."""
        await self._deal()

    async def start_sample(self, sample_id: str) -> None:
        """Start one curated board without dealing or writing any account data."""
        setup = SAMPLE_GAMES[sample_id]
        self._cancel_timeout()
        self.state = FSMState.DEALING
        self.dealer = int(setup['dealer'])
        self.wall = build_sample_wall(sample_id, setup)
        self._recent_discards.clear()
        self._delay_count = 0
        self._draw_count = int(setup.get('draw_count', 0))
        self._opening_wait = {}
        self._pending_discard = None
        self._pending_from_seat = 0
        self._claims = {}
        self._claims_received = 0
        self._claim_options = {}
        self._no_claim_next_seat = None
        self._no_claim_quad_draw_seat = None
        self._pending_robbing_quad = False
        self._pending_upgraded_quad = None
        self._called_river_tiles = {}
        self.overtime_active = False
        self.active_seats = set(range(self.num_players))
        self._overtime_result = None
        self.turn_id = 0
        self.window_id = 0

        raw_calls = setup.get('calls', {})
        raw_rivers = setup.get('rivers', {})
        declared_waits = setup.get('declared_waits', {})
        for seat, player in enumerate(self.players):
            player.reset_for_new_hand()
            player.hand = [tile_from_str(tile) for tile in setup['hands'][seat]]
            player.pass_count = int(setup.get('pass_counts', {}).get(seat, 0))
            player.straight_triplet_count = int(setup.get('straight_triplet_counts', {}).get(seat, 0))
            player.declared_waits = [tile_from_str(tile) for tile in declared_waits.get(seat, [])]
            player.has_declared_wait = bool(player.declared_waits)
            for river in raw_rivers.get(seat, []):
                player.river.append(tile_from_str(river['tile']))
                player.river_face_down.append(bool(river.get('face_down')))
            for call in raw_calls.get(seat, []):
                call_type = CallType.STRAIGHT if call['type'] == STRAIGHT_CALL else CallType.QUAD
                player.calls.append(Call(call_type, [tile_from_str(tile) for tile in call['tiles']]))
            if seat != self.dealer:
                self._opening_wait[seat] = bool(waits(player.hand, player.calls))

        await self.broadcast({
            'type': 'game_start', 'dealer': self.dealer, 'wall_count': self.wall.remaining(),
        })
        for player in self.players:
            await self.send(player.seat, {
                'type': 'game_start', 'dealer': self.dealer, 'your_seat': player.seat,
                'your_hand': [tile_to_str(tile) for tile in player.hand],
                'wall_count': self.wall.remaining(),
            })

        await self.broadcast({
            'type': 'sample_state',
            'wall_count': self.wall.remaining(),
            'calls': {
                str(seat): [{**call, 'claimed_tile': call.get('claimed_tile')} for call in calls]
                for seat, calls in raw_calls.items()
            },
            'rivers': {
                str(seat): [None if river.get('face_down') else river['tile'] for river in rivers]
                for seat, rivers in raw_rivers.items()
            },
            'hand_counts': {str(player.seat): len(player.hand) for player in self.players},
            'pass_counts': {str(player.seat): player.pass_count for player in self.players},
            'straight_triplet_counts': {
                str(player.seat): player.straight_triplet_count for player in self.players
            },
            'declared_wait_seats': [player.seat for player in self.players if player.has_declared_wait],
        })

        turn = setup.get('turn', 'normal')
        seat = int(setup.get('turn_seat', self.dealer))
        if turn == 'normal':
            await self._begin_player_turn(seat)
            return

        self.state = FSMState.PLAYER_TURN
        self.current_seat = seat
        player = self.players[seat]
        drawn_tile = player.hand[-1]
        player.has_drawn = True
        player.clear_missed_ron()
        self._turn_flags = WinFlags(self_drawn=True, last_tile=True)
        self._open_turn_clock()
        await self.broadcast({'type': 'tile_drawn', 'seat': seat, 'wall_count': self.wall.remaining(),
                              'hand_count': len(player.hand)})
        await self.send(seat, {
            'type': 'your_turn',
            'drawn': tile_to_str(drawn_tile),
            'your_hand': [tile_to_str(tile) for tile in player.hand],
            'options': self._compute_turn_options(player, drawn_tile),
            'win_score': self._win_preview_score(seat, drawn_tile) if 'tsumo' in self._compute_turn_options(player, drawn_tile) else None,
            'quad_options': self._compute_turn_quad_options(player, drawn_tile),
            'wait_options': self._wait_options(player),
            'tenpai_details': self._tenpai_details(player),
            'redraw_eligible': False,
            'pass_count': player.pass_count,
            'can_discard_face_down': self._can_discard_face_down(player),
            'straight_triplet_count': player.straight_triplet_count,
            'turn_id': self.turn_id,
            'deadline_at_ms': int(self.turn_deadline_at * 1000),
        })

    async def handle_player_action(self, seat: int, action: dict) -> None:
        """Called when a player (human or bot) submits a self-action."""
        if self.state != FSMState.PLAYER_TURN:
            await self.send(seat, {'type': 'error', 'message': 'Not your turn'})
            return
        if seat != self.current_seat:
            await self.send(seat, {'type': 'error', 'message': 'Not your seat'})
            return
        await self._process_turn_action(seat, action)

    async def handle_claim(self, seat: int, claim_action: dict) -> None:
        """Called when a player submits a claim during AWAIT_CLAIMS."""
        if self.state != FSMState.AWAIT_CLAIMS:
            return
        if seat in self.active_seats and seat != self._pending_from_seat and seat not in self._claims:
            claim_action = self._sanitize_claim(seat, claim_action)
            self._claims[seat] = claim_action
            self._claims_received += 1
            if self._claims_received == len(self.active_seats - {self._pending_from_seat}):
                await self._resolve_claims_phase()

    # ------------------------------------------------------------------
    # Deal
    # ------------------------------------------------------------------

    async def _deal(self) -> None:
        self._cancel_timeout()
        self.state = FSMState.DEALING
        self.wall = Wall(seed=self._seed, order=self._wall_order)
        self._recent_discards.clear()
        self._delay_count = 0
        self._draw_count = 0
        self._opening_wait = {}
        self._pending_robbing_quad = False
        self._pending_upgraded_quad = None
        self._called_river_tiles = {}
        self.overtime_active = False
        self.active_seats = set(range(self.num_players))
        self._overtime_result = None

        for p in self.players:
            p.reset_for_new_hand()

        hands = self.wall.deal(self.num_players)
        for i, p in enumerate(self.players):
            p.hand = list(hands[i])
            if i != self.dealer:
                self._opening_wait[i] = bool(waits(p.hand, p.calls))
            if p.is_bot:
                await self._debug_log(f"{p.name} received the opening hand")

        await self.broadcast({
            'type': 'game_start',
            'dealer': self.dealer,
            'wall_count': self.wall.remaining(),
        })
        # Send individual hand info
        for p in self.players:
            await self.send(p.seat, {
                'type': 'game_start',
                'dealer': self.dealer,
                'your_seat': p.seat,
                'your_hand': [tile_to_str(t) for t in p.hand],
                'wall_count': self.wall.remaining(),
            })

        self.current_seat = self.dealer
        await self._begin_player_turn(self.current_seat)

    # ------------------------------------------------------------------
    # Player turn
    # ------------------------------------------------------------------

    async def _begin_player_turn(self, seat: int) -> None:
        if seat not in self.active_seats:
            seat = self._next_active_seat(seat)
        self.state = FSMState.PLAYER_TURN
        tile = self.wall.draw()
        if tile is None:
            await self._exhaustive_draw()
            return

        p = self.players[seat]
        p.draw(tile)
        self._turn_flags = WinFlags(
            self_drawn=True,
            last_tile=(self.wall.remaining() == 0),
            heavenly=(self._draw_count == 0 and seat == self.dealer),
            earthly=(self._draw_count == 1 and seat != self.dealer and not p.calls and not p.river),
            heavenly_wait=(self._draw_count == 1 and seat != self.dealer
                           and self._opening_wait.get(seat, False)
                           and not p.calls and not p.river),
        )
        self._draw_count += 1
        self._open_turn_clock()

        await self.broadcast({
            'type': 'tile_drawn',
            'seat': seat,
            'wall_count': self.wall.remaining(),
            'hand_count': len(p.hand),
        })

        # Compute options for this player
        options = self._compute_turn_options(p, tile)
        quad_options = self._compute_turn_quad_options(p, tile)

        await self.send(seat, {
            'type': 'your_turn',
            'drawn': tile_to_str(tile),
            'your_hand': [tile_to_str(t) for t in p.hand],
            'options': options,
            'win_score': self._win_preview_score(seat, tile) if 'tsumo' in options else None,
            'quad_options': quad_options,
            'wait_options': self._wait_options(p),
            'tenpai_details': self._tenpai_details(p),
            'redraw_eligible': 'redraw' in options,
            'pass_count': p.pass_count,
            'can_discard_face_down': self._can_discard_face_down(p),
            'straight_triplet_count': p.straight_triplet_count,
            'turn_id': self.turn_id,
            'deadline_at_ms': int(self.turn_deadline_at * 1000),
        })

        # Let bot discards remain visible before advancing the turn.
        if p.is_bot:
            bot = p.bot
            view = self._build_view(seat)
            view['options'] = options
            action = bot.decide_turn(view)
            await self._debug_log(f"{p.name} turn options={options} action={action.get('action') or action.get('type')}")
            if (action.get('action') or action.get('type')) == 'discard':
                await asyncio.sleep(_bot_delay())
            await self.handle_player_action(seat, action)

    def _can_discard_face_down(self, p: PlayerState) -> bool:
        if self.wall is None or self.wall.remaining() <= 0:
            return False
        holders = {player.seat for player in self.players
                   if sum(call.call_type in (CallType.QUAD, CallType.CONCEALED_QUAD)
                          for call in player.calls) >= 4}
        if len(holders) >= 2 or (holders and p.seat not in holders):
            return False
        return can_add_pass(p.pass_count, p.straight_triplet_count)

    def _compute_turn_options(self, p: PlayerState, drawn_tile: Tile) -> list[str]:
        options: list[str] = ['discard']

        # Tsumo win
        flags = self._turn_flags
        if can_win_self_drawn(p.hand[:-1], p.calls, drawn_tile, flags) and self._win_meets_threshold(p.seat, drawn_tile):
            options.append('tsumo')

        # Concealed quad declare
        quad_options = self._compute_turn_quad_options(p, drawn_tile)
        if quad_options['concealed'] and not (self._is_overtime_final_turn()):
            options.append(CONCEALED_QUAD_DECLARE)

        # Upgraded quad declare
        if quad_options['upgraded'] and not self._is_overtime_final_turn():
            options.append(UPGRADED_QUAD_DECLARE)

        # Redraw
        all_vis = self._all_visible_tiles()
        if not self._is_overtime_final_turn() and is_redraw_eligible(
            drawn_tile,
            own_river=self._own_visible_discards(p),
            all_visible_tiles=all_vis,
        ):
            options.append('redraw')

        # Declare wait (报听) — only concealed hands
        if not p.has_declared_wait and self._is_concealed(p):
            if self._can_declare_wait(p):
                options.append(DECLARE_WAIT)

        return options

    def _compute_turn_quad_options(self, p: PlayerState, drawn_tile: Tile) -> dict[str, list[str]]:
        concealed = can_concealed_quad_declare(p.hand[:-1], drawn_tile)
        upgraded = can_upgraded_quad_declare(p.hand[:-1], p.calls, drawn_tile) if p.has_drawn else []
        if p.has_declared_wait:
            concealed = [tile for tile in concealed if self._self_quad_keeps_wait(p, tile, False)]
            upgraded = [tile for tile in upgraded if self._self_quad_keeps_wait(p, tile, True)]
        return {
            'concealed': [tile_to_str(tile) for tile in concealed],
            'upgraded': [tile_to_str(tile) for tile in upgraded],
        }

    async def _process_turn_action(self, seat: int, action: dict) -> None:
        p = self.players[seat]
        act = action.get('action') or action.get('type')

        if act == 'discard':
            tile_str = action.get('tile')
            face_down = bool(action.get('face_down', False))
            tile = next((t for t in p.hand if tile_to_str(t) == tile_str), None)
            if tile is None:
                await self.send(seat, {'type': 'error', 'message': f'Tile {tile_str} not in hand'})
                return
            if p.has_declared_wait and not self._discard_keeps_wait(p, tile):
                if p.is_bot:
                    tile = next((candidate for candidate in p.hand
                                 if self._discard_keeps_wait(p, candidate)), None)
                    if tile is not None:
                        await self._do_discard(seat, tile, face_down)
                        return
                await self.send(seat, {'type': 'error', 'message': 'Discard would break declared-wait hand'})
                return
            await self._do_discard(seat, tile, face_down)

        elif act == 'tsumo':
            tile = p.hand[-1]  # last drawn
            flags = self._turn_flags
            if not can_win_self_drawn(p.hand[:-1], p.calls, tile, flags):
                await self.send(seat, {'type': 'error', 'message': 'Invalid tsumo'})
                return
            await self._do_tsumo(seat, tile)

        elif act in (CONCEALED_QUAD_DECLARE, UPGRADED_QUAD_DECLARE):
            if self._is_overtime_final_turn():
                await self.send(seat, {'type': 'error', 'message': 'No quad in the final overtime turn'})
                return
            tile_str = action.get('tile')
            tile = next((t for t in p.hand if tile_to_str(t) == tile_str), None)
            if tile is None:
                await self.send(seat, {'type': 'error', 'message': f'Tile {tile_str} not in hand'})
                return
            if p.has_declared_wait and not self._self_quad_keeps_wait(p, tile, is_added=(act == UPGRADED_QUAD_DECLARE)):
                await self.send(seat, {'type': 'error', 'message': 'Quad would break declared-wait hand'})
                return
            await self._do_self_quad(seat, tile, is_added=(act == UPGRADED_QUAD_DECLARE))

        elif act == 'redraw':
            if self._is_overtime_final_turn():
                await self.send(seat, {'type': 'error', 'message': 'No redraw after the overtime wall is exhausted'})
                return
            tile = p.hand[-1]
            all_vis = self._all_visible_tiles()
            if not is_redraw_eligible(tile, self._own_visible_discards(p), all_vis):
                await self.send(seat, {'type': 'error', 'message': 'Redraw not eligible'})
                return
            await self._do_redraw(seat, tile)

        elif act == DECLARE_WAIT:
            tile_str = action.get('tile')
            tile = next((t for t in p.hand if tile_to_str(t) == tile_str), None)
            # Bots may omit the tile; choose a discard that actually preserves
            # tenpai so the atomic declare+discard cannot strand the hand.
            if tile is None and p.is_bot:
                tile = None
                for candidate in p.hand:
                    hand_after = list(p.hand)
                    hand_after.remove(candidate)
                    if waits(hand_after, p.calls):
                        tile = candidate
                        break
            if tile is None or not self._is_concealed(p):
                await self.send(seat, {'type': 'error', 'message': 'Cannot declare wait'})
                return
            hand_after = list(p.hand)
            hand_after.remove(tile)
            declared_waits = waits(hand_after, p.calls)
            if not declared_waits:
                await self.send(seat, {'type': 'error', 'message': 'Discard must leave a waiting hand'})
                return
            p.has_declared_wait = True
            p.declared_waits = list(declared_waits)
            p.declared_wait_discard = tile
            p.declared_wait_river_index = len(p.river)
            await self.broadcast({'type': 'wait_declared', 'seat': seat,
                                  'waits': [tile_to_str(t) for t in declared_waits],
                                  'tile': tile_to_str(tile),
                                  'river_index': p.declared_wait_river_index})
            await self._do_discard(seat, tile, False)

        else:
            await self.send(seat, {'type': 'error', 'message': f'Unknown action: {act}'})

    # ------------------------------------------------------------------
    # Discard
    # ------------------------------------------------------------------

    async def _do_discard(self, seat: int, tile: Tile, face_down: bool) -> None:
        p = self.players[seat]

        if p.has_declared_wait and not self._discard_keeps_wait(p, tile):
            await self.send(seat, {'type': 'error', 'message': 'Discard would break declared-wait hand'})
            return

        # Validate rang_guo legality
        if face_down:
            if not can_add_pass(p.pass_count, p.straight_triplet_count):
                await self.send(seat, {'type': 'error', 'message': 'Pass/call limit reached'})
                return
            if not self._can_discard_face_down(p):
                await self.send(seat, {'type': 'error', 'message': 'Discard Face Down is not allowed in this position'})
                return

        danger_count = 0
        if face_down and self.achievement_fn:
            opponents = [s for s in self.active_seats if s != seat]
            flags = {s: self._claim_win_flags(s, seat) for s in opponents}
            for s in opponents:
                flags[s].robbing_quad = False
                flags[s].declared_wait = self.players[s].has_declared_wait
            hypothetical = settle_wins(
                winners_data=[(s, tile, 'ron', seat) for s in opponents],
                player_hands={s: self.players[s].hand for s in opponents},
                player_calls={s: self.players[s].calls for s in opponents},
                player_pass_count={s: self.players[s].pass_count for s in opponents},
                player_declared_wait={s: self.players[s].has_declared_wait for s in opponents},
                flags_extra=flags,
            )
            danger_count = sum(self._win_meets_threshold(winner.seat, tile, seat)
                               for winner in hypothetical.winners)

        p.discard(tile, face_down)
        if danger_count >= 2:
            await self.achievement_fn(seat, ['sharp_instinct'] + (['phoenix_escape'] if danger_count == 3 else []))

        await self.broadcast({
            'type': 'discarded',
            'seat': seat,
            'tile': tile_to_str(tile) if not face_down else None,
            'face_down': face_down,
            'pass_count': p.pass_count,
            'straight_triplet_count': p.straight_triplet_count,
            'hand_count': len(p.hand),
        })

        await self._send_tenpai_details()

        if face_down:
            # Face-down discard: no claims, proceed to next player
            self.current_seat = self._next_active_seat(seat)
            await self._begin_player_turn(self.current_seat)
            return

        # Open discard: enter AWAIT_CLAIMS phase
        await self._begin_await_claims(seat, tile)

    # ------------------------------------------------------------------
    # Claims window
    # ------------------------------------------------------------------

    def _claim_delay(self, tile: Tile, redraw: bool) -> float:
        # Only public discards enter history. Use entropy independent of the wall.
        repeated = tile in self._recent_discards
        self._recent_discards.append(tile)
        if (redraw or repeated or self._delay_count >= 5 or not self.wall
                or not self.wall.remaining() or any(len(p.river) < 3 for p in self.players)
                or any(options != ['skip'] for options in self._claim_options.values())):
            return 0
        # About 20 eligible discards per hand in sampled replays.
        if secrets.randbelow(100) >= 10:
            return 0
        self._delay_count += 1
        return (1500 + secrets.randbelow(2501)) / 1000

    async def _begin_await_claims(
        self,
        from_seat: int,
        tile: Tile,
        no_claim_next_seat: int | None = None,
    ) -> None:
        self.state = FSMState.AWAIT_CLAIMS
        self._pending_discard = tile
        self._pending_from_seat = from_seat
        self._pending_robbing_quad = False
        self._claims = {}
        self._claims_received = 0
        self._claim_options = {}
        self._no_claim_next_seat = no_claim_next_seat
        self._no_claim_quad_draw_seat = None
        self._open_claim_clock(5.0)

        # Notify each other player of their options
        bot_claims: list[tuple[int, dict]] = []

        for s in range(self.num_players):
            if s == from_seat or s not in self.active_seats:
                continue
            p = self.players[s]
            flags = self._claim_win_flags(s, from_seat)
            claims = legal_claims(
                hand=p.hand,
                calls=p.calls,
                discard=tile,
                from_seat=from_seat,
                my_seat=s,
                num_players=self.num_players,
                pass_count=p.pass_count,
                straight_triplet_count=p.straight_triplet_count,
                win_flags=flags,
                face_down=False,
                has_declared_wait=p.has_declared_wait,
                downstream_seat=self._next_active_seat(from_seat),
            )
            if p.has_declared_wait and claims['direct_quad_call'] and not self._direct_quad_keeps_wait(p, tile):
                claims['direct_quad_call'] = False

            # Build option list for the client
            options = []
            if claims['win'] and self._win_meets_threshold(s, tile, from_seat):
                options.append('win')
            final_discard = self._last_overtime_discard()
            if not final_discard and claims['triplet_call']:
                options.append(TRIPLET_CALL)
            if not final_discard and claims['direct_quad_call']:
                options.append(DIRECT_QUAD_CALL)
            for straight_call in ([] if final_discard else claims['straight_call']):
                options.append(STRAIGHT_CALL)
                break  # client picks which tiles; signal availability
            options.append('skip')
            self._claim_options[s] = options

            if options == ['skip']:
                self._claims[s] = {'claim': 'skip'}
                self._claims_received += 1
                continue

            await self.send(s, {
                'type': 'claim_window',
                'tile': tile_to_str(tile),
                'from_seat': from_seat,
                'your_options': options,
                'win_score': self._win_preview_score(s, tile, from_seat) if 'win' in options else None,
                'pass_count': p.pass_count,
                'straight_triplet_count': p.straight_triplet_count,
                'deadline_ms': 5000,
                'window_id': self.window_id,
                'deadline_at_ms': int(self.window_deadline_at * 1000),
            })

            if p.is_bot:
                bot = p.bot
                bot_action = bot.decide_claim(self._build_view(s), options)
                await self._debug_log(f"{p.name} claim tile={tile_to_str(tile)} options={options} action={bot_action.get('claim')}")
                bot_claims.append((s, bot_action))

        delay = self._claim_delay(tile, no_claim_next_seat is not None)
        if delay:
            window = self.window_id
            await asyncio.sleep(delay)
            if self.state != FSMState.AWAIT_CLAIMS or self.window_id != window:
                return

        # Bots respond immediately
        for s, action in bot_claims:
            await self.handle_claim(s, action)

        if self.state == FSMState.AWAIT_CLAIMS and self._claims_received == len(self.active_seats - {from_seat}):
            await self._resolve_claims_phase()

        # If all non-discarder seats are bots, claims may already be resolved
        # (handled inside handle_claim). If there's a human player still
        # waiting, we wait for their claim or the timeout.

    async def _resolve_claims_phase(self) -> None:
        # Record only opportunities that were actually legal and offered.
        # This also covers timeouts and choosing a meld instead of a win.
        for seat, options in self._claim_options.items():
            if 'win' in options and self._claims.get(seat, {}).get('claim') != 'win':
                self._record_missed_ron(seat)
        await self.broadcast({'type': 'claim_resolved', 'window_id': self.window_id})
        self._cancel_timeout()
        from_seat = self._pending_from_seat
        tile = self._pending_discard
        resolution = resolve_claims(tile, from_seat, self._claims, self.num_players, sorted(self.active_seats))

        if resolution.winners:
            await self._do_ron(resolution.winners, tile, from_seat)
            return

        if resolution.call_seat is not None:
            await self._do_call(resolution.call_seat, resolution.call_action, tile, from_seat)
            return

        # No claims: normal discard passes to next seat; redraw returns to discarder.
        await self._continue_after_no_claim()

    # ------------------------------------------------------------------
    # Win
    # ------------------------------------------------------------------

    async def _do_tsumo(self, seat: int, tile: Tile) -> None:
        p = self.players[seat]
        flags = copy(self._turn_flags)
        flags.declared_wait = p.has_declared_wait
        result = settle_wins(
            winners_data=[(seat, tile, 'tsumo', -1)],
            player_hands={s: self.players[s].hand[:-1] for s in range(self.num_players)},
            player_calls={s: self.players[s].calls for s in range(self.num_players)},
            player_pass_count={s: self.players[s].pass_count for s in range(self.num_players)},
            player_declared_wait={s: self.players[s].has_declared_wait for s in range(self.num_players)},
            flags_extra={seat: flags},
            payment_multiplier=2 if self.overtime_active else 3,
            active_seats=sorted(self.active_seats),
        )
        if not result.winners:
            await self.send(seat, {'type': 'error', 'message': 'Threshold not met'})
            return
        await self._finish_or_start_overtime(result)

    async def _do_ron(self, winner_seats: list[int], tile: Tile, from_seat: int) -> None:
        winners_data = []
        for ws in winner_seats:
            winners_data.append((ws, tile, 'ron', from_seat))

        all_flags = {}
        for ws in winner_seats:
            p = self.players[ws]
            flags = self._claim_win_flags(ws, from_seat)
            flags.declared_wait = p.has_declared_wait
            all_flags[ws] = flags

        result = settle_wins(
            winners_data=winners_data,
            player_hands={s: self.players[s].hand for s in range(self.num_players)},
            player_calls={s: self.players[s].calls for s in range(self.num_players)},
            player_pass_count={s: self.players[s].pass_count for s in range(self.num_players)},
            player_declared_wait={s: self.players[s].has_declared_wait for s in range(self.num_players)},
            flags_extra=all_flags,
            payment_multiplier=2 if self.overtime_active else 3,
            active_seats=sorted(self.active_seats),
        )
        if not result.winners:
            # All claims failed threshold; no claim succeeds
            await self._continue_after_no_claim()
            return
        if self._pending_robbing_quad and self._pending_upgraded_quad is not None:
            p = self.players[from_seat]
            if tile in p.hand:
                p.hand.remove(tile)
            await self.broadcast({'type': 'quad_robbed', 'seat': from_seat, 'tile': tile_to_str(tile)})
            self._pending_upgraded_quad = None
            self._no_claim_quad_draw_seat = None
        await self._finish_or_start_overtime(result)

    async def _finish_or_start_overtime(self, result) -> None:
        """Hold the first low win for overtime, or finish the hand once."""
        if self.overtime_active:
            pending = self._overtime_result
            if pending is None:
                raise RuntimeError('Overtime is active without its opening result')
            pending.winners.extend(result.winners)
            for seat, payment in result.payments.items():
                pending.payments[seat] = pending.payments.get(seat, 0) + payment
            pending.is_exhaustive = result.is_exhaustive
            pending.draw_payments = result.draw_payments
            await self._end_hand(pending)
            return

        if (self.overtime_enabled and self.wall is not None and len(result.winners) == 1
                and result.winners[0].final_score < 1000 and self.wall.remaining() > 0):
            winner = result.winners[0]
            remaining = self.wall.start_overtime(10)
            if remaining > 0:
                self._overtime_result = result
                self.overtime_active = True
                self.active_seats.discard(winner.seat)
                winning_tile = winner.scoring.explanation.winning_tile
                await self.broadcast({
                    'type': 'overtime_started',
                    'winner': {
                        'seat': winner.seat,
                        'tile': tile_to_str(winning_tile),
                        'score': winner.final_score,
                    },
                    'wall_count': remaining,
                    'active_seats': sorted(self.active_seats),
                    'spectator_seats': [winner.seat],
                })
                self.current_seat = self._next_active_seat(winner.seat)
                self._pending_robbing_quad = False
                self._pending_upgraded_quad = None
                self._pending_discard = None
                await self._begin_player_turn(self.current_seat)
                return

        await self._end_hand(result)

    # ------------------------------------------------------------------
    # Calls (straight/triplet/direct quad)
    # ------------------------------------------------------------------

    async def _do_call(self, seat: int, action: dict, tile: Tile, from_seat: int) -> None:
        p = self.players[seat]
        claim = action.get('claim')
        claimed_index = len(self.players[from_seat].river) - 1

        if claim == TRIPLET_CALL:
            if not can_add_straight_triplet_call(p.pass_count, p.straight_triplet_count):
                await self.send(seat, {'type': 'error', 'message': 'Pass/call limit reached'})
                return
            p.hand.remove(tile)
            p.hand.remove(tile)
            call = Call(CallType.TRIPLET, [tile, tile, tile])
            p.add_call(call, is_straight_or_triplet=True)
            self._called_river_tiles.setdefault(from_seat, []).append(claimed_index)
            await self.broadcast({
                'type': 'call_made', 'seat': seat, 'call': TRIPLET_CALL,
                'tiles': [tile_to_str(tile)] * 3, 'from_seat': from_seat,
                'pass_count': p.pass_count, 'straight_triplet_count': p.straight_triplet_count,
                'hand_count': len(p.hand),
            })

        elif claim == DIRECT_QUAD_CALL:
            if p.has_declared_wait and not self._direct_quad_keeps_wait(p, tile):
                await self.send(seat, {'type': 'error', 'message': 'Quad would break declared-wait hand'})
                return
            for _ in range(3):
                p.hand.remove(tile)
            call = Call(CallType.QUAD, [tile] * 4)
            p.add_call(call, is_straight_or_triplet=False)
            self._called_river_tiles.setdefault(from_seat, []).append(claimed_index)
            await self.broadcast({
                'type': 'call_made', 'seat': seat, 'call': DIRECT_QUAD_CALL,
                'tiles': [tile_to_str(tile)] * 4, 'from_seat': from_seat,
                'pass_count': p.pass_count, 'straight_triplet_count': p.straight_triplet_count,
                'hand_count': len(p.hand),
            })
            await self._begin_quad_draw(seat)
            return

        elif claim == STRAIGHT_CALL:
            if not can_add_straight_triplet_call(p.pass_count, p.straight_triplet_count):
                await self.send(seat, {'type': 'error', 'message': 'Pass/call limit reached'})
                return
            # Find the specific straight call
            options = can_straight_call(p.hand, tile, p.pass_count, p.straight_triplet_count)
            if not options:
                await self.send(seat, {'type': 'error', 'message': 'Invalid straight call'})
                return
            chosen_tiles = [t for t in action.get('tiles', []) if isinstance(t, str)]
            remaining_hand = list(p.hand)
            straight_hand_tiles: list[Tile] = []
            for chosen in chosen_tiles:
                matching = next((hand_tile for hand_tile in remaining_hand if tile_to_str(hand_tile) == chosen), None)
                if matching is None:
                    straight_hand_tiles = []
                    break
                straight_hand_tiles.append(matching)
                remaining_hand.remove(matching)
            legal_hand_sets = {
                tuple(sorted(tile_to_str(hand_tile) for hand_tile in straight_call.tiles if hand_tile != tile))
                for straight_call in options
            }
            if len(straight_hand_tiles) != 2 or tuple(sorted(chosen_tiles)) not in legal_hand_sets:
                # Bots omit the two tiles; choose the first legal combination.
                straight_hand_tiles = [hand_tile for hand_tile in options[0].tiles if hand_tile != tile]
            for t in straight_hand_tiles[:2]:
                p.hand.remove(t)
            straight_tiles_full = sorted([tile] + straight_hand_tiles[:2])
            call = Call(CallType.STRAIGHT, straight_tiles_full)
            p.add_call(call, is_straight_or_triplet=True)
            self._called_river_tiles.setdefault(from_seat, []).append(claimed_index)
            await self.broadcast({
                'type': 'call_made', 'seat': seat, 'call': STRAIGHT_CALL,
                'tiles': [tile_to_str(t) for t in straight_tiles_full], 'from_seat': from_seat,
                'pass_count': p.pass_count, 'straight_triplet_count': p.straight_triplet_count,
                'hand_count': len(p.hand),
            })

        # After triplet/straight call: player must discard
        self.current_seat = seat
        self.state = FSMState.PLAYER_TURN
        self._open_turn_clock()
        options = ['discard']

        await self.send(seat, {
            'type': 'your_turn',
            'drawn': None,
            'your_hand': [tile_to_str(t) for t in p.hand],
            'options': options,
            'wait_options': self._wait_options(p),
            'tenpai_details': self._tenpai_details(p),
            'redraw_eligible': False,
            'pass_count': p.pass_count,
            'can_discard_face_down': self._can_discard_face_down(p),
            'straight_triplet_count': p.straight_triplet_count,
            'turn_id': self.turn_id,
            'deadline_at_ms': int(self.turn_deadline_at * 1000),
        })

        if p.is_bot:
            bot = p.bot
            view = self._build_view(seat)
            view['options'] = options
            discard_action = bot.decide_turn(view)
            await self._debug_log(f"{p.name} after-call options={options} action={discard_action.get('action') or discard_action.get('type')}")
            if (discard_action.get('action') or discard_action.get('type')) == 'discard':
                await asyncio.sleep(_bot_delay())
            await self.handle_player_action(seat, discard_action)

    # ------------------------------------------------------------------
    # Self quad declare
    # ------------------------------------------------------------------

    async def _do_self_quad(self, seat: int, tile: Tile, is_added: bool) -> None:
        p = self.players[seat]

        if is_added:
            if not p.has_drawn:
                await self.send(seat, {'type': 'error', 'message': 'Added quad requires a draw; not allowed after chi or pong'})
                return
            if tile not in can_upgraded_quad_declare(p.hand[:-1], p.calls, p.hand[-1]):
                await self.send(seat, {'type': 'error', 'message': 'Invalid added quad'})
                return
            self._pending_upgraded_quad = (seat, tile)
            await self._begin_quad_rob_window(seat, tile)
            return

        for _ in range(4):
            p.hand.remove(tile)
        p.calls.append(Call(CallType.CONCEALED_QUAD, [tile] * 4))

        await self.broadcast({
            'type': 'call_made', 'seat': seat,
            'call': CONCEALED_QUAD_DECLARE,
            'tiles': [tile_to_str(tile)] * 4, 'from_seat': seat,
            'pass_count': p.pass_count, 'straight_triplet_count': p.straight_triplet_count,
            'hand_count': len(p.hand),
        })

        await self._begin_quad_draw(seat)

    async def _begin_quad_rob_window(self, quad_seat: int, tile: Tile) -> None:
        """Allow others to rob an upgraded quad declare (搶槓 win)."""
        self.state = FSMState.AWAIT_CLAIMS
        self._pending_discard = tile
        self._pending_from_seat = quad_seat
        self._pending_robbing_quad = True
        self._claims = {}
        self._claims_received = 0
        self._claim_options = {}
        self._no_claim_next_seat = None
        self._no_claim_quad_draw_seat = quad_seat
        self._open_claim_clock(5.0)

        bot_claims = []
        for s in range(self.num_players):
            if s == quad_seat or s not in self.active_seats:
                continue
            p = self.players[s]
            flags = WinFlags(robbing_quad=True, last_tile=self._is_overtime_final_turn())
            can_win = (can_win_on_discard(p.hand, p.calls, tile, flags)
                       and self._win_meets_threshold(s, tile, quad_seat))
            options = ['win', 'skip'] if can_win else ['skip']

            await self.send(s, {
                'type': 'claim_window',
                'tile': tile_to_str(tile),
                'from_seat': quad_seat,
                'your_options': options,
                'win_score': self._win_preview_score(s, tile, quad_seat) if 'win' in options else None,
                'deadline_ms': 5000,
                'window_id': self.window_id,
                'deadline_at_ms': int(self.window_deadline_at * 1000),
            })
            self._claim_options[s] = options

            if p.is_bot:
                bot = p.bot
                bot_action = bot.decide_claim(self._build_view(s), options)
                await self._debug_log(f"{p.name} rob-quad tile={tile_to_str(tile)} options={options} action={bot_action.get('claim')}")
                bot_claims.append((s, bot_action))

        for s, action in bot_claims:
            await self.handle_claim(s, action)

        if self.state == FSMState.AWAIT_CLAIMS and self._claims_received == len(self.active_seats - {quad_seat}):
            await self._resolve_claims_phase()

        # If nobody robs: proceed to quad supplement draw
        # (handled in _resolve_claims_phase if all skip or via timeout)

    async def _begin_quad_draw(self, seat: int) -> None:
        """Draw supplement tile from dead wall after a quad."""
        self.state = FSMState.KONG_DRAW
        tile = self.wall.draw_supplement()
        if tile is None:
            await self._exhaustive_draw()
            return

        p = self.players[seat]
        p.draw(tile)

        await self.broadcast({
            'type': 'tile_drawn', 'seat': seat, 'wall_count': self.wall.remaining(),
            'hand_count': len(p.hand),
        })

        # Check win after quad supplement (嶺上開花)
        self._turn_flags = WinFlags(self_drawn=True, after_quad=True, opening_quad=not p.river,
                                    last_tile=(self.wall.remaining() == 0))
        options = [option for option in self._compute_turn_options(p, tile)
                   if option in ('discard', 'tsumo', CONCEALED_QUAD_DECLARE, UPGRADED_QUAD_DECLARE)]

        self.state = FSMState.PLAYER_TURN
        self.current_seat = seat
        self._open_turn_clock()

        await self.send(seat, {
            'type': 'your_turn',
            'drawn': tile_to_str(tile),
            'your_hand': [tile_to_str(t) for t in p.hand],
            'options': options,
            'quad_options': self._compute_turn_quad_options(p, tile),
            'win_score': self._win_preview_score(seat, tile) if 'tsumo' in options else None,
            'wait_options': self._wait_options(p),
            'tenpai_details': self._tenpai_details(p),
            'redraw_eligible': False,
            'pass_count': p.pass_count,
            'can_discard_face_down': self._can_discard_face_down(p),
            'straight_triplet_count': p.straight_triplet_count,
            'turn_id': self.turn_id,
            'deadline_at_ms': int(self.turn_deadline_at * 1000),
        })

        await self._send_tenpai_details()

        if p.is_bot:
            bot = p.bot
            view = self._build_view(seat)
            view['options'] = options
            action = bot.decide_turn(view)
            await self._debug_log(f"{p.name} quad-draw options={options} action={action.get('action') or action.get('type')}")
            if (action.get('action') or action.get('type')) == 'discard':
                await asyncio.sleep(_bot_delay())
            await self.handle_player_action(seat, action)

    # ------------------------------------------------------------------
    # Redraw
    # ------------------------------------------------------------------

    async def _do_redraw(self, seat: int, tile: Tile) -> None:
        p = self.players[seat]
        p.discard(tile, face_down=False)

        await self.broadcast({
            'type': 'discarded',
            'seat': seat,
            'tile': tile_to_str(tile),
            'face_down': False,
            'pass_count': p.pass_count,
            'straight_triplet_count': p.straight_triplet_count,
            'hand_count': len(p.hand),
        })
        await self.broadcast({'type': 'redraw', 'seat': seat})
        await self._begin_await_claims(seat, tile, no_claim_next_seat=seat)

    # ------------------------------------------------------------------
    # End states
    # ------------------------------------------------------------------

    async def _end_hand(self, result) -> None:
        self._cancel_timeout()
        self.state = FSMState.HAND_END

        winners_payload = []
        for w in result.winners:
            notes = w.scoring.explanation.additional_notes
            fans_payload = [
                {'id': af.fan.id, 'name': af.fan.name_c or af.fan.name_e,
                 'name_e': af.fan.name_e, 'value': af.score,
                 'base_value': af.fan.value, 'level': fan_level(af.fan.value)}
                for af in w.scoring.achieved_fans
            ]
            winners_payload.append({
                'seat': w.seat,
                'win_type': w.win_type,
                'from_seat': w.from_seat,
                'payment_multiplier': w.payment_multiplier,
                'overtime': w.payment_multiplier == 2,
                'active_seats': list(w.active_seats or range(self.num_players)),
                'winning_tile': tile_to_str(w.scoring.explanation.winning_tile),
                'special_win_tags': [
                    tag for marker, tag in (('+AQ', 'after_quad'), ('+RQ', 'robbing_quad'), ('+LT', 'last_tile'))
                    if marker in notes
                ],
                'payouts': ([{'seat': w.from_seat, 'amount': w.final_score * w.payment_multiplier}]
                            if w.win_type == 'ron' else [
                                {'seat': other, 'amount': w.final_score}
                                for other in (w.active_seats or range(self.num_players))
                                if other != w.seat
                            ]),
                'hand': [tile_to_str(t) for t in self.players[w.seat].hand]
                        + ([tile_to_str(w.scoring.explanation.winning_tile)] if w.win_type == 'ron' else []),
                'calls': [str(c) for c in self.players[w.seat].calls],
                'fans': fans_payload,
                'raw_score': w.scoring.total_score,
                'final_score': w.final_score,
                'mangan': w.scoring.is_excellence or sum(af.fan.value for af in w.scoring.achieved_fans) >= MANGAN,
                'cumulative_mangan': not w.scoring.is_excellence and sum(
                    af.fan.value for af in w.scoring.achieved_fans) >= MANGAN,
            })

        for p in self.players:
            p.score += result.payments.get(p.seat, 0)

        payload = {
            'type': 'hand_result',
            'winners': winners_payload,
            'payments': {str(k): v for k, v in result.payments.items()},
            'scores': {str(p.seat): p.score for p in self.players},
            'overtime': self.overtime_active,
            'is_exhaustive': result.is_exhaustive,
        }
        if result.draw_payments is not None:
            payload['draw_payments'] = {str(k): v for k, v in result.draw_payments.items()}
            payload['tenpai_seats'] = result.tenpai_seats or []
        await self.broadcast(payload)

        self.state = FSMState.MATCH_END
        if self.hand_complete_fn:
            await self.hand_complete_fn({key: value for key, value in payload.items()
                                         if key != 'scores'})

    async def _exhaustive_draw(self) -> None:
        self._cancel_timeout()
        self.state = FSMState.EXHAUSTIVE_DRAW

        result = settle_exhaustive_draw(
            player_pass_count={s: self.players[s].pass_count for s in range(self.num_players)},
            player_straight_triplet_count={s: self.players[s].straight_triplet_count for s in range(self.num_players)},
            player_hands={s: self.players[s].hand for s in range(self.num_players)},
            player_calls={s: self.players[s].calls for s in range(self.num_players)},
            active_seats=sorted(self.active_seats),
            scale_penalty_two_thirds=self.overtime_active,
        )

        from scoring.api import waits as _waits
        tenpai = [s for s in sorted(self.active_seats)
                  if _waits(self.players[s].hand, self.players[s].calls)]

        if self.overtime_active:
            pending = self._overtime_result
            if pending is None:
                raise RuntimeError('Overtime is active without its opening result')
            pending.draw_payments = result.payments
            pending.is_exhaustive = True
            pending.tenpai_seats = tenpai
            for seat, payment in result.payments.items():
                pending.payments[seat] = pending.payments.get(seat, 0) + payment
            await self._end_hand(pending)
            return

        for p in self.players:
            p.score += result.payments.get(p.seat, 0)

        await self.broadcast({
            'type': 'draw_result',
            'tenpai_seats': tenpai,
            'payments': {str(k): v for k, v in result.payments.items()},
            'scores': {str(p.seat): p.score for p in self.players},
            'hands': {str(p.seat): [tile_to_str(t) for t in p.hand] for p in self.players},
            'calls': {str(p.seat): [str(c) for c in p.calls] for p in self.players},
        })
        self.state = FSMState.MATCH_END
        if self.hand_complete_fn:
            await self.hand_complete_fn({'type': 'draw_result', 'tenpai_seats': tenpai,
                                         'payments': {str(k): v for k, v in result.payments.items()}})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _is_concealed(self, p: PlayerState) -> bool:
        return not any(
            c.call_type in (CallType.STRAIGHT, CallType.TRIPLET, CallType.QUAD)
            for c in p.calls
        )

    def _win_preview_score(self, seat: int, tile: Tile, from_seat: int | None = None) -> int | None:
        """Actual hand score, including bonuses, before payment multipliers."""
        p = self.players[seat]
        flags = copy(self._turn_flags) if from_seat is None else self._claim_win_flags(seat, from_seat)
        flags.declared_wait = p.has_declared_wait
        hand = p.hand[:-1] if from_seat is None else p.hand
        scored = score_hand(hand, p.calls, tile, flags)
        return scored.total_score if scored is not None else None

    def _win_meets_threshold(self, seat: int, tile: Tile, from_seat: int | None = None) -> bool:
        """Whether a win clears the threshold and applicable ron restrictions.

        The claim/turn option lists are computed from hand shape alone.  If a
        below-threshold win is offered, the client's auto-win preference can
        claim it, close the window, and thereby discard a legal pon/kong
        choice before settlement rejects the win.
        """
        p = self.players[seat]
        flags = copy(self._turn_flags) if from_seat is None else self._claim_win_flags(seat, from_seat)
        flags.declared_wait = p.has_declared_wait
        hand = p.hand[:-1] if from_seat is None else p.hand
        scored = score_hand(hand, p.calls, tile, flags)
        if scored is None:
            return False
        if not meets_threshold(scored, p.pass_count, self._is_concealed(p), p.has_declared_wait):
            return False
        if from_seat is None:
            return True
        basic = score_hand(hand, p.calls, tile, WinFlags()) if p.missed_ron_score is not None else scored
        return basic is not None and self._ron_allowed(p, tile, basic)

    def _ron_allowed(self, p: PlayerState, tile: Tile, scored: ScoringResult) -> bool:
        """The full score qualifies the hand. Only the hand itself can beat a missed ron."""
        if tile in p.missed_ron_tiles:
            return False
        if p.missed_ron_score is not None and scored.total_score <= p.missed_ron_score:
            return False
        if (check_121_all_waits_thirteen_orphans(scored.explanation)
                and any(discard.is_terminal_or_honor() for discard in p.river)):
            return False
        return tile not in p.river or any(af.fan.id == 101 for af in scored.achieved_fans)

    def _record_missed_ron(self, seat: int) -> None:
        tile = self._pending_discard
        if tile is None or not self._win_meets_threshold(seat, tile, self._pending_from_seat):
            return
        p = self.players[seat]
        basic = score_hand(p.hand, p.calls, tile, WinFlags())
        if basic is not None:
            p.missed_ron_score = basic.total_score
            p.missed_ron_tiles.add(tile)

    def _claim_win_flags(self, seat: int, from_seat: int) -> WinFlags:
        """Flags applicable to a discard win, including first/final turns."""
        first_discard = self._draw_count == 1 and from_seat == self.dealer
        return WinFlags(
            last_tile=(self.wall.remaining() == 0) if self.wall else False,
            robbing_quad=self._pending_robbing_quad,
            heavenly_wait=(first_discard and seat != self.dealer
                           and self._opening_wait.get(seat, False)),
        )

    def _is_overtime_final_turn(self) -> bool:
        return bool(self.overtime_active and self.wall is not None and self.wall.remaining() == 0)

    def _last_overtime_discard(self) -> bool:
        return self._is_overtime_final_turn() and self._pending_discard is not None

    def _can_declare_wait(self, p: PlayerState) -> bool:
        if not self._is_concealed(p):
            return False
        for tile in set(p.hand):
            hand = list(p.hand)
            hand.remove(tile)
            if waits(hand, p.calls):
                return True
        return False

    def _discard_keeps_wait(self, p: PlayerState, tile: Tile) -> bool:
        if not p.has_declared_wait or tile not in p.hand:
            return True
        hand = list(p.hand)
        hand.remove(tile)
        return set(waits(hand, p.calls)) == set(p.declared_waits)

    def _self_quad_keeps_wait(self, p: PlayerState, tile: Tile, is_added: bool) -> bool:
        hand = list(p.hand)
        calls = list(p.calls)
        if is_added:
            if tile not in hand:
                return False
            hand.remove(tile)
            for i, call in enumerate(calls):
                if call.call_type == CallType.TRIPLET and call.tiles[0] == tile:
                    calls[i] = Call(CallType.QUAD, [tile] * 4)
                    result = waits(hand, calls)
                    return set(result) == set(p.declared_waits) if p.has_declared_wait else bool(result)
            return False

        if hand.count(tile) < 4:
            return False
        for _ in range(4):
            hand.remove(tile)
        result = waits(hand, calls + [Call(CallType.CONCEALED_QUAD, [tile] * 4)])
        return set(result) == set(p.declared_waits) if p.has_declared_wait else bool(result)

    def _direct_quad_keeps_wait(self, p: PlayerState, tile: Tile) -> bool:
        hand = list(p.hand)
        if hand.count(tile) < 3:
            return False
        for _ in range(3):
            hand.remove(tile)
        result = waits(hand, p.calls + [Call(CallType.QUAD, [tile] * 4)])
        return set(result) == set(p.declared_waits) if p.has_declared_wait else bool(result)

    def _own_visible_discards(self, p: PlayerState) -> list[Tile]:
        """Face-up discards still in the river; a claimed discard is no longer there."""
        called = set(self._called_river_tiles.get(p.seat, []))
        return [t for i, (t, fd) in enumerate(zip(p.river, p.river_face_down))
                if not fd and i not in called]

    def _all_visible_tiles(self) -> list[Tile]:
        visible = []
        for p in self.players:
            visible.extend(self._own_visible_discards(p))
            for call in p.calls:
                if call.call_type != CallType.CONCEALED_QUAD:
                    visible.extend(call.tiles)
        return visible

    def _wait_options(self, p: PlayerState) -> list[dict]:
        """Return discard-to-wait choices with remaining counts and wait details."""
        if p.has_declared_wait:
            return []

        result = []
        for discard in dict.fromkeys(p.hand):
            hand_after = list(p.hand)
            hand_after.remove(discard)
            waiting = waits(hand_after, p.calls)
            if not waiting:
                continue
            # Show the same wait-by-wait payout information that the player
            # would see after actually declaring, so the discard can be chosen
            # with the scores in view.
            hypothetical = copy(p)
            hypothetical.hand = hand_after
            hypothetical.river = [*p.river, discard]
            hypothetical.river_face_down = [*p.river_face_down, False]
            hypothetical.has_declared_wait = self._is_concealed(p)
            details = self._tenpai_details(hypothetical)
            result.append({
                'discard': tile_to_str(discard),
                'waits': [tile_to_str(tile) for tile in waiting],
                'outs': sum(row['remaining'] for row in details['waits']) if details else 0,
                'details': details,
            })
        return result

    def _visible_tiles_for(self, p: PlayerState) -> list[Tile]:
        """Tiles this player can account for when counting remaining copies."""
        visible = self._own_visible_discards(p) + list(p.hand)
        for call in p.calls:
            visible.extend(call.tiles)
        for other in self.players:
            if other is p:
                continue
            visible.extend(self._own_visible_discards(other))
            for call in other.calls:
                if call.call_type != CallType.CONCEALED_QUAD:
                    visible.extend(call.tiles)
        return visible

    def _shot_value(self, p: PlayerState, tile: Tile, self_drawn: bool,
                    concealed: bool, hand: list[Tile] | None = None) -> tuple[int, bool]:
        flags = WinFlags(self_drawn=self_drawn, declared_wait=p.has_declared_wait)
        scored = score_hand(hand if hand is not None else p.hand, p.calls, tile, flags)
        if scored is None:
            return 0, False
        if not self_drawn and p.has_declared_wait and p.missed_ron_score is not None:
            basic = score_hand(hand if hand is not None else p.hand, p.calls, tile, WinFlags())
        else:
            basic = scored
        return scored.total_score, (meets_threshold(
            scored, p.pass_count, concealed, p.has_declared_wait)
            and (self_drawn or (basic is not None and self._ron_allowed(p, tile, basic))))

    def _tenpai_details(self, p: PlayerState) -> dict | None:
        """Wait-by-wait payout/threshold details for the current concealed hand."""
        # During a turn the extra tile can be the tile just drawn.  Tenpai
        # information is about the 13/10/... tiles already held, so exclude
        # that trailing tile when evaluating the waiting hand.
        hand = p.hand
        if len(hand) % 3 == 2:
            hand = hand[:-1]
        if len(hand) % 3 != 1:
            return None
        waiting = waits(hand, p.calls)
        if not waiting:
            return None
        visible = self._visible_tiles_for(p)
        concealed = self._is_concealed(p)
        threshold = 500 if concealed else [150, 300, 500][min(p.pass_count, 2)]
        rows = []
        for tile in waiting:
            ron, ron_ok = self._shot_value(p, tile, False, concealed, hand)
            tsumo, tsumo_ok = self._shot_value(p, tile, True, concealed, hand)
            rows.append({
                'tile': tile_to_str(tile),
                'remaining': max(0, 4 - visible.count(tile)),
                'ron': ron,
                'tsumo': tsumo,
                'ron_ok': ron_ok,
                'tsumo_ok': tsumo_ok,
                'tsumo_waived': bool(concealed and tsumo_ok and tsumo < threshold),
            })
        return {
            'pass_count': p.pass_count,
            'declared_wait': p.has_declared_wait,
            'concealed': concealed,
            'threshold': threshold,
            'waits': rows,
        }

    async def _send_tenpai_details(self) -> None:
        for seat in sorted(self.active_seats):
            player = self.players[seat]
            if player.is_bot:
                continue
            await self.send(seat, {'type': 'tenpai_details', 'tenpai': self._tenpai_details(player)})

    def _build_view(self, seat: int) -> dict:
        """Build the view dict that bots and the personal state use."""
        p = self.players[seat]
        others = []
        for s in range(self.num_players):
            if s == seat:
                continue
            op = self.players[s]
            others.append({
                'seat': s, 'name': op.name, 'is_bot': op.is_bot,
                'hand_count': len(op.hand),
                'calls': [str(c) for c in op.calls],
                'river': [tile_to_str(t) if not fd else None
                          for t, fd in zip(op.river, op.river_face_down)],
                'pass_count': op.pass_count,
                'straight_triplet_count': op.straight_triplet_count,
                'has_declared_wait': op.has_declared_wait,
            })
        return {
            'seat': seat,
            'can_discard_face_down': self._can_discard_face_down(p),
            'hand': [tile_to_str(t) for t in p.hand],
            'calls': [str(c) for c in p.calls],
            'river': [tile_to_str(t) if not fd else None
                      for t, fd in zip(p.river, p.river_face_down)],
            'others': others,
            'wall_count': self.wall.remaining() if self.wall else 0,
            'current_seat': self.current_seat,
            'turn_id': self.turn_id,
            'turn_deadline_at_ms': int(self.turn_deadline_at * 1000) if self.turn_deadline_at else None,
            'window_id': self.window_id,
            'window_deadline_at_ms': int(self.window_deadline_at * 1000) if self.window_deadline_at else None,
        }

    def snapshot(self, seat: int) -> dict:
        """Complete reconnect view without revealing opponents' concealed hands."""
        view = self._build_view(seat)
        p = self.players[seat]
        quad_options = {'concealed': [], 'upgraded': []}
        if self.state == FSMState.PLAYER_TURN and seat == self.current_seat and p.hand:
            legal_options = self._compute_turn_options(p, p.hand[-1]) if p.has_drawn else ['discard']
            if p.has_drawn:
                quad_options = self._compute_turn_quad_options(p, p.hand[-1])
        elif self.state == FSMState.AWAIT_CLAIMS and seat in self._claim_options and seat not in self._claims:
            legal_options = self._claim_options[seat]
        else:
            legal_options = []
        players = []
        for op in self.players:
            players.append({
                'seat': op.seat,
                'name': op.name,
                'is_bot': op.is_bot,
                'score': op.score,
                'hand_count': len(op.hand),
                'calls': [str(c) for c in op.calls],
                'river': [tile_to_str(t) if not fd else None
                          for t, fd in zip(op.river, op.river_face_down)],
                'pass_count': op.pass_count,
                'straight_triplet_count': op.straight_triplet_count,
                'has_declared_wait': op.has_declared_wait,
            })
        return {
            'state': self.state.name,
            'dealer': self.dealer,
            'current_seat': self.current_seat,
            'wall': self.wall.snapshot() if self.wall else None,
            'overtime_active': self.overtime_active,
            'active_seats': sorted(self.active_seats),
            'spectator_seats': sorted(set(range(self.num_players)) - self.active_seats),
            'overtime_summary': ({
                'winner': self._overtime_result.winners[0].seat,
                'tile': tile_to_str(self._overtime_result.winners[0].scoring.explanation.winning_tile),
                'score': self._overtime_result.winners[0].final_score,
            } if self._overtime_result else None),
            'players': players,
            'scores': {str(op.seat): op.score for op in self.players},
            'rivers': {str(op.seat): [tile_to_str(t) if not fd else None
                                      for t, fd in zip(op.river, op.river_face_down)]
                       for op in self.players},
            'calls': {str(op.seat): [str(c) for c in op.calls] for op in self.players},
            'called_river_tiles': {str(seat): indexes for seat, indexes in self._called_river_tiles.items()},
            'your_seat': seat,
            'can_discard_face_down': view['can_discard_face_down'],
            'your_hand': [tile_to_str(t) for t in p.hand],
            'your_calls': view['calls'],
            'your_river': view['river'],
            'pass_count': p.pass_count,
            'straight_triplet_count': p.straight_triplet_count,
            'has_declared_wait': p.has_declared_wait,
            'legal_options': legal_options,
            'win_score': (self._win_preview_score(seat, self._pending_discard, self._pending_from_seat)
                          if 'win' in legal_options and self._pending_discard is not None
                          else self._win_preview_score(seat, p.hand[-1])
                          if 'tsumo' in legal_options and p.hand else None),
            'quad_options': quad_options,
            'drawn_tile': tile_to_str(p.hand[-1]) if self.state == FSMState.PLAYER_TURN and seat == self.current_seat and p.hand and p.has_drawn else None,
            'claim_tile': tile_to_str(self._pending_discard) if self._pending_discard else None,
            'claim_from_seat': self._pending_from_seat if self.state == FSMState.AWAIT_CLAIMS else None,
            'turn_id': self.turn_id,
            'turn_deadline_at_ms': view['turn_deadline_at_ms'],
            'window_id': self.window_id,
            'window_deadline_at_ms': view['window_deadline_at_ms'],
            'time_cards_remaining': self.time_cards_remaining[seat],
            'waits': [tile_to_str(t) for t in p.declared_waits],
            'wait_options': self._wait_options(p) if self.state == FSMState.PLAYER_TURN and seat == self.current_seat else [],
            'tenpai_details': self._tenpai_details(p),
            'declared_wait_discards': {
                str(op.seat): {'tile': tile_to_str(op.declared_wait_discard),
                               'river_index': op.declared_wait_river_index}
                for op in self.players
                if op.declared_wait_discard is not None and op.declared_wait_river_index is not None
            },
        }

    async def _debug_log(self, message: str) -> None:
        if self.players and not self.players[0].is_bot:
            await self.send(0, {'type': 'debug_log', 'message': message})

    def _sanitize_claim(self, seat: int, claim_action: dict) -> dict:
        claim = claim_action.get('claim', 'skip')
        if claim == 'skip':
            return {'claim': 'skip'}

        offered = self._claim_options.get(seat)
        if offered is not None and claim not in offered:
            return {'claim': 'skip'}

        tile = self._pending_discard
        if tile is None or seat == self._pending_from_seat:
            return {'claim': 'skip'}

        p = self.players[seat]
        flags = self._claim_win_flags(seat, self._pending_from_seat)
        claims = legal_claims(
            hand=p.hand,
            calls=p.calls,
            discard=tile,
            from_seat=self._pending_from_seat,
            my_seat=seat,
            num_players=self.num_players,
            pass_count=p.pass_count,
            straight_triplet_count=p.straight_triplet_count,
            win_flags=flags,
            face_down=False,
            has_declared_wait=p.has_declared_wait,
        )

        if claim == 'win' and claims['win'] and self._win_meets_threshold(seat, tile, self._pending_from_seat):
            return claim_action
        normalized = {**claim_action, 'claim': claim}

        if claim == TRIPLET_CALL and claims['triplet_call']:
            return normalized
        if claim == DIRECT_QUAD_CALL and claims['direct_quad_call']:
            return normalized
        if claim == STRAIGHT_CALL and claims['straight_call']:
            chosen = claim_action.get('tiles') or []
            if not chosen:
                return normalized
            chosen_key = sorted(t for t in chosen if isinstance(t, str))
            legal_hand_sets = [
                sorted(tile_to_str(t) for t in c.tiles if t != tile)
                for c in claims['straight_call']
            ]
            if len(chosen) == 2 and len(chosen_key) == 2 and chosen_key in legal_hand_sets:
                return normalized

        return {'claim': 'skip'}

    async def _continue_after_no_claim(self) -> None:
        quad_seat = self._no_claim_quad_draw_seat
        next_seat = self._no_claim_next_seat
        from_seat = self._pending_from_seat
        self._no_claim_next_seat = None
        self._no_claim_quad_draw_seat = None

        if quad_seat is not None:
            if self._pending_upgraded_quad is not None:
                owner, tile = self._pending_upgraded_quad
                player = self.players[owner]
                if tile not in player.hand:
                    raise RuntimeError('Upgraded quad tile disappeared before robbery window closed')
                player.hand.remove(tile)
                triplet = next((index for index, call in enumerate(player.calls)
                                if call.call_type == CallType.TRIPLET and call.tiles[0] == tile), None)
                if triplet is None:
                    raise RuntimeError('Upgraded quad has no matching triplet')
                player.calls[triplet] = Call(CallType.QUAD, [tile] * 4)
                await self.broadcast({
                    'type': 'call_made', 'seat': owner, 'call': UPGRADED_QUAD_DECLARE,
                    'tiles': [tile_to_str(tile)] * 4, 'from_seat': owner,
                    'pass_count': player.pass_count,
                    'straight_triplet_count': player.straight_triplet_count,
                    'hand_count': len(player.hand),
                })
                self._pending_upgraded_quad = None
            self._pending_robbing_quad = False
            self._pending_discard = None
            await self._begin_quad_draw(quad_seat)
            return

        self._pending_robbing_quad = False
        self._pending_discard = None
        self.current_seat = next_seat if next_seat is not None else self._next_active_seat(from_seat)
        await self._begin_player_turn(self.current_seat)
