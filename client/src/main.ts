import { renderWinningHand } from './render/winning-hand'
import { quadTerminology } from './i18n'
import { initCommunity } from './community'
import { layoutRect } from './viewport'
import './render/table3d.css'
import { syncTable, leaveTable } from './render/table-controller'
import { simplifiedFanCharacters, matchesFanSearch } from './fan-search'
import { fanExampleTags } from './fan-example'
import { connect, onMessage, send } from './net/ws'
import { store, updateStore, type WaitOption, type TenpaiDetails, type TenpaiWait, type DeclaredWaitMark } from './state/store'
import { renderBoard, makeTile, setStatus, addLog, exportLog } from './render/board'
import { makeCallStr, renderCall, replaceTripletWithUpgradedQuad } from './render/call'
import { sortTiles } from './tiles'
import { renderControls, initKeyboardShortcuts, resetTurnToggles, initActionPreferences, applyAutomaticActions, resetActionPreferences } from './render/controls'
import type { ClaimType, MatchLength } from './protocol/messages'
import { initFairnessFooter, showFairnessProof } from './fairness-footer'
import {
  applyTranslations, windKeys, formatDateTime, getLocale, message, onLocaleChange, setLocale, t,
  type TranslationKey,
} from './i18n'

let activeUser: { id: number; username: string } | null = null
interface ProfileWinFan {
  id?: number
  name_c?: string
  name_e?: string
  value?: number
  base_value?: number
  level?: number
}
interface ProfileWin {
  match_id: string
  finished_at: number
  win_type: string
  overtime: boolean
  hand: string[]
  calls: string[]
  winning_tile: string
  fans: ProfileWinFan[]
  base_score: number
  multiplier: number
  score: number
}
interface ProfileSummary {
  rating: number
  total_exp: number
  level: number
  level_start_exp: number
  next_level_exp: number | null
  level_progress: number
  games: number
  wins: number
  draws: number
  losses: number
  win_rate: number
  average_score: number
  hands: number
  rounds: number
  ron_wins: number
  tsumo_wins: number
  top_wins: ProfileWin[]
}
interface ReplaySummary {
  id: string
  mode: string
  length: number
  finished_at: number
  score: number
  rank: number
  rating_delta_tenths: number | null
}
let activeProfile: ProfileSummary | null = null
let activeReplays: ReplaySummary[] = []
let activeRoom: any | null = null
let queuedLength: number | null = null
let activeResult: Record<string, unknown> | null = null
let lastHandResult: Record<string, unknown> | null = null
let settlementPage = 0
let resultArrowMarkerId = 0
let activeMatchMode = ''
let resultCountdown: ReturnType<typeof setTimeout> | null = null
let resultCountdownSeconds = 0
let matchExpEarned = 0
interface ExpSource {
  type: 'win' | 'tsumo_bonus' | 'mangan_bonus' | 'daily_bonus' | 'first_fan'
  score?: number
  multiplier?: number
  earned: number
  fan_name?: string
  fan_name_e?: string
}
let matchExpSources: ExpSource[] = []
interface RatingResult {
  before_tenths: number
  process_tenths: number
  rank_tenths: number
  floor_tenths: number
  delta_tenths: number
  after_tenths: number
}
let activeRatingResult: RatingResult | null = null
interface Achievement { id: string; reward: number; unlocked_at: number | null; claimed_at: number | null }
interface FanExample {
  calls: string[]; hand: string[]; winning_tile: string; self_drawn: boolean; notes: string
}
interface FanEntry {
  id: number; name_c: string; name_e: string; value: number; level: number; count: number
  regular_count: number; overtime_count: number; players: number
  desc_c?: string; desc_e?: string; hand_format?: string; example?: FanExample | null
}
interface FanLevelStats { some: number; all: number }
type FanWinFilter = 'all' | 'won' | 'unwon'
let activeAchievements: Achievement[] = []
let activeFans: FanEntry[] = []
let activeFanPlayerCount = 0
let activeFanLevelStats: Record<number, FanLevelStats> = {}
let activeFanWinFilter: FanWinFilter = 'all'
let activeFanLevel: number | null = null
let activeFanSearch = ''
let connected = false
type AuthMode = 'login' | 'register'
let authMode: AuthMode = location.hash === '#register' ? 'register' : 'login'
let authErrorDetail: unknown = undefined

class ApiError extends Error {
  constructor(readonly detail: unknown) {
    super(formatApiError(detail))
  }
}

function ui(id: string): HTMLElement { return document.getElementById(id)! }


function showScreen(screen: 'auth' | 'lobby' | 'room' | 'game'): void {
  if (screen !== 'game') leaveTable()
  if (screen !== 'lobby') (ui('join-dialog') as HTMLDialogElement).close()
  if (screen === 'game' || screen === 'auth') (ui('fairness-footer') as HTMLDialogElement).close()
  const shellMode = screen === 'lobby' || screen === 'room'
  ui('app').classList.toggle('auth-mode', screen === 'auth')
  ui('app').classList.toggle('shell-mode', shellMode)
  ui('app').classList.toggle('game-mode', screen === 'game')
  document.body.classList.toggle('game-mode', screen === 'game')
  ui('auth-screen').style.display = screen === 'auth' ? '' : 'none'
  ui('lobby-screen').style.display = screen === 'lobby' ? '' : 'none'
  ui('room-screen').style.display = screen === 'room' ? '' : 'none'
  ui('board').style.display = screen === 'game' ? '' : 'none'
  const profileButton = ui('profile-btn') as HTMLButtonElement
  profileButton.disabled = screen !== 'lobby'
  ;(ui('fans-btn') as HTMLButtonElement).disabled = screen !== 'lobby'
  if (screen !== 'lobby') closeLobbyPanels()
  ui('fans-decision').hidden = true
}

function showAuth(mode: AuthMode, pushHistory = true): void {
  if (mode !== authMode) {
    quizGeneration++
    quiz.close()
  }
  authMode = mode
  ui('auth-email-field').hidden = mode !== 'register'
  ;(ui('auth-email') as HTMLInputElement).disabled = mode !== 'register'
  ui('forgot-password').hidden = mode !== 'login' 
  const hash = mode === 'register' ? '#register' : '#login'
  if (pushHistory && location.hash !== hash) history.pushState(null, '', hash)
  showScreen('auth')
  ui('auth-title').dataset.i18n = `auth.${mode}.title`
  ui('auth-subtitle').dataset.i18n = `auth.${mode}.subtitle`
  ui('auth-submit').dataset.i18n = `auth.${mode}.submit`
  ui('auth-switch').dataset.i18n = `auth.${mode}.switch`
  ;(ui('auth-password') as HTMLInputElement).autocomplete = mode === 'register' ? 'new-password' : 'current-password'
  authErrorDetail = undefined
  ui('auth-error').textContent = ''
  applyTranslations()
}

function clearAuthHash(): void {
  if (location.hash === '#login' || location.hash === '#register') {
    history.replaceState(null, '', `${location.pathname}${location.search}`)
  }
}

async function api(path: string, options: RequestInit = {}): Promise<any> {
  const response = await fetch(path, { credentials: 'include', ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers ?? {}) } })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(body.detail)
  return body
}

function formatApiError(detail: unknown): string {
  const messages: Record<string, TranslationKey> = {
    'Challenge rate limit': 'quiz.limit',
    'Challenge unavailable': 'quiz.unavailable',
    'Incorrect waits': 'quiz.wrong',
    'Challenge expired': 'quiz.expired',
    'Username already exists': 'error.usernameExists',
    'Invalid username or password': 'error.invalidCredentials',
    'Login required': 'error.loginRequired',
    'Request failed': 'error.requestFailed',
  }
  if (typeof detail === 'string') return messages[detail] ? t(messages[detail]) : detail
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      const error = item as { loc?: unknown[]; type?: string }
      const field = error.loc?.[error.loc.length - 1]
      const name = field === 'username' ? t('auth.username.label') : field === 'password' ? t('auth.password.label') : t('common.field')
      if (error.type?.includes('missing')) return t('error.missing', { field: name })
      if (error.type?.includes('min_length') || error.type?.includes('too_short')) return t('error.tooShort', { field: name })
      if (error.type?.includes('max_length') || error.type?.includes('too_long')) return t('error.tooLong', { field: name })
      if (error.type?.includes('pattern')) return t('error.usernamePattern')
      return t('error.invalidField', { field: name })
    }).join(' ')
  }
  return t('error.requestFailed')
}

function matchLength(value: string): MatchLength {
  const length = Number(value)
  if (length === 1 || length === 4 || length === 8) return length
  return 1
}

function matchLengthLabel(length: number): string {
  if (length === 4) return t('common.oneRound')
  if (length === 8) return t('common.twoRounds')
  return t('common.oneHand')
}

function connectLobby(): void {
  if (connected) return
  connected = true
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  connect(`${protocol}://${window.location.host}/ws`)
}

function showLobby(): void {
  activeRoom = null
  activeMatchMode = ''
  setQueue(null)
  showScreen('lobby')
  ui('lobby-user').textContent = activeUser ? t('lobby.user', { username: activeUser.username }) : ''
  renderProfileSummary()
}

function applyMatchSnapshot(snapshot: Record<string, unknown>): void {
  leaveTable()
  const players = (snapshot['players'] as any[]) ?? []
  const mySeat = snapshot['your_seat'] as number
  const others: typeof store.others = {}
  for (const other of players) {
    if (other.seat === mySeat) continue
    others[other.seat] = {
      seat: other.seat, name: other.name ?? t('seat.number', { seat: other.seat }), is_bot: other.is_bot ?? false,
      connected: other.connected ?? true, score: other.score ?? 0,
      hand_count: other.hand_count ?? 0, calls: other.calls ?? [], river: other.river ?? [],
      pass_count: other.pass_count ?? 0, straightTripletCount: other.straight_triplet_count ?? 0,
      hasDeclaredWait: other.has_declared_wait ?? false,
    }
  }
  const wall = snapshot['wall'] as { remaining?: number } | null
  const calledRiverTiles: Record<number, number[]> = {}
  for (const [seat, indexes] of Object.entries((snapshot['called_river_tiles'] as Record<string, number[]>) ?? {})) {
    calledRiverTiles[Number(seat)] = indexes
  }
  updateStore({
    phase: 'playing', mySeat, players: players as typeof store.players,
    hand: (snapshot['your_hand'] as string[]) ?? [], calls: (snapshot['your_calls'] as string[]) ?? [],
    river: (snapshot['your_river'] as (string | null)[]) ?? [], others,
    pass_count: (snapshot['pass_count'] as number) ?? 0,
    canDiscardFaceDown: snapshot['can_discard_face_down'] as boolean | undefined,
    straightTripletCount: (snapshot['straight_triplet_count'] as number) ?? 0,
    hasDeclaredWait: (snapshot['has_declared_wait'] as boolean) ?? false,
    wallCount: wall?.remaining ?? 0, currentSeat: snapshot['current_seat'] as number,
    overtimeActive: snapshot['overtime_active'] === true,
    overtimeSummary: snapshot['overtime_summary'] && typeof snapshot['overtime_summary'] === 'object' ? {
      winnerSeat: Number((snapshot['overtime_summary'] as Record<string, unknown>)['winner']),
      tile: String((snapshot['overtime_summary'] as Record<string, unknown>)['tile']),
      score: Number((snapshot['overtime_summary'] as Record<string, unknown>)['score']),
    } : null,
    awaitingClaims: snapshot['state'] === 'AWAIT_CLAIMS',
    dealer: (snapshot['dealer'] as number) ?? 0,
    handNo: (snapshot['hand'] as number) ?? 1,
    totalHands: (snapshot['total_hands'] as number) ?? 1,
    myTurnOptions: (snapshot['legal_options'] as string[]) ?? [],
    winScore: typeof snapshot['win_score'] === 'number' ? snapshot['win_score'] : null,
    concealedQuadTiles: ((snapshot['quad_options'] as Record<string, string[]>)?.['concealed']) ?? [],
    upgradedQuadTiles: ((snapshot['quad_options'] as Record<string, string[]>)?.['upgraded']) ?? [],
    waitOptions: parseWaitOptions(snapshot['wait_options']),
    tenpaiDetails: parseTenpaiDetails(snapshot['tenpai_details']),
    declaredWaitMarks: parseDeclaredWaitMarks(snapshot['declared_wait_discards']),
    drawnTile: (snapshot['drawn_tile'] as string | null) ?? null,
    turnId: (snapshot['turn_id'] as number | null) ?? null,
    turnDeadlineAt: (snapshot['turn_deadline_at_ms'] as number | null) ?? null,
    claimOptions: (snapshot['legal_options'] as string[] ?? []).filter((o) => o === 'win' || o.endsWith('_call') || o === 'skip'),
    claimTile: (snapshot['claim_tile'] as string | null) ?? null,
    claimFromSeat: (snapshot['claim_from_seat'] as number | null) ?? null,
    claimWindowId: (snapshot['window_id'] as number | null) ?? null,
    claimDeadlineAt: (snapshot['window_deadline_at_ms'] as number | null) ?? null,
    timeCardsRemaining: (snapshot['time_cards_remaining'] as number | undefined) ?? 2,
    calledRiverTiles,
    lastDiscard: null,
    declareWaitMode: false,
    declareWaitSelection: null,
  })
  applyAutomaticActions()
  showScreen('game')
  render()
}

function setQueue(length: number | null): void {
  queuedLength = length
  ui('queue-cancel-btn').hidden = length === null
  document.querySelectorAll<HTMLButtonElement>('.match-choice button').forEach(button => {
    const slot = Number(button.dataset.length)
    button.disabled = slot === 8 || length !== null
    button.classList.toggle('is-queued', length === slot)
  })
  for (const id of ['create-room-btn', 'join-code-btn']) {
    ;(ui(id) as HTMLButtonElement).disabled = length !== null
  }
}

function renderMatchCounts(counts: Record<string, { waiting: number; playing: number }>): void {
  for (const length of [1, 4]) {
    const stats = counts[length]
    if (!stats) continue
    ui(`waiting-${length}`).textContent = String(stats.waiting)
    ui(`playing-${length}`).textContent = String(stats.playing)
    if (queuedLength === length && stats.waiting) setStatus(message('status.queueWaiting', { size: stats.waiting }))
  }
}

function renderRoom(room: any): void {
  activeRoom = room
  showScreen('room')
  ui('room-title').textContent = t('room.title', { id: room.id })
  ui('room-code').textContent = room.code ? t('room.inviteCode', { code: room.code }) : t('lobby.room.private')
  ;(ui('config-length') as HTMLSelectElement).value = String(room.length)
  ;(ui('config-overtime') as HTMLSelectElement).value = String(room.overtime !== false)
  ;(ui('config-no-elimination') as HTMLInputElement).checked = room.no_elimination === true
  const isOwner = room.owner_id !== null && room.owner_id === activeUser?.id
  ;(ui('config-length') as HTMLSelectElement).disabled = !isOwner
  ;(ui('config-overtime') as HTMLSelectElement).disabled = !isOwner
  ;(ui('config-no-elimination') as HTMLInputElement).disabled = !isOwner
  ;(ui('start-room-btn') as HTMLButtonElement).disabled = !isOwner
  ;(ui('save-config-btn') as HTMLButtonElement).disabled = !isOwner
  const seats = ui('room-seats')
  seats.innerHTML = ''
  room.seats.forEach((seat: any) => {
    const card = document.createElement('div')
    card.className = 'seat-card'
    const connection = seat.is_bot || seat.connected ? t('room.connected') : t('room.offline')
    card.textContent = t('room.seat', { seat: t(windKeys[seat.seat]), name: seat.name, connection })
    card.classList.toggle('is-empty', seat.user_id == null && !seat.is_bot)
    if (seat.user_id != null && seat.user_id === activeUser?.id) {
      card.classList.add('is-self')
      const badge = document.createElement('span')
      badge.className = 'seat-self'
      badge.textContent = t('room.self')
      card.appendChild(badge)
    }
    seats.appendChild(card)
  })
  setStatus(message('status.roomWaiting'))
}

// ---------------------------------------------------------------------------
// Message handlers
// ---------------------------------------------------------------------------

function handleMessage(msg: unknown): void {
  const m = msg as Record<string, unknown>
  const type = m['type'] as string

  switch (type) {
    case 'session': {
      activeUser = m['user'] as typeof activeUser
      activeProfile = (m['profile'] as ProfileSummary | undefined) ?? null
      showLobby()
      setStatus(message('status.ready'))
      break
    }
    case 'lobby_state': {
      renderMatchCounts((m.match_counts ?? {}) as Parameters<typeof renderMatchCounts>[0])
      break
    }
    case 'room_state': {
      if (activeResult?.type === 'match_finished') closeResultOverlay()
      renderRoom(m['room'])
      break
    }
    case 'room_closed':
    case 'room_left': {
      closeResultOverlay()
      showLobby()
      setStatus(message(type === 'room_closed' ? 'status.roomClosed' : 'status.roomLeft'))
      break
    }
    case 'queue_joined': {
      setQueue(Number(m.length))
      setStatus(message('status.queueWaiting', { size: Number(m['size']) }))
      break
    }
    case 'queue_left': {
      setQueue(null)
      setStatus(message('status.ready'))
      break
    }
    case 'match_started': {
      matchExpEarned = 0
      matchExpSources = []
      lastHandResult = null
      activeRatingResult = null
      activeMatchMode = String(m['mode'] ?? '')
      setQueue(null)
      closeResultOverlay()
      showFairnessProof(m['fairness'])
      const players = m['players'] as Array<{ seat: number; user_id: number | null; name: string; is_bot: boolean; connected?: boolean; score?: number }>
      const mine = players.find((player) => player.user_id === activeUser?.id)
      const totalHands = Number(m['length'] ?? 1)
      updateStore({ players: players as typeof store.players, mySeat: mine?.seat ?? 0, phase: 'playing', handNo: 1, totalHands, waitOptions: [], awaitingClaims: false, timeCardsRemaining: totalHands === 1 ? 2 : totalHands === 4 ? 3 : 4, overtimeActive: false, overtimeSummary: null })
      showScreen('game')
      setStatus(message(m['mode'] === 'practice' ? 'status.practiceStarted' : 'status.gameStarted', {
        dealer: () => seatLabel(Number(m['dealer'] ?? store.dealer)),
      }))
      break
    }
    case 'next_hand': {
      resetActionPreferences()
      showFairnessProof(m['fairness'])
      closeResultOverlay()
      updateStore({ handNo: Number(m['hand'] ?? store.handNo + 1), totalHands: Number(m['total_hands'] ?? store.totalHands), dealer: Number(m['dealer'] ?? store.dealer), lastDiscard: null, waitOptions: [], awaitingClaims: false, overtimeActive: false, overtimeSummary: null })
      addLog(message('log.nextHand', { hand: Number(m['hand']), total: Number(m['total_hands']) }))
      render()
      break
    }
    case 'match_snapshot': {
      activeMatchMode = String(m['mode'] ?? '')
      showFairnessProof(m['fairness'])
      applyMatchSnapshot(m)
      setStatus(message('status.snapshot'))
      break
    }
    case 'match_resume': {
      const snapshot = m['snapshot'] as Record<string, unknown>
      activeMatchMode = String(snapshot['mode'] ?? activeMatchMode)
      showFairnessProof(snapshot['fairness'])
      applyMatchSnapshot(snapshot)
      break
    }
    case 'match_lost': {
      updateStore({ phase: 'lobby', hand: [], calls: [], river: [], myTurnOptions: [], waitOptions: [], claimOptions: [], lastDiscard: null,
        tenpaiDetails: null, declaredWaitMarks: {}, declareWaitMode: false, declareWaitSelection: null })
      showLobby()
      setStatus(message('status.matchLost'))
      break
    }
    case 'match_paused': {
      updatePlayerStatus(Number(m['seat']), false)
      const pausedSeat = Number(m['seat'])
      const secondsLeft = Math.ceil(m['seconds_left'] as number)
      setStatus(message('status.disconnected', { seat: () => seatLabel(pausedSeat), seconds: secondsLeft }))
      addLog(message('log.disconnected', { seat: () => seatLabel(pausedSeat) }))
      break
    }
    case 'match_resumed': {
      updatePlayerStatus(Number(m['seat']), true)
      setStatus(message('status.resumed'))
      break
    }
    case 'player_takeover': {
      updatePlayerStatus(Number(m['seat']), true, true)
      addLog(message('log.takeover', { seat: () => seatLabel(Number(m['seat'])) }))
      break
    }
    case 'match_finished': {
      updateStore({ lastResult: m, phase: 'ended', myTurnOptions: [], waitOptions: [], claimOptions: [] })
      showScreen('game')
      showSettlement(m)
      render()
      break
    }
    case 'rating_result': {
      activeRatingResult = m as unknown as RatingResult
      activeProfile = activeProfile ? { ...activeProfile, rating: activeRatingResult.after_tenths / 10 } : null
      if (activeResult?.type === 'match_finished') showSettlement(activeResult)
      break
    }
    case 'game_start': {
      resetActionPreferences()
      const yourSeat = m['your_seat'] as number | undefined
      if (yourSeat === store.mySeat) {
        updateStore({
          phase: 'playing',
          hand: m['your_hand'] as string[],
          calls: [],
          river: [],
          pass_count: 0,
          straightTripletCount: 0,
          hasDeclaredWait: false,
          wallCount: m['wall_count'] as number,
          overtimeActive: false,
          overtimeSummary: null,
          dealer: Number(m['dealer'] ?? store.dealer),
          myTurnOptions: [],
          waitOptions: [],
          tenpaiDetails: null,
          declaredWaitMarks: {},
          declareWaitMode: false,
          declareWaitSelection: null,
          awaitingClaims: false,
          others: buildOthers(),
          calledRiverTiles: {},
          lastDiscard: null,
        })
        const wallCount = Number(m['wall_count'])
        setStatus(message('status.gameStarted', { dealer: () => seatLabel(Number(m['dealer'])) }))
        addLog(message('log.gameStarted', { dealer: () => seatLabel(Number(m['dealer'])), wall: wallCount }))
      }
      render()
      break
    }

    case 'overtime_started': {
      const winner = m['winner'] as Record<string, unknown>
      const winnerSeat = Number(winner['seat'])
      const tile = String(winner['tile'])
      const score = Number(winner['score'])
      const wallCount = Number(m['wall_count'])
      updateStore({
        overtimeActive: true,
        overtimeSummary: { winnerSeat, tile, score },
        wallCount,
        awaitingClaims: false,
        myTurnOptions: [],
        claimOptions: [], claimTile: null, claimFromSeat: null,
        turnId: null, turnDeadlineAt: null,
      })
      setStatus(message('board.overtimeSummary', {
        winner: () => seatLabel(winnerSeat), tile, score, count: wallCount,
      }))
      addLog(message('log.overtimeStarted', {
        winner: () => seatLabel(winnerSeat), tile, score, count: wallCount,
      }))
      render()
      break
    }

    case 'sample_state': {
      const calls = (m['calls'] ?? {}) as Record<string, Array<{
        type: string; tiles: string[]; from_seat?: number; claimed_tile?: string | null
      }>>
      const rivers = (m['rivers'] ?? {}) as Record<string, (string | null)[]>
      const handCounts = (m['hand_counts'] ?? {}) as Record<string, number>
      const passCounts = (m['pass_counts'] ?? {}) as Record<string, number>
      const straightTripletCounts = (m['straight_triplet_counts'] ?? {}) as Record<string, number>
      const declaredWaitSeats = new Set((m['declared_wait_seats'] as number[] | undefined) ?? [])
      const callsForSeat = (seat: number): string[] => (calls[String(seat)] ?? []).map((call) =>
        makeCallStr(call.type, call.tiles, seat, Number(call.from_seat ?? seat), call.claimed_tile ?? null))
      const others = Object.fromEntries(Object.entries(store.others).map(([seatKey, other]) => {
        const seat = Number(seatKey)
        return [seat, {
          ...other,
          hand_count: Number(handCounts[seatKey] ?? other.hand_count),
          calls: callsForSeat(seat),
          river: rivers[seatKey] ?? [],
          pass_count: Number(passCounts[seatKey] ?? 0),
          straightTripletCount: Number(straightTripletCounts[seatKey] ?? 0),
          hasDeclaredWait: declaredWaitSeats.has(seat),
        }]
      }))
      updateStore({
        calls: callsForSeat(store.mySeat),
        river: rivers[String(store.mySeat)] ?? [],
        pass_count: Number(passCounts[String(store.mySeat)] ?? 0),
        straightTripletCount: Number(straightTripletCounts[String(store.mySeat)] ?? 0),
        hasDeclaredWait: declaredWaitSeats.has(store.mySeat),
        others: others as typeof store.others,
        wallCount: Number(m['wall_count'] ?? store.wallCount),
        calledRiverTiles: {},
        lastDiscard: null,
        tenpaiDetails: null,
        declaredWaitMarks: {},
        declareWaitMode: false,
        declareWaitSelection: null,
      })
      render()
      break
    }

    case 'tile_drawn': {
      const drawSeat = m['seat'] as number
      const drawnOther = store.others[drawSeat]
      const drawnCount = handCountFromMessage(m['hand_count'])
      updateStore({
        wallCount: m['wall_count'] as number,
        currentSeat: drawSeat,
        awaitingClaims: false,
        waitOptions: [],
        claimOptions: [], claimTile: null, claimFromSeat: null,
        claimWindowId: null, claimDeadlineAt: null,
        ...(drawSeat !== store.mySeat && drawnOther ? {
          others: {
            ...store.others,
            [drawSeat]: { ...drawnOther, hand_count: drawnCount ?? drawnOther.hand_count + 1 },
          },
        } : {}),
      })
      setStatus(t('board.currentTurn', {
        seat: seatLabel(drawSeat),
        name: store.players.find((player) => player.seat === drawSeat)?.name ?? t('seat.number', { seat: drawSeat }),
      }))
      addLog(message('log.drewTile', { seat: () => seatLabel(Number(m['seat'])), wall: Number(m['wall_count']) }))
      render()
      break
    }

    case 'your_turn': {
      resetTurnToggles()
      const authoritativeHand = Array.isArray(m['your_hand']) ? m['your_hand'] as string[] : null
      updateStore({
        currentSeat: store.mySeat,
        awaitingClaims: false,
        ...(authoritativeHand ? { hand: authoritativeHand } : {}),
        drawnTile: m['drawn'] as string | null,
        myTurnOptions: m['options'] as string[],
        winScore: typeof m['win_score'] === 'number' ? m['win_score'] : null,
        concealedQuadTiles: ((m['quad_options'] as Record<string, string[]> | undefined)?.['concealed']) ?? [],
        upgradedQuadTiles: ((m['quad_options'] as Record<string, string[]> | undefined)?.['upgraded']) ?? [],
        waitOptions: parseWaitOptions(m['wait_options']),
        tenpaiDetails: parseTenpaiDetails(m['tenpai_details']),
        claimOptions: [],
        pass_count: (m['pass_count'] as number | undefined) ?? store.pass_count,
        canDiscardFaceDown: m['can_discard_face_down'] as boolean | undefined,
        straightTripletCount: straightTripletCountFrom(m, store.straightTripletCount),
        turnId: (m['turn_id'] as number | undefined) ?? null,
        turnDeadlineAt: (m['deadline_at_ms'] as number | undefined) ?? null,
        claimWindowId: null,
        claimDeadlineAt: null,
      })
      if (!authoritativeHand && m['drawn']) {
        updateStore({ hand: [...store.hand, m['drawn'] as string] })
      }
      setStatus(message('status.yourTurn', {
        drawn: () => m['drawn'] ? String(m['drawn']) : t('game.drawnAfterMeld'),
      }))
      const rawOptions = m['options'] as string[]
      addLog(message('log.yourTurn', { options: () => rawOptions.map(actionLabel).join(t('game.optionsSeparator')) }))
      applyAutomaticActions()
      render()
      break
    }

    case 'discarded': {
      const seat = m['seat'] as number
      const tile = m['tile'] as string | null
      const faceDown = m['face_down'] as boolean
      const discarderCount = handCountFromMessage(m['hand_count'])
      updateStore({ waitOptions: [], awaitingClaims: !faceDown, declareWaitMode: false, declareWaitSelection: null })
      if (!faceDown) setStatus(message('board.awaitingClaims'))
      if (seat === store.mySeat) {
        const newHand = [...store.hand]
        const idx = tile ? newHand.lastIndexOf(tile) : newHand.length - 1
        if (idx >= 0) newHand.splice(idx, 1)
        const newRiver = [...store.river, faceDown ? null : tile]
        updateStore({
          hand: newHand,
          river: newRiver,
          myTurnOptions: [],
          pass_count: (m['pass_count'] as number | undefined) ?? store.pass_count + (faceDown ? 1 : 0),
          straightTripletCount: straightTripletCountFrom(m, store.straightTripletCount),
          turnId: null,
          turnDeadlineAt: null,
          lastDiscard: { seat, riverIndex: newRiver.length - 1, tile: faceDown ? null : tile },
        })
      } else {
        const other = { ...store.others[seat] }
        other.river = [...(other.river ?? []), faceDown ? null : tile]
        other.hand_count = discarderCount ?? Math.max(0, other.hand_count - 1)
        other.pass_count = (m['pass_count'] as number | undefined) ?? other.pass_count + (faceDown ? 1 : 0)
        other.straightTripletCount = straightTripletCountFrom(m, other.straightTripletCount)
        updateStore({
          others: { ...store.others, [seat]: other },
          lastDiscard: { seat, riverIndex: other.river.length - 1, tile: faceDown ? null : tile },
        })
      }
      addLog(message('log.discarded', {
        seat: () => seatLabel(seat), tile: () => faceDown ? t('game.faceDownDiscard') : String(tile),
      }))
      render()
      break
    }

    case 'claim_window': {
      const opts = m['your_options'] as ClaimType[]
      if (opts.length === 1 && opts[0] === 'skip') {
        send({ type: 'claim', claim: 'skip', window_id: m['window_id'] as number })
        break
      }
      updateStore({
        claimOptions: opts,
        winScore: typeof m['win_score'] === 'number' ? m['win_score'] : null,
        concealedQuadTiles: [],
        upgradedQuadTiles: [],
        waitOptions: [],
        declareWaitMode: false,
        declareWaitSelection: null,
        claimTile: m['tile'] as string,
        claimFromSeat: m['from_seat'] as number,
        myTurnOptions: [],
        pass_count: (m['pass_count'] as number | undefined) ?? store.pass_count,
        canDiscardFaceDown: m['can_discard_face_down'] as boolean | undefined,
        straightTripletCount: straightTripletCountFrom(m, store.straightTripletCount),
        claimWindowId: m['window_id'] as number,
        claimDeadlineAt: m['deadline_at_ms'] as number,
        turnId: null,
        turnDeadlineAt: null,
      })
       setStatus(message('status.claimWindow', {
         tile: String(m['tile']),
         seat: () => seatLabel(Number(m['from_seat'])),
       }))
      applyAutomaticActions()
      render()
      break
    }

    case 'claim_resolved': {
      updateStore({ awaitingClaims: false })
      if (store.claimWindowId === m['window_id']) {
        updateStore({ claimOptions: [], claimTile: null, claimFromSeat: null,
          claimWindowId: null, claimDeadlineAt: null })
      }
      render()
      break
    }

    case 'time_extended': {
      const phase = m['phase'] as string
      const serial = m['serial'] as number
      const mine = m['seat'] === store.mySeat
      if (phase === 'claim' && store.claimWindowId === serial) {
        updateStore({ claimDeadlineAt: m['deadline_at_ms'] as number })
        setStatus(message('status.claimWindow', {
          tile: store.claimTile ?? '', seat: () => seatLabel(store.claimFromSeat ?? 0),
        }))
      } else if (phase === 'turn' && store.turnId === serial && mine) {
        updateStore({ turnDeadlineAt: m['deadline_at_ms'] as number })
        setStatus(message('status.yourTurn', {
          drawn: () => store.drawnTile ?? t('game.drawnAfterMeld'),
        }))
      }
      render()
      break
    }

    case 'time_cards_updated': {
      updateStore({ timeCardsRemaining: Number(m['cards_remaining'] ?? store.timeCardsRemaining) })
      render()
      break
    }

    case 'call_made': {
      const seat = m['seat'] as number
      const callType = m['call'] as string
      const tiles = m['tiles'] as string[]
      const fromSeat = m['from_seat'] as number
      const claimedTile = lastRiverTile(fromSeat) ?? store.claimTile

      if (isDiscardClaim(callType)) {
        const river = fromSeat === store.mySeat ? store.river : (store.others[fromSeat]?.river ?? [])
        const idx = river.length - 1
        if (idx >= 0) {
          const updated = { ...store.calledRiverTiles }
          updated[fromSeat] = [...(updated[fromSeat] ?? []), idx]
          updateStore({ calledRiverTiles: updated })
        }
      }

      updateStore({ lastDiscard: null, awaitingClaims: false })

      const callStr = makeCallStr(callType, tiles, seat, fromSeat, claimedTile)
      if (seat === store.mySeat) {
        // Remove tiles consumed from hand: all call tiles except the one claimed from river
        const claimTile = isDiscardClaim(callType) ? claimedTile : null
        const toRemove = [...tiles]
        if (claimTile) {
          const ci = toRemove.indexOf(claimTile)
          if (ci >= 0) toRemove.splice(ci, 1)
        }
        const newHand = [...store.hand]
        for (const t of toRemove) {
          const hi = newHand.lastIndexOf(t)
          if (hi >= 0) newHand.splice(hi, 1)
        }
        const calls = callType === 'upgraded_quad_declare'
          ? replaceTripletWithUpgradedQuad(store.calls, tiles)
          : [...store.calls, callStr]
        updateStore({
          hand: newHand,
          calls,
          waitOptions: [],
          claimOptions: [],
          claimTile: null,
          pass_count: (m['pass_count'] as number | undefined) ?? store.pass_count,
        canDiscardFaceDown: m['can_discard_face_down'] as boolean | undefined,
          straightTripletCount: straightTripletCountFrom(m, store.straightTripletCount + (callType === 'straight_call' || callType === 'triplet_call' ? 1 : 0)),
        })
      } else {
        const other = { ...store.others[seat] }
        other.calls = callType === 'upgraded_quad_declare'
          ? replaceTripletWithUpgradedQuad(other.calls ?? [], tiles)
          : [...(other.calls ?? []), callStr]
        other.pass_count = (m['pass_count'] as number | undefined) ?? other.pass_count
        const removedFromHand = callType === 'upgraded_quad_declare' ? 1 : isDiscardClaim(callType) ? tiles.length - 1 : tiles.length
        other.hand_count = handCountFromMessage(m['hand_count']) ?? Math.max(0, other.hand_count - removedFromHand)
        other.straightTripletCount = straightTripletCountFrom(m, other.straightTripletCount + (callType === 'straight_call' || callType === 'triplet_call' ? 1 : 0))
        updateStore({ others: { ...store.others, [seat]: other } })
      }
      addLog(message('log.call', {
        seat: () => seatLabel(seat), call: () => callLabel(callType), tiles: tiles.join(''),
      }))
      render()
      break
    }

    case 'wait_declared': {
      const seat = Number(m['seat'])
      const declaredMarks = { ...store.declaredWaitMarks }
      const declaredTile = typeof m['tile'] === 'string' ? m['tile'] : null
      const declaredRiverIndex = Number(m['river_index'])
      if (declaredTile && Number.isFinite(declaredRiverIndex)) {
        declaredMarks[seat] = { tile: declaredTile, riverIndex: declaredRiverIndex }
      }
      if (seat === store.mySeat) {
        updateStore({ hasDeclaredWait: true, declaredWaitMarks: declaredMarks })
      } else if (store.others[seat]) {
        updateStore({
          others: { ...store.others, [seat]: { ...store.others[seat], hasDeclaredWait: true } },
          declaredWaitMarks: declaredMarks,
        })
      }
      addLog(message('log.waitDeclared', { seat: () => seatLabel(seat) }))
      render()
      break
    }

    case 'tenpai_details': {
      updateStore({ tenpaiDetails: parseTenpaiDetails(m['tenpai']) })
      render()
      break
    }

    case 'redraw': {
      addLog(message('log.redraw', { seat: () => seatLabel(Number(m['seat'])) }))
      render()
      break
    }

    case 'hand_result': {
      // Preserve server order within each group of simultaneous wins.
      const winners = (m['winners'] as Array<Record<string, unknown>>) ?? []
      m['winners'] = [...winners].sort((a, b) => Number(Boolean(a.overtime)) - Number(Boolean(b.overtime)))
      applyScores(m['scores'])
      lastHandResult = m
      updateStore({ lastResult: m })
      clearResultCountdown()
      settlementPage = 0
      showSettlement(m)
      addLog(message('log.handSettled'))
      render()
      break
    }

    case 'progression_award': {
      activeProfile = m['profile'] as ProfileSummary
      matchExpEarned += Number(m['earned'])
      const sources = (m['sources'] as ExpSource[]) ?? []
      matchExpSources.push(...sources)
      if (activeResult?.type === 'hand_result') {
        const winners = (activeResult['winners'] as Array<Record<string, unknown>>) ?? []
        const winner = winners.find((item) => Number(item['seat']) === store.mySeat)
        if (winner) {
          winner['earned'] = Number(m['earned'])
          winner['exp_sources'] = sources
          if (winners[settlementPage] === winner) showSettlement(activeResult)
        }
      }
      renderProfileSummary()
      break
    }

    case 'draw_result': {
      settlementPage = 0
      applyScores(m['scores'])
      lastHandResult = m
      updateStore({ lastResult: m })
      clearResultCountdown()
      showSettlement(m)
      addLog(message('log.drawSettled'))
      render()
      break
    }

    case 'error': {
      const errorMessage = formatApiError(m['message'])
      if ((ui('join-dialog') as HTMLDialogElement).open) ui('join-error').textContent = errorMessage
      addLog(message('log.error', { message: () => formatApiError(m['message']) }))
      setStatus(message('status.error', { message: () => formatApiError(m['message']) }))
      if (store.phase === 'playing') send({ type: 'resume' })
      break
    }

    case 'debug_log': {
      addLog(message('log.bot', { message: String(m['message']) }))
      break
    }
  }
}

// ---------------------------------------------------------------------------
// Result overlay
// ---------------------------------------------------------------------------

function hasPenalty(payments: unknown): boolean {
  return Boolean(payments && typeof payments === 'object' && Object.values(payments).some(amount => Number(amount) < 0))
}

function settlementLabels(): string[] {
  if (lastHandResult?.type !== 'hand_result') return []
  const winners = lastHandResult.winners as Array<Record<string, unknown>>
  let regular = 0
  let overtime = 0
  const labels = winners.map(winner => {
    const n = winner.overtime ? ++overtime : ++regular
    const label = t(winner.overtime ? 'result.overtime' : 'result.regular')
    return n === 1 ? label : `${label} ${n}`
  })
  if (hasPenalty(lastHandResult.draw_payments)) labels.push(t('result.penalty'))
  return labels
}

function selectSettlementPage(index: number): void {
  if (!activeResult || index === settlementPage) return
  clearResultCountdown()
  settlementPage = index
  showSettlement(activeResult)
}

function showSettlement(m: Record<string, unknown>): void {
  const finalMatch = m.type === 'match_finished'
  if (finalMatch) clearResultCountdown()
  activeResult = m
  const hand = lastHandResult
  const labels = settlementLabels()
  const nav = ui('result-nav')
  const tabs = ui('result-tabs')
  nav.hidden = labels.length < 2
  tabs.replaceChildren()
  if (!nav.hidden) {
    labels.forEach((label, index) => {
      const tab = document.createElement('button')
      tab.textContent = label
      if (index === settlementPage) tab.setAttribute('aria-current', 'page')
      tab.onclick = () => selectSettlementPage(index)
      tabs.appendChild(tab)
    })
  }
  const overlay = ui('result-overlay')
  overlay.classList.remove('hidden')
  overlay.classList.toggle('is-settlement', Boolean(hand))
  tabs.children[settlementPage]?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  configureResultActions(finalMatch)
  const body = ui('result-body')
  body.replaceChildren()
  body.scrollTop = 0
  if (hand?.type === 'hand_result') {
    const winners = hand.winners as Array<Record<string, unknown>>
    if (settlementPage < winners.length) {
      renderWinnerSettlement(body, hand, settlementPage)
    } else {
      renderDrawSettlement(body, { ...hand, payments: hand.draw_payments })
    }
  } else if (hand?.type === 'draw_result') {
    renderDrawSettlement(body, hand)
  } else {
    ui('result-title').textContent = t('result.matchComplete')
  }
  if (finalMatch) appendMatchSummary(body, m)
  else if (settlementPage + 1 >= labels.length) {
    if (resultCountdownSeconds > 0) renderCountdownLabel()
    else startResultCountdown()
  }
}

function appendMatchSummary(body: HTMLElement, m: Record<string, unknown>): void {
  if (m['ended_early']) {
    const note = document.createElement('p')
    note.textContent = t('result.earlyEnd')
    body.appendChild(note)
  }
  if (activeRatingResult) {
    const rating = activeRatingResult
    const row = document.createElement('div')
    row.textContent = t('result.ratingChange', {
      before: (rating.before_tenths / 10).toFixed(1),
      process: signedRating(rating.process_tenths),
      rank: signedRating(rating.rank_tenths),
      total: signedRating(rating.delta_tenths),
      after: (rating.after_tenths / 10).toFixed(1),
    })
    body.appendChild(row)
    if (rating.floor_tenths) {
      const floor = document.createElement('div')
      floor.textContent = t('result.ratingFloor', { amount: signedRating(rating.floor_tenths) })
      body.appendChild(floor)
    }
  }
  const winners = (lastHandResult?.['winners'] as Array<Record<string, unknown>>) ?? []
  const showingOwnWin = Number(winners[settlementPage]?.['seat']) === store.mySeat
  if (matchExpEarned && (!lastHandResult || showingOwnWin)) {
    if (activeProfile) appendExpProgress(body, activeProfile, matchExpEarned, matchExpSources)
    else appendExpBreakdown(body, matchExpSources, matchExpEarned)
  }
}

function renderWinnerSettlement(body: HTMLElement, m: Record<string, unknown>, winnerIndex: number): void {
  const winners = (m['winners'] as Array<Record<string, unknown>>) ?? []
  const winner = winners[Math.min(winnerIndex, Math.max(0, winners.length - 1))]
  if (!winner) return
  const section = document.createElement('section')
  section.className = 'result-winner'
  section.appendChild(appendPaymentDiagram(
    winnerPayments(winner, m['payments']), Number(winner['seat']), true, m['scores'],
  ))
  section.appendChild(document.createElement('div')).className = 'result-divider'

  const fans = (winner['fans'] as Array<Record<string, unknown>>) ?? []
  const fanRow = document.createElement('div')
  fanRow.className = 'result-fan-row'
  if (winner['overtime']) fanRow.appendChild(resultTag(t('result.overtime'), 'result-tag-overtime'))
  if (winner['mangan']) fanRow.appendChild(resultTag(t('result.mangan'), 'result-tag-mangan'))
  const fanCards = document.createElement('div')
  fanCards.className = 'result-fan-cards'
  if (!fans.length) {
    const noFans = document.createElement('div')
    noFans.className = 'result-fan-card'
    noFans.textContent = t('result.noFans')
    fanCards.appendChild(noFans)
  }
  for (const fan of fans) {
    const card = document.createElement('div')
    card.className = 'result-fan-card'
    const name = document.createElement('span')
    name.className = 'result-fan-name'
    name.textContent = displayFanName({
      name_c: fan['name_c'] ?? fan['name'] ?? fan['id'], name_e: fan['name_e'],
    })
    const value = document.createElement('strong')
    value.className = `result-fan-value fan-level-${Number(fan['level'] ?? 1)}`
    value.textContent = profileValue(Number(fan['value'] ?? fan['base_value'] ?? 0))
    card.append(name, value)
    fanCards.appendChild(card)
  }
  fanRow.appendChild(fanCards)

  const total = document.createElement('div')
  total.className = 'result-total'
  const totalLabel = document.createElement('span')
  totalLabel.className = 'result-total-label'
  totalLabel.textContent = t('result.totalScore')
  const score = document.createElement('strong')
  score.textContent = `${profileValue(Number(winner['final_score']))} ${t('result.points')}`
  total.append(totalLabel, score)
  if (winner['cumulative_mangan']) {
    total.appendChild(resultTag(t('result.cumulativeMangan'), 'result-tag-cumulative'))
  } else if (winner['mangan']) {
    total.appendChild(resultTag(t('result.mangan'), 'result-tag-mangan'))
  }
  section.append(fanRow, total)

  const handTiles = [...((winner['hand'] as string[]) ?? [])]
  const winningTile = String(winner['winning_tile'] ?? handTiles[handTiles.length - 1] ?? '')
  const winningIndex = handTiles.lastIndexOf(winningTile)
  if (winningIndex >= 0) handTiles.splice(winningIndex, 1)
  const details = document.createElement('div')
  details.className = 'result-hand-tiles'
  for (const tile of sortTiles(handTiles)) details.appendChild(makeTile(tile))
  const calls = (winner['calls'] as string[]) ?? []
  for (const call of calls) details.appendChild(renderCall(call, { showSource: false }))
  if (winningTile) {
    const plus = document.createElement('span')
    plus.className = 'result-hand-plus'
    plus.textContent = '+'
    details.append(plus, makeTile(winningTile))
  }
  const specialTagKeys: Record<string, TranslationKey> = {
    after_quad: 'result.afterQuad', robbing_quad: 'result.robbingQuad', last_tile: 'result.lastTile',
  }
  const specialTags = new Set((winner['special_win_tags'] as string[] | undefined) ?? [])
  if (!specialTags.size) {
    const tagByFanId: Record<number, string> = { 407: 'after_quad', 408: 'robbing_quad', 409: 'last_tile' }
    for (const fan of fans) {
      const tag = tagByFanId[Number(fan['id'])]
      if (tag) specialTags.add(tag)
    }
  }
  for (const tag of specialTags) {
    const key = specialTagKeys[tag]
    if (key) details.appendChild(resultTag(t(key), 'result-tag-special-win'))
  }
  details.appendChild(resultTag(t(winner['win_type'] === 'tsumo' ? 'result.tsumo' : 'result.ron'), 'result-tag-win-type'))
  section.appendChild(details)
  if (Number(winner['seat']) === store.mySeat && winner['earned'] !== undefined && activeResult?.type !== 'match_finished') {
    const earned = Number(winner['earned'])
    const sources = (winner['exp_sources'] as ExpSource[]) ?? []
    if (activeProfile) appendExpProgress(section, activeProfile, earned, sources)
    else appendExpBreakdown(section, sources, earned)
  }
  body.appendChild(section)
}

function appendExpBreakdown(parent: HTMLElement, sources: ExpSource[], fallbackEarned: number): void {
  if (!sources.length && !fallbackEarned) return
  const breakdown = document.createElement('div')
  breakdown.className = 'result-exp-breakdown'
  for (const source of sources) {
    let text = ''
    if (source.type === 'win') {
      text = t('result.expWinSource', {
        score: profileValue(Number(source.score ?? 0)),
        multiplier: Number(source.multiplier ?? 1),
        exp: profileValue(source.earned),
      })
    } else if (source.type === 'tsumo_bonus') {
      text = t('result.expTsumoSource', { exp: profileValue(source.earned) })
    } else if (source.type === 'mangan_bonus') {
      text = t('result.expManganSource', { exp: profileValue(source.earned) })
    } else if (source.type === 'daily_bonus') {
      text = t('result.expDailySource', { exp: profileValue(source.earned) })
    } else if (source.type === 'first_fan') {
      text = t('result.expFirstFanSource', {
        fan: displayFanName({ name_c: source.fan_name, name_e: source.fan_name_e }),
        score: profileValue(Number(source.score ?? 0)),
        multiplier: Number(source.multiplier ?? 1),
        exp: profileValue(source.earned),
      })
    }
    if (text) {
      const line = document.createElement('div')
      line.textContent = text
      breakdown.appendChild(line)
    }
  }
  if (!sources.length && fallbackEarned) {
    const line = document.createElement('div')
    line.textContent = t('result.expGained', { exp: profileValue(fallbackEarned) })
    breakdown.appendChild(line)
  }
  parent.appendChild(breakdown)
}

function appendExpProgress(parent: HTMLElement, profile: ProfileSummary, gainedExp: number, sources: ExpSource[] = []): void {
  const progress = document.createElement('div')
  progress.className = 'result-exp-progress'

  const level = document.createElement('div')
  level.className = 'result-exp-level'
  const badge = document.createElement('span')
  badge.className = 'result-exp-level-badge'
  badge.textContent = String(profile.level)
  badge.setAttribute('aria-label', t('fans.levelTitle', { level: profile.level }))
  level.appendChild(badge)
  const beforeExp = Math.max(0, profile.total_exp - gainedExp)
  const didLevelUp = profile.level > 1 && beforeExp < profile.level_start_exp
  if (didLevelUp) {
    const levelUp = document.createElement('small')
    levelUp.className = 'result-exp-level-up'
    levelUp.textContent = t('result.levelUp')
    level.appendChild(levelUp)
  }

  const body = document.createElement('div')
  body.className = 'result-exp-progress-body'
  const track = document.createElement('div')
  track.className = 'result-exp-track'
  const nextLevel = profile.next_level_exp
  const span = nextLevel === null ? 0 : nextLevel - profile.level_start_exp
  const afterRatio = Math.min(1, Math.max(0, profile.level_progress))
  const beforeRatio = span > 0
    ? Math.min(1, Math.max(0, (beforeExp - profile.level_start_exp) / span))
    : 1
  const existing = document.createElement('span')
  existing.className = 'result-exp-existing'
  existing.style.width = `${Math.min(beforeRatio, afterRatio) * 100}%`
  const added = document.createElement('span')
  added.className = 'result-exp-added'
  added.style.left = `${Math.min(beforeRatio, afterRatio) * 100}%`
  added.style.width = `${Math.max(0, afterRatio - beforeRatio) * 100}%`
  track.setAttribute('role', 'progressbar')
  track.setAttribute('aria-valuemin', '0')
  track.setAttribute('aria-valuemax', '100')
  track.setAttribute('aria-valuenow', String(Math.round(afterRatio * 100)))
  track.append(existing, added)
  const total = document.createElement('strong')
  total.className = 'result-exp-total'
  total.textContent = t('result.expTotal', { exp: profileValue(profile.total_exp) })
  body.append(track, total)
  appendExpBreakdown(body, sources, gainedExp)
  progress.append(level, body)
  parent.appendChild(progress)
}

function winnerPayments(winner: Record<string, unknown>, fallback: unknown): Record<string, number> {
  const payouts = winner['payouts'] as Array<{ seat: number; amount: number }> | undefined
  if (!Array.isArray(payouts)) return fallback as Record<string, number> ?? {}
  const result: Record<string, number> = { '0': 0, '1': 0, '2': 0, '3': 0 }
  const winnerSeat = Number(winner['seat'])
  for (const payout of payouts) {
    const payer = String(Number(payout.seat))
    const amount = Number(payout.amount)
    result[payer] = (result[payer] ?? 0) - amount
    result[String(winnerSeat)] = (result[String(winnerSeat)] ?? 0) + amount
  }
  return result
}

function renderDrawSettlement(body: HTMLElement, m: Record<string, unknown>): void {
  const section = document.createElement('section')
  section.className = 'result-winner'
  const tenpai = ((m['tenpai_seats'] as number[]) ?? []).map(seatLabel).join(t('game.optionsSeparator')) || t('result.noTenpai')
  const note = document.createElement('div')
  note.className = 'result-winner-head'
  const penalty = hasPenalty(m.payments) ? t('result.penalty') + ' · ' : ''
  note.textContent = penalty + t('result.tenpai', { seats: tenpai })
  section.append(note, appendPaymentDiagram(m['payments'], undefined, false, m['scores']))
  section.appendChild(document.createElement('div')).className = 'result-divider'
  const hands = (m['hands'] as Record<string, string[]>) ?? {}
  const calls = (m['calls'] as Record<string, string[]>) ?? {}
  for (const [seat, tiles] of Object.entries(hands)) {
    const row = document.createElement('div')
    row.className = 'result-hand'
    const label = document.createElement('div')
    label.className = 'result-hand-label'
    label.textContent = t('result.seatHandLabel', { seat: seatLabel(Number(seat)) })
    const tileRow = document.createElement('div')
    tileRow.className = 'result-hand-tiles'
    for (const tile of sortTiles(tiles)) tileRow.appendChild(makeTile(tile))
    for (const call of calls[seat] ?? []) tileRow.appendChild(renderCall(call, { showSource: false }))
    row.append(label, tileRow)
    section.appendChild(row)
  }
  body.appendChild(section)
}

function appendPaymentDiagram(raw: unknown, winnerSeat?: number, drawArrows = false, remainingScoresRaw?: unknown): HTMLElement {
  const payments = raw && typeof raw === 'object' ? raw as Record<string, number> : {}
  const remainingScores = remainingScoresRaw && typeof remainingScoresRaw === 'object'
    ? remainingScoresRaw as Record<string, number> : {}
  const diagram = document.createElement('div')
  diagram.className = 'result-diagram'
  const svgNs = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(svgNs, 'svg')
  svg.setAttribute('aria-hidden', 'true')
  if (drawArrows && winnerSeat !== undefined) {
    const defs = document.createElementNS(svgNs, 'defs')
    const marker = document.createElementNS(svgNs, 'marker')
    const markerId = `result-arrowhead-${++resultArrowMarkerId}`
    marker.id = markerId
    marker.setAttribute('viewBox', '0 0 10 10')
    marker.setAttribute('refX', '8')
    marker.setAttribute('refY', '5')
    marker.setAttribute('markerUnits', 'userSpaceOnUse')
    marker.setAttribute('markerWidth', '14')
    marker.setAttribute('markerHeight', '14')
    marker.setAttribute('orient', 'auto-start-reverse')
    const arrow = document.createElementNS(svgNs, 'path')
    arrow.setAttribute('d', 'M 0 0 L 10 5 L 0 10 z')
    arrow.setAttribute('fill', '#d3e4d7')
    marker.appendChild(arrow)
    defs.appendChild(marker)
    svg.appendChild(defs)
    const points = [{ x: 50, y: 72 }, { x: 84, y: 50 }, { x: 50, y: 16 }, { x: 16, y: 50 }]
    for (let seat = 0; seat < 4; seat += 1) {
      if (seat === winnerSeat || Number(payments[String(seat)] ?? 0) >= 0) continue
      const from = points[(seat - store.mySeat + 4) % 4]!
      const to = points[(winnerSeat - store.mySeat + 4) % 4]!
      const dx = to.x - from.x
      const dy = to.y - from.y
      const distance = Math.hypot(dx, dy)
      const inset = 11
      const line = document.createElementNS(svgNs, 'line')
      line.classList.add('result-arrow')
      line.dataset.from = String(seat)
      line.dataset.to = String(winnerSeat)
      line.setAttribute('x1', `${from.x + dx / distance * inset}%`)
      line.setAttribute('y1', `${from.y + dy / distance * inset}%`)
      line.setAttribute('x2', `${to.x - dx / distance * inset}%`)
      line.setAttribute('y2', `${to.y - dy / distance * inset}%`)
      line.setAttribute('marker-end', `url(#${markerId})`)
      svg.appendChild(line)
    }
  }
  diagram.appendChild(svg)
  const positions = ['self', 'next', 'opposite', 'previous']
  for (let seat = 0; seat < 4; seat += 1) {
    const payment = Number(payments[String(seat)] ?? 0)
    const relation = positions[(seat - store.mySeat + 4) % 4]!
    const node = document.createElement('div')
    node.className = `result-seat result-seat-${relation}${seat === winnerSeat ? ' is-winner' : ''}`
    node.dataset.seat = String(seat)
    const label = document.createElement('span')
    label.className = 'result-seat-label'
    label.textContent = ['E', 'S', 'W', 'N'][(seat - store.dealer + 4) % 4]!
    label.title = seatLabel(seat)
    const value = document.createElement('span')
    value.className = `result-seat-payment${payment > 0 ? ' is-positive' : payment < 0 ? ' is-negative' : ''}`
    value.textContent = `${payment > 0 ? '+' : ''}${profileValue(payment)}`
    node.append(label, value)
    if (remainingScores[String(seat)] !== undefined) {
      const score = document.createElement('span')
      score.className = 'result-seat-score'
      score.textContent = t('result.remainingScore', { score: profileValue(Number(remainingScores[String(seat)])) })
      node.appendChild(score)
    }
    diagram.appendChild(node)
  }
  requestAnimationFrame(() => positionPaymentArrows(diagram))
  return diagram
}

function positionPaymentArrows(diagram: HTMLElement): void {
  const bounds = layoutRect(diagram)
  if (!bounds.width || !bounds.height) return
  for (const line of diagram.querySelectorAll<SVGLineElement>('.result-arrow')) {
    const from = diagram.querySelector<HTMLElement>(`.result-seat[data-seat="${line.dataset.from}"]`)
    const to = diagram.querySelector<HTMLElement>(`.result-seat[data-seat="${line.dataset.to}"]`)
    if (!from || !to) continue
    const a = layoutRect(from)
    const b = layoutRect(to)
    const ax = a.left + a.width / 2 - bounds.left
    const ay = a.top + a.height / 2 - bounds.top
    const bx = b.left + b.width / 2 - bounds.left
    const by = b.top + b.height / 2 - bounds.top
    const distance = Math.hypot(bx - ax, by - ay)
    if (!distance) continue
    const ux = (bx - ax) / distance
    const uy = (by - ay) / distance
    line.setAttribute('x1', String(ax + ux * (a.width / 2 + 3)))
    line.setAttribute('y1', String(ay + uy * (a.height / 2 + 3)))
    line.setAttribute('x2', String(bx - ux * (b.width / 2 + 5)))
    line.setAttribute('y2', String(by - uy * (b.height / 2 + 5)))
  }
}

window.addEventListener('resize', () => {
  document.querySelectorAll<HTMLElement>('.result-diagram').forEach(positionPaymentArrows)
})

function resultTag(label: string, className: string): HTMLElement {
  const tag = document.createElement('span')
  tag.className = `result-tag ${className}`
  tag.textContent = label
  return tag
}

function configureResultActions(finalMatch: boolean): void {
  const exit = ui('btn-result-exit') as HTMLButtonElement
  const continueButton = ui('btn-new-game') as HTMLButtonElement
  exit.hidden = !finalMatch || activeMatchMode !== 'room'
  ;(ui('result-skip') as HTMLButtonElement).disabled = false
  exit.disabled = false
  continueButton.disabled = false
  continueButton.textContent = '>>>'
  continueButton.setAttribute('aria-label', settlementPage + 1 < settlementLabels().length
    ? t('result.nextPage') : t('result.continue'))
}

function clearResultCountdown(): void {
  if (resultCountdown !== null) clearTimeout(resultCountdown)
  resultCountdown = null
  resultCountdownSeconds = 0
}

function renderCountdownLabel(): void {
  ui('btn-new-game').textContent = `>>> (${resultCountdownSeconds})`
}

function startResultCountdown(): void {
  if (activeMatchMode !== 'matchmaking' || resultCountdown !== null) return
  resultCountdownSeconds = 5
  renderCountdownLabel()
  const tick = (): void => {
    resultCountdown = setTimeout(() => {
      resultCountdown = null
      resultCountdownSeconds -= 1
      if (resultCountdownSeconds <= 0) {
        requestHandContinue()
        closeResultOverlay()
        return
      }
      renderCountdownLabel()
      tick()
    }, 1000)
  }
  tick()
}

function closeResultOverlay(): void {
  clearResultCountdown()
  ui('result-overlay').classList.add('hidden')
  ui('result-overlay').classList.remove('is-settlement')
  activeResult = null
  settlementPage = 0
}

function requestHandContinue(): void {
  if ((activeResult?.type === 'hand_result' || activeResult?.type === 'draw_result') &&
      store.handNo < store.totalHands) {
    send({ type: 'continue_hand', hand: store.handNo })
  }
}

function continueFromResult(): void {
  if (settlementPage + 1 < settlementLabels().length) {
    selectSettlementPage(settlementPage + 1)
    return
  }
  finishSettlement()
}

function finishSettlement(): void {
  if (!activeResult) return
  clearResultCountdown()
  if (activeResult.type === 'match_finished') {
    ;(ui('result-skip') as HTMLButtonElement).disabled = true
    if (activeMatchMode === 'room') {
      ;(ui('btn-new-game') as HTMLButtonElement).disabled = true
      ;(ui('btn-result-exit') as HTMLButtonElement).disabled = true
      send({ type: 'return_room' })
    } else {
      closeResultOverlay()
      showLobby()
    }
    return
  }
  requestHandContinue()
  closeResultOverlay()
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function buildOthers(): typeof store.others {
  const result: typeof store.others = {}
  for (const p of store.players) {
    if (p.seat !== store.mySeat) {
      result[p.seat] = {
        seat: p.seat,
        name: p.name,
        is_bot: p.is_bot,
        connected: p.connected !== false,
        score: p.score ?? 0,
        hand_count: 13,
        calls: [],
        river: [],
        pass_count: 0,
        straightTripletCount: 0,
        hasDeclaredWait: false,
      }
    }
  }
  return result
}

function applyScores(raw: unknown): void {
  if (!raw || typeof raw !== 'object') return
  const scores = raw as Record<string, number>
  updateStore({
    players: store.players.map((player) => ({ ...player, score: scores[String(player.seat)] ?? player.score ?? 0 })),
    others: Object.fromEntries(Object.entries(store.others).map(([seat, player]) => [seat, {
      ...player, score: scores[seat] ?? player.score,
    }])),
  })
}

function updatePlayerStatus(seat: number, connected: boolean, isBot?: boolean): void {
  updateStore({
    players: store.players.map((player) => player.seat === seat ? {
      ...player, connected, is_bot: isBot ?? player.is_bot,
    } : player),
    others: {
      ...store.others,
      ...(store.others[seat] ? { [seat]: { ...store.others[seat], connected, is_bot: isBot ?? store.others[seat].is_bot } } : {}),
    },
  })
  render()
}

function callLabel(callType: string): string {
  const labels: Record<string, TranslationKey> = {
    straight_call: 'controls.eat',
    triplet_call: 'controls.pong',
    direct_quad_call: 'controls.exposedKong',
    concealed_quad_declare: 'controls.concealedKong',
    upgraded_quad_declare: 'controls.addedKong',
  }
  return labels[callType] ? t(labels[callType]) : callType
}

function straightTripletCountFrom(m: Record<string, unknown>, fallback: number): number {
  return (m['straight_triplet_count'] as number | undefined) ?? fallback
}

function handCountFromMessage(value: unknown): number | null {
  const count = Number(value)
  return Number.isFinite(count) ? Math.max(0, Math.floor(count)) : null
}

function parseWaitOptions(value: unknown): WaitOption[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item): WaitOption[] => {
    if (!item || typeof item !== 'object') return []
    const raw = item as Record<string, unknown>
    if (typeof raw.discard !== 'string' || !Array.isArray(raw.waits) || typeof raw.outs !== 'number') return []
    return [{
      discard: raw.discard,
      waits: raw.waits.filter((tile): tile is string => typeof tile === 'string'),
      outs: Math.max(0, Math.floor(raw.outs)),
      details: parseTenpaiDetails(raw.details),
    }]
  })
}

function parseTenpaiDetails(value: unknown): TenpaiDetails | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  const waits = (Array.isArray(raw.waits) ? raw.waits : []).flatMap((item): TenpaiWait[] => {
    if (!item || typeof item !== 'object') return []
    const row = item as Record<string, unknown>
    if (typeof row.tile !== 'string') return []
    return [{
      tile: row.tile,
      remaining: Math.max(0, Math.floor(Number(row.remaining) || 0)),
      ron: Math.max(0, Math.floor(Number(row.ron) || 0)),
      tsumo: Math.max(0, Math.floor(Number(row.tsumo) || 0)),
      ron_ok: row.ron_ok === true,
      tsumo_ok: row.tsumo_ok === true,
      tsumo_waived: row.tsumo_waived === true,
    }]
  })
  if (!waits.length) return null
  return {
    pass_count: Math.max(0, Math.floor(Number(raw.pass_count) || 0)),
    declared_wait: raw.declared_wait === true,
    concealed: raw.concealed === true,
    threshold: Math.max(0, Math.floor(Number(raw.threshold) || 0)),
    waits,
  }
}

function parseDeclaredWaitMarks(value: unknown): Record<number, DeclaredWaitMark> {
  const result: Record<number, DeclaredWaitMark> = {}
  if (!value || typeof value !== 'object') return result
  for (const [seat, item] of Object.entries(value as Record<string, unknown>)) {
    if (!item || typeof item !== 'object') continue
    const raw = item as Record<string, unknown>
    const riverIndex = Number(raw.river_index)
    if (typeof raw.tile !== 'string' || !Number.isFinite(riverIndex)) continue
    result[Number(seat)] = { tile: raw.tile, riverIndex }
  }
  return result
}

function lastRiverTile(seat: number): string | null {
  const river = seat === store.mySeat ? store.river : (store.others[seat]?.river ?? [])
  return river[river.length - 1] ?? null
}

function isDiscardClaim(callType: string): boolean {
  return callType === 'straight_call' || callType === 'triplet_call' || callType === 'direct_quad_call'
}

function seatLabel(seat: number): string {
  const dist = (seat - store.mySeat + 4) % 4
  const labels: Record<number, TranslationKey> = { 0: 'seat.self', 1: 'seat.next', 2: 'seat.opposite', 3: 'seat.previous' }
  return labels[dist] ? t(labels[dist]) : t('seat.number', { seat })
}

function actionLabel(action: string): string {
  const keys: Record<string, TranslationKey> = {
    discard: 'controls.discard',
    tsumo: 'controls.tsumo',
    concealed_quad_declare: 'controls.concealedKong',
    upgraded_quad_declare: 'controls.addedKong',
    redraw: 'controls.redraw',
    declare_wait: 'controls.declareWait',
    win: 'controls.win',
    triplet_call: 'controls.pong',
    direct_quad_call: 'controls.exposedKong',
    straight_call: 'controls.eat',
    skip: 'controls.skip',
  }
  return keys[action] ? t(keys[action]) : action
}

function render(): void {
  renderBoard()
  syncTable()
  renderControls()
}

function profileValue(value: number): string {
  return new Intl.NumberFormat(getLocale(), { maximumFractionDigits: 2 }).format(value)
}

function displayFanName(fan: { name_c?: unknown; name_e?: unknown }): string {
  const traditional = String(fan.name_c ?? '')
  if (getLocale() === 'en') return quadTerminology(String(fan.name_e ?? traditional))
  if (getLocale() === 'zh-Hans') {
    return Array.from(traditional, (character) => simplifiedFanCharacters[character] ?? character).join('')
  }
  return traditional
}

function signedRating(tenths: number): string {
  return `${tenths >= 0 ? '+' : ''}${(tenths / 10).toFixed(1)}`
}

function renderProfileSummary(): void {
  const box = ui('profile-box')
  if ((box as HTMLDialogElement).open) renderProfileSection()
}

function appendProfileStat(container: HTMLElement, label: TranslationKey, value: string, detail = ''): void {
  const stat = document.createElement('div')
  stat.className = 'profile-stat'
  const caption = document.createElement('span')
  caption.textContent = t(label)
  const strong = document.createElement('strong')
  strong.textContent = value
  stat.append(caption, strong)
  if (detail) {
    const note = document.createElement('small')
    note.className = 'profile-stat-detail'
    note.textContent = detail
    stat.appendChild(note)
  }
  container.appendChild(stat)
}

function renderProfileTopWin(win: ProfileWin): HTMLElement {
  const row = document.createElement('div')
  row.className = 'profile-top-win'

  const main = document.createElement('div')
  main.className = 'profile-top-win-main'
  const tileRow = renderWinningHand(win)
  tileRow.classList.add('profile-top-win-tiles')
  main.appendChild(tileRow)

  const fanRow = document.createElement('div')
  fanRow.className = 'profile-top-win-fans'
  for (const fan of win.fans ?? []) {
    const tag = document.createElement('span')
    tag.className = 'profile-top-win-fan'
    const name = document.createElement('span')
    name.className = 'profile-top-win-fan-name'
    name.textContent = displayFanName(fan)
    tag.title = name.textContent
    tag.appendChild(name)
    if (Number(fan.value ?? 0) > 0) {
      const value = document.createElement('span')
      const level = Math.min(8, Math.max(1, Math.round(Number(fan.level ?? 1))))
      value.className = `profile-top-win-fan-points fan-level-${level}`
      value.textContent = profileValue(Number(fan.value))
      tag.appendChild(value)
    }
    fanRow.appendChild(tag)
  }
  main.appendChild(fanRow)

  const result = document.createElement('div')
  result.className = 'profile-top-win-result'
  const score = document.createElement('div')
  score.className = 'profile-top-win-score'
  score.textContent = profileValue(win.base_score)
  const tags = document.createElement('div')
  tags.className = 'profile-top-win-tags'
  if (win.overtime) tags.appendChild(resultTag(t('result.overtime'), 'result-tag-overtime'))
  result.append(score, tags)

  row.append(main, result)
  return row
}

function renderProfileTopWins(container: HTMLElement): void {
  const section = document.createElement('section')
  section.className = 'profile-top-wins-section'
  const heading = document.createElement('h3')
  heading.textContent = t('profile.topWinsTitle')
  section.appendChild(heading)
  const wins = (activeProfile?.top_wins ?? []).slice(0, 3)
  if (!wins.length) {
    const empty = document.createElement('p')
    empty.className = 'panel-description'
    empty.textContent = t('profile.topWinsEmpty')
    section.appendChild(empty)
  } else {
    const list = document.createElement('div')
    list.className = 'profile-top-wins'
    for (const win of wins) list.appendChild(renderProfileTopWin(win))
    section.appendChild(list)
  }
  container.appendChild(section)
}

function renderProfileSection(): void {
  const content = ui('profile-content')
  content.innerHTML = ''
  ui('profile-dialog-title').textContent = activeUser?.username ?? t('profile.dialogTitle')
  ui('profile-dialog-rating').textContent = `${t('profile.rating')} ${activeProfile?.rating.toFixed(1) ?? '—'}`

  const emailButton = document.createElement('button')
  emailButton.type = 'button'
  emailButton.className = 'secondary'
  emailButton.hidden = true
  content.append(emailButton)
  void api('/api/account/email').then(status => {
    if (!emailButton.isConnected) return
    emailButton.hidden = false
    emailButton.textContent = status.verified ? t('email.verified') : t('email.verify')
    emailButton.onclick = () => {
      if (status.verified) {
        alert(t('email.locked'))
        return
      }
      if (!status.available) {
        alert(t('email.unavailable'))
        return
      }
      openEmailDialog(false, status.email)
    }
  }).catch(() => undefined)

  if (!activeProfile) {
    const loading = document.createElement('p')
    loading.className = 'panel-description'
    loading.textContent = t('profile.loadingReplay')
    content.appendChild(loading)
    return
  }

  const stats = document.createElement('div')
  stats.className = 'profile-stats'
  appendProfileStat(stats, 'profile.hands', profileValue(activeProfile.hands),
    t('profile.handsDetail', { rounds: profileValue(activeProfile.rounds) }))
  appendProfileStat(stats, 'profile.ronWins', profileValue(activeProfile.ron_wins))
  appendProfileStat(stats, 'profile.tsumoWins', profileValue(activeProfile.tsumo_wins))

  const level = document.createElement('div')
  level.className = 'level-progress'
  const levelTitle = document.createElement('strong')
  levelTitle.textContent = t('profile.level', { level: activeProfile.level })
  const levelDetail = document.createElement('div')
  if (activeProfile.next_level_exp === null) {
    levelDetail.textContent = t('profile.maxLevel', { exp: profileValue(activeProfile.total_exp) })
  } else {
    levelDetail.textContent = t('profile.levelProgress', {
      current: profileValue(activeProfile.total_exp),
      next: profileValue(activeProfile.next_level_exp),
      percent: Math.floor(activeProfile.level_progress * 100),
    })
  }
  const bar = document.createElement('progress')
  bar.max = 1
  bar.value = activeProfile.level_progress
  bar.setAttribute('aria-label', levelTitle.textContent)
  level.append(levelTitle, levelDetail, bar)

  const heading = document.createElement('h3')
  heading.textContent = t('profile.recentMatches')
  const list = document.createElement('div')
  list.id = 'profile-replays'
  if (!activeReplays.length) {
    const empty = document.createElement('p')
    empty.className = 'panel-description'
    empty.textContent = t('profile.noReplays')
    list.appendChild(empty)
  }
  for (const match of activeReplays) {
    const details = document.createElement('details')
    details.className = 'replay-item'
    const summary = document.createElement('summary')
    summary.textContent = `${formatDateTime(match.finished_at)} · ${matchLengthLabel(match.length)} · ${t('profile.rank', { rank: match.rank })} · ${t('profile.score', { score: profileValue(match.score) })}`
    if (match.rating_delta_tenths !== null) summary.textContent += ` · Rating ${signedRating(match.rating_delta_tenths)}`
    const button = document.createElement('button')
    button.className = 'ghost-action'
    button.textContent = t('profile.loadReplay')
    button.onclick = async () => {
      button.disabled = true
      button.textContent = t('profile.loadingReplay')
      try {
        const replay = await api(`/api/replays/${match.id}`)
        const pre = document.createElement('pre')
        pre.textContent = JSON.stringify(replay, null, 2)
        button.replaceWith(pre)
        for (const event of replay.replay ?? []) {
          const proof = event.message?.fairness
          if (!proof) continue
          const link = document.createElement('a')
          link.href = `/fairness.html?view=verify#proof=${encodeURIComponent(JSON.stringify(proof))}`
          link.target = '_blank'
          link.rel = 'noopener noreferrer'
          link.textContent = `${t('fairness.verify')} · ${t('fairness.hand')} ${proof.hand}`
          details.append(link, document.createElement('br'))
        }
      } catch {
        button.disabled = false
        button.textContent = t('profile.loadError')
      }
    }
    details.append(summary, button)
    list.appendChild(details)
  }
  content.append(level, stats)
  renderProfileTopWins(content)
  content.append(heading, list)
}

function closeLobbyPanels(except?: string): void {
  for (const [boxId, buttonId] of [
    ['profile-box', 'profile-btn'], ['achievements-box', 'achievements-btn'], ['fans-box', 'fans-btn'],
  ]) {
    if (boxId === except) continue
    const dialog = ui(boxId) as HTMLDialogElement
    if (dialog.open) dialog.close()
    document.getElementById(buttonId)?.setAttribute('aria-expanded', 'false')
  }
}

function renderAchievements(): void {
  const content = ui('achievements-content')
  content.replaceChildren()
  for (const item of activeAchievements) {
    const row = document.createElement('div')
    row.className = 'achievement-entry'
    const title = document.createElement('strong')
    title.textContent = t(`achievements.${item.id}` as TranslationKey)
    const status = document.createElement('span')
    status.textContent = t(item.claimed_at ? 'achievements.claimed' : item.unlocked_at ? 'achievements.unlocked' : 'achievements.locked')
    const description = document.createElement('p')
    description.textContent = t(`achievements.${item.id}.desc` as TranslationKey)
    row.append(title, status, description)
    if (item.unlocked_at && !item.claimed_at) {
      const button = document.createElement('button')
      button.textContent = t('achievements.claim', { reward: profileValue(item.reward) })
      button.onclick = async () => {
        button.disabled = true
        try {
          const response = await api(`/api/achievements/${item.id}/claim`, { method: 'POST' })
          activeProfile = response.profile as ProfileSummary
          activeAchievements = response.achievements as Achievement[]
          renderAchievements()
          renderProfileSummary()
        } catch (error) {
          button.disabled = false
          status.textContent = formatApiError(error instanceof ApiError ? error.detail : undefined)
        }
      }
      row.appendChild(button)
    }
    content.appendChild(row)
  }
}

let activeFanPersonalStats = true

function renderFanCatalog(): void {
  const content = ui('fans-content')
  const fansBox = ui('fans-box')
  fansBox.classList.remove('is-detail')
  fansBox.classList.toggle('is-public', !activeFanPersonalStats)
  ui('fans-win-filter').closest('label')!.hidden = !activeFanPersonalStats
  if (!activeFanPersonalStats) activeFanWinFilter = 'all'
  content.replaceChildren()
  const levelFilter = ui('fans-level-filter')
  levelFilter.replaceChildren()
  const levels = new Map<number, FanEntry[]>()
  for (const fan of activeFans) levels.set(fan.level, [...(levels.get(fan.level) ?? []), fan])
  const makeLevelButton = (label: string, level: number | null) => {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'ghost-action'
    button.textContent = label
    button.setAttribute('aria-pressed', String(activeFanLevel === level))
    button.addEventListener('click', () => {
      activeFanLevel = level
      renderFanCatalog()
      ;(ui('fans-level-filter').querySelector('[aria-pressed="true"]') as HTMLButtonElement | null)?.focus()
    })
    levelFilter.appendChild(button)
  }
  makeLevelButton(t('fans.levelAll'), null)
  for (const level of [...levels.keys()].sort((a, b) => a - b)) {
    makeLevelButton(t('fans.levelTitle', { level }), level)
  }
  ;(ui('fans-win-filter') as HTMLSelectElement).value = activeFanWinFilter
  let visibleCount = 0
  for (const [level, fans] of [...levels.entries()].sort((a, b) => b[0] - a[0])) {
    if (activeFanLevel !== null && level !== activeFanLevel) continue
    const visibleFans = fans.filter((fan) => matchesFanSearch(fan, activeFanSearch)
      && (activeFanWinFilter === 'all' || (activeFanWinFilter === 'won' ? fan.count > 0 : fan.count === 0)))
    if (!visibleFans.length) continue
    visibleCount += visibleFans.length
    const earned = fans.filter((fan) => fan.count > 0).length
    const ratio = earned / fans.length
    const group = document.createElement('section')
    group.className = `fan-level-group fan-level-${level}`
    const progress = document.createElement('div')
    progress.className = 'fan-level-meter'
    progress.setAttribute('role', 'progressbar')
    progress.setAttribute('aria-label', t('fans.levelTitle', { level }))
    progress.setAttribute('aria-valuemin', '0')
    progress.setAttribute('aria-valuemax', String(fans.length))
    progress.setAttribute('aria-valuenow', String(earned))
    const fill = document.createElement('span')
    fill.className = 'fan-level-fill'
    fill.style.width = `${ratio * 100}%`
    const levelName = document.createElement('strong')
    levelName.textContent = t('fans.levelTitle', { level })
    const levelCount = document.createElement('span')
    levelCount.className = 'fan-level-count'
    levelCount.textContent = `${earned}/${fans.length}`
    const levelSummary = document.createElement('div')
    levelSummary.className = 'fan-level-summary'
    const levelStats = activeFanLevelStats[level] ?? { some: 0, all: 0 }
    const population = document.createElement('div')
    population.className = 'fan-level-player-stats'
    population.textContent = t('fans.levelPlayers', {
      some: fanPlayerPercent(levelStats.some), all: fanPlayerPercent(levelStats.all),
    })
    levelSummary.append(levelCount, population)
    if (activeFanPersonalStats) {
      progress.append(fill, levelName, levelSummary)
    } else {
      progress.removeAttribute('role')
      for (const key of ['aria-valuemin', 'aria-valuemax', 'aria-valuenow']) progress.removeAttribute(key)
      progress.append(levelName)
    }
    const entries = document.createElement('div')
    entries.className = 'fan-level-entries'
    for (const fan of visibleFans) {
      const row = document.createElement('div')
      const overtimeWins = fan.overtime_count ?? 0
      const regularWins = fan.regular_count ?? fan.count - overtimeWins
      const winFrame = !fan.count ? '' : regularWins > 0 ? ' has-regular-wins' : ' overtime-only'
      row.className = `fan-entry fan-level-${fan.level}${winFrame}`
      const header = document.createElement('div')
      header.className = 'fan-entry-header'
      const name = document.createElement('strong')
      name.className = 'fan-name'
      name.textContent = displayFanName(fan)
      const score = document.createElement('span')
      score.className = 'fan-score-tag'
      score.textContent = t('fans.score', { score: profileValue(fan.value) })
      header.append(name)
      row.append(header)
      if (activeFanPersonalStats) {
        const body = document.createElement('div')
        body.className = `fan-entry-body ${fan.count > 0 ? 'has-wins' : 'no-wins'}`
        const count = document.createElement('strong')
        count.className = `fan-count ${fan.count > 0 ? 'has-wins' : 'no-wins'}`
        count.textContent = String(fan.count)
        const breakdown = document.createElement('small')
        breakdown.className = 'fan-count-breakdown'
        breakdown.textContent = t('fans.countBreakdown', { regular: regularWins, overtime: overtimeWins })
        const countLabel = document.createElement('span')
        countLabel.className = 'fan-count-label'
        countLabel.textContent = t('fans.winCount')
        const countHeading = document.createElement('div')
        countHeading.className = 'fan-count-heading'
        countHeading.append(count, countLabel)
        body.append(countHeading, breakdown)
        const footer = document.createElement('div')
        footer.className = 'fan-entry-footer'
        const playerRate = document.createElement('span')
        playerRate.className = 'fan-player-rate'
        playerRate.textContent = t('fans.playerRate', { percent: fanPlayerPercent(fan.players) })
        footer.append(playerRate)
        body.appendChild(footer)
        row.append(body)
      }
      row.append(score)
      appendFanExplanation(row, fan)
      entries.appendChild(row)
    }
    group.append(progress, entries)
    content.appendChild(group)
  }
  if (!visibleCount) {
    const empty = document.createElement('p')
    empty.className = 'fan-no-results'
    empty.textContent = t('fans.noResults')
    content.appendChild(empty)
  }
}

function fanPlayerPercent(playerCount: number): string {
  if (!activeFanPlayerCount || !playerCount) return '0'
  const percent = playerCount * 100 / activeFanPlayerCount
  return percent < 0.01 ? '<0.01' : percent.toFixed(2).replace(/\.?0+$/, '')
}

function displayFanDescription(fan: FanEntry): string {
  const text = getLocale() === 'en'
    ? quadTerminology(fan.desc_e || fan.desc_c || '')
    : (fan.desc_c || fan.desc_e || '')
  if (getLocale() !== 'zh-Hans') return text
  return Array.from(text, (character) => simplifiedFanCharacters[character] ?? character).join('')
}

function appendFanExplanation(content: HTMLElement, fan: FanEntry): void {
  const detail = document.createElement('section')
  detail.className = 'fan-inline-detail'

  const exampleSection = document.createElement('section')
  exampleSection.className = 'fan-detail-section fan-detail-example'
  const exampleTitle = document.createElement('h4')
  exampleTitle.textContent = t('fans.example')
  exampleSection.appendChild(exampleTitle)
  if (fan.example) {
    const tiles = document.createElement('div')
    tiles.className = 'fan-example-tiles'
    for (const tile of sortTiles(fan.example.hand)) tiles.appendChild(makeTile(tile))
    if (fan.example.calls.length) {
      const melds = document.createElement('span')
      melds.className = 'fan-example-calls'
      for (const call of fan.example.calls) melds.appendChild(renderCall(call, { showSource: false }))
      tiles.appendChild(melds)
    }
    if (fan.example.winning_tile) {
      const plus = document.createElement('span')
      plus.className = 'fan-example-plus'
      plus.textContent = '+'
      tiles.append(plus, makeTile(fan.example.winning_tile))
    }
    for (const item of fanExampleTags(fan.example)) {
      const pattern = activeFans.find(candidate => candidate.id === item.id)
      if (!pattern) continue
      const tag = document.createElement('span')
      tag.className = 'fan-example-tag'
      const name = item.id === 501 ? t('fans.selfDraw') : displayFanName(pattern)
      tag.textContent = item.selfDrawn ? `${name}-${t('fans.selfDraw')}` : name
      tiles.appendChild(tag)
    }
    exampleSection.appendChild(tiles)
  } else {
    const empty = document.createElement('p')
    empty.className = 'panel-description'
    empty.textContent = t('fans.exampleUnavailable')
    exampleSection.appendChild(empty)
  }

  const description = document.createElement('section')
  description.className = 'fan-detail-section fan-detail-description'
  const descriptionTitle = document.createElement('h4')
  descriptionTitle.textContent = t('fans.description')
  const descriptionText = document.createElement('p')
  descriptionText.textContent = displayFanDescription(fan)
  description.append(descriptionTitle, descriptionText)

  detail.append(exampleSection, description)
  content.appendChild(detail)
}

async function toggleCatalog(boxId: 'achievements-box' | 'fans-box'): Promise<void> {
  const box = ui(boxId)
  const buttonId = boxId === 'achievements-box' ? 'achievements-btn' : 'fans-btn'
  const opening = !(box as HTMLDialogElement).open
  closeLobbyPanels(opening ? boxId : undefined)
  if (opening) {
    ;(box as HTMLDialogElement).showModal()
  } else {
    (box as HTMLDialogElement).close()
  }
  document.getElementById(buttonId)?.setAttribute('aria-expanded', String(opening))
  if (!opening) return
  const content = ui(boxId === 'achievements-box' ? 'achievements-content' : 'fans-content')
  content.textContent = t('profile.loadingReplay')
  try {
    if (boxId === 'achievements-box') {
      activeAchievements = (await api('/api/achievements')).achievements as Achievement[]
      renderAchievements()
    } else {
      const catalog = await api('/api/fans')
      activeFanPersonalStats = catalog.personal_stats !== false
      activeFans = catalog.fans as FanEntry[]
      activeFanPlayerCount = Number(catalog.player_count ?? 0)
      activeFanLevelStats = (catalog.level_stats ?? {}) as Record<number, FanLevelStats>
      renderFanCatalog()
    }
  } catch {
    content.textContent = t('profile.loadError')
  }
}

async function toggleProfileSection(): Promise<void> {
  const box = ui('profile-box') as HTMLDialogElement
  const opening = !box.open
  closeLobbyPanels(opening ? 'profile-box' : undefined)
  if (opening) box.showModal()
  else box.close()
  ui('profile-btn').setAttribute('aria-expanded', String(opening))
  if (!opening) return
  renderProfileSection()
  try {
    const [profile, replays] = await Promise.all([api('/api/profile'), api('/api/replays')])
    activeProfile = profile as ProfileSummary
    activeReplays = (replays.replays ?? []) as ReplaySummary[]
    renderProfileSummary()
    renderProfileSection()
  } catch {
    renderProfileSection()
    const error = document.createElement('p')
    error.className = 'panel-description'
    error.textContent = t('profile.loadError')
    ui('profile-content').appendChild(error)
  }
}

// ---------------------------------------------------------------------------
// New game button
// ---------------------------------------------------------------------------

document.getElementById('btn-export-log')?.addEventListener('click', () => exportLog())

document.getElementById('log-toggle')?.addEventListener('click', () => {
  const log = ui('log-container')
  const button = ui('log-toggle')
  const opening = !log.classList.contains('is-open')
  log.classList.toggle('is-open', opening)
  button.setAttribute('aria-expanded', String(opening))
  if (opening) ui('log').scrollTop = 0
})

document.getElementById('wait-info-toggle')?.addEventListener('click', () => {
  const panel = ui('wait-info-panel')
  const button = ui('wait-info-toggle')
  const opening = panel.hidden
  panel.hidden = !opening
  button.setAttribute('aria-expanded', String(opening))
  if (opening) {
    setTenpaiPanelOpen(false)
  }
})

document.getElementById('wait-info-close')?.addEventListener('click', () => {
  ui('wait-info-panel').hidden = true
  ui('wait-info-toggle').setAttribute('aria-expanded', 'false')
})

function setTenpaiPanelOpen(open: boolean): void {
  ui('tenpai-info-panel').hidden = !open
  document.getElementById('player-area')?.classList.toggle('tenpai-panel-open', open)
  ui('tenpai-hand-toggle').setAttribute('aria-expanded', String(open))
}

function toggleTenpaiPanel(): void {
  const opening = ui('tenpai-info-panel').hidden
  setTenpaiPanelOpen(opening)
  if (opening) {
    ui('wait-info-panel').hidden = true
    ui('wait-info-toggle').setAttribute('aria-expanded', 'false')
  }
}

document.getElementById('tenpai-hand-toggle')?.addEventListener('click', toggleTenpaiPanel)

document.getElementById('tenpai-info-close')?.addEventListener('click', () => {
  setTenpaiPanelOpen(false)
})

function closeDeclareWaitMode(): void {
  updateStore({ declareWaitMode: false, declareWaitSelection: null })
  render()
}

document.getElementById('declare-wait-cancel')?.addEventListener('click', closeDeclareWaitMode)
document.getElementById('declare-wait-continue')?.addEventListener('click', () => {
  const tile = store.declareWaitSelection
  if (!tile || !store.myTurnOptions.includes('declare_wait')) return
  send({ type: 'self_action', action: 'declare_wait', tile, turn_id: store.turnId ?? undefined })
  updateStore({ declareWaitMode: false, declareWaitSelection: null, myTurnOptions: [], waitOptions: [] })
  render()
})

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || (ui('fans-box') as HTMLDialogElement).open) return
  if (store.declareWaitMode) {
    closeDeclareWaitMode()
    return
  }
  const waitPanel = ui('wait-info-panel')
  if (!waitPanel.hidden) {
    waitPanel.hidden = true
    ui('wait-info-toggle').setAttribute('aria-expanded', 'false')
    ui('wait-info-toggle').focus()
    return
  }
  const tenpaiPanel = ui('tenpai-info-panel')
  if (!tenpaiPanel.hidden) {
    setTenpaiPanelOpen(false)
    ui('tenpai-hand-toggle').focus()
    return
  }
  const log = ui('log-container')
  if (!log.classList.contains('is-open')) return
  log.classList.remove('is-open')
  ui('log-toggle').setAttribute('aria-expanded', 'false')
  ui('log-toggle').focus()
})

ui('result-skip').addEventListener('click', finishSettlement)
ui('btn-new-game').addEventListener('click', continueFromResult)
ui('btn-result-exit').addEventListener('click', () => {
  if (activeMatchMode !== 'room' || activeResult?.type !== 'match_finished') return
  ;(ui('btn-new-game') as HTMLButtonElement).disabled = true
  ;(ui('btn-result-exit') as HTMLButtonElement).disabled = true
  send({ type: 'leave_room' })
})

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

setStatus(message('status.connecting'))
initFairnessFooter()
onMessage(handleMessage)
initActionPreferences(() => {
  applyAutomaticActions()
  render()
})
initKeyboardShortcuts(render)

onLocaleChange(() => {
  applyTranslations()
  ui('lobby-user').textContent = activeUser ? t('lobby.user', { username: activeUser.username }) : ''
  if (authErrorDetail !== undefined) ui('auth-error').textContent = formatApiError(authErrorDetail)
  if (activeRoom) renderRoom(activeRoom)
  renderProfileSummary()
  if ((ui('profile-box') as HTMLDialogElement).open) renderProfileSection()
  if ((ui('achievements-box') as HTMLDialogElement).open) renderAchievements()
  if ((ui('fans-box') as HTMLDialogElement).open) renderFanCatalog()
  render()
  if (activeResult) showSettlement(activeResult)
})

const languageSelect = ui('language-select') as HTMLSelectElement
languageSelect.value = getLocale()
languageSelect.addEventListener('change', () => {
  const next = languageSelect.value
  if (next === 'zh-Hant' || next === 'zh-Hans' || next === 'en') setLocale(next)
})

ui('auth-switch').addEventListener('click', () => {
  showAuth(authMode === 'login' ? 'register' : 'login')
})
window.addEventListener('hashchange', () => showAuth(location.hash === '#register' ? 'register' : 'login', false))
const quiz = ui('registration-quiz') as HTMLDialogElement
const quizContinue = ui('quiz-continue') as HTMLButtonElement
const quizBack = ui('quiz-back') as HTMLButtonElement
const authSubmit = ui('auth-submit') as HTMLButtonElement
const selectedWaits = new Set<string>()
let challengeId = ''
let quizGeneration = 0
showAuth(authMode, false)

function authFailure(error: unknown): void {
  quiz.close()
  authErrorDetail = error instanceof ApiError ? error.detail : undefined
  ui('auth-error').textContent = error instanceof Error ? error.message : t('error.loginFailed')
}

async function askRegistrationQuestion(feedback = ''): Promise<void> {
  const generation = ++quizGeneration
  authSubmit.disabled = true
  quizContinue.disabled = true
  ui('auth-error').textContent = ''
  authErrorDetail = undefined
  try {
    const question: { challenge_id: string; hand: string[]; choices: string[] } =
      await api('/api/auth/registration-question', { method: 'POST' })
    if (generation !== quizGeneration) return
    challengeId = question.challenge_id
    selectedWaits.clear()
    ui('quiz-hand').replaceChildren(...question.hand.map(tile => makeTile(tile)))
    ui('quiz-choices').replaceChildren(...question.choices.map(tile => {
      const button = document.createElement('button')
      button.type = 'button'
      button.setAttribute('aria-pressed', 'false')
      button.appendChild(makeTile(tile))
      button.addEventListener('click', () => {
        if (selectedWaits.has(tile)) selectedWaits.delete(tile)
        else selectedWaits.add(tile)
        button.setAttribute('aria-pressed', String(selectedWaits.has(tile)))
        quizContinue.disabled = selectedWaits.size < 2 || selectedWaits.size > 3
      })
      return button
    }))
    if (!quiz.open) quiz.showModal()
    ui('quiz-error').textContent = feedback
    ui('quiz-choices').querySelector('button')?.focus()
  } catch (error) {
    if (generation === quizGeneration) authFailure(error)
  } finally {
    authSubmit.disabled = false
  }
}

async function signIn(register: boolean): Promise<void> {
  const username = (ui('auth-username') as HTMLInputElement).value
  const password = (ui('auth-password') as HTMLInputElement).value
  authErrorDetail = undefined
  ui('auth-error').textContent = ''
  authSubmit.disabled = true
  quizBack.disabled = quizContinue.disabled = true
  const choices = ui('quiz-choices').querySelectorAll('button')
  choices.forEach(button => { button.disabled = true })
  try {
    const email = (ui('auth-email') as HTMLInputElement).value.trim()
    const extra = register ? { email, language: getLocale(), challenge_id: challengeId, selected_tiles: [...selectedWaits] } : {}
    const result = await api(register ? '/api/auth/register' : '/api/auth/login',
      { method: 'POST', body: JSON.stringify({ username, password, ...extra }) })
    quiz.close()
    activeUser = result.user
    clearAuthHash()
    connectLobby()
  } catch (error) {
    if (register && quiz.open && error instanceof ApiError &&
        (error.detail === 'Incorrect waits' || error.detail === 'Challenge expired')) {
      await askRegistrationQuestion(error.message)
    } else authFailure(error)
  } finally {
    authSubmit.disabled = quizBack.disabled = false
  }
}

quizBack.addEventListener('click', () => quiz.close())
quiz.addEventListener('cancel', event => { if (quizBack.disabled) event.preventDefault() })
quizContinue.addEventListener('click', () => { void signIn(true) })
ui('login-form').addEventListener('submit', (event) => {
  event.preventDefault()
  if (authSubmit.disabled || quiz.open) return
  if (authMode === 'register') void askRegistrationQuestion()
  else void signIn(false)
})
ui('logout-btn').addEventListener('click', async () => {
  await api('/api/auth/logout', { method: 'POST' }).catch(() => undefined)
  window.location.reload()
})
ui('profile-btn').setAttribute('aria-expanded', 'false')
ui('profile-btn').addEventListener('click', () => void toggleProfileSection())
ui('profile-collapse-btn').addEventListener('click', () => closeLobbyPanels())
ui('fans-btn').setAttribute('aria-expanded', 'false')
ui('battle-fans').addEventListener('click', () => void toggleCatalog('fans-box'))
ui('fans-btn').addEventListener('click', () => void toggleCatalog('fans-box'))
ui('fans-search-form').addEventListener('submit', (event) => {
  event.preventDefault()
  activeFanSearch = (ui('fans-search') as HTMLInputElement).value.trim()
  renderFanCatalog()
  ui('fans-content').scrollTop = 0
})
ui('fans-win-filter').addEventListener('change', (event) => {
  activeFanWinFilter = (event.currentTarget as HTMLSelectElement).value as FanWinFilter
  renderFanCatalog()
})
ui('achievements-close').addEventListener('click', () => closeLobbyPanels())
ui('fans-close').addEventListener('click', () => closeLobbyPanels())
for (const [boxId, buttonId] of [
  ['profile-box', 'profile-btn'], ['achievements-box', 'achievements-btn'], ['fans-box', 'fans-btn'],
]) {
  const dialog = ui(boxId) as HTMLDialogElement
  dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close() })
  dialog.addEventListener('close', () => document.getElementById(buttonId)?.setAttribute('aria-expanded', 'false'))
}
document.querySelectorAll<HTMLButtonElement>('.match-choice button').forEach(button => {
  button.onclick = () => send({ type: 'queue_join', length: matchLength(button.dataset.length!) })
})
ui('queue-cancel-btn').onclick = () => {
  if (queuedLength) send({ type: 'queue_leave', length: queuedLength as MatchLength })
}
ui('create-room-btn').onclick = () => send({ type: 'create_room', length: 1, visibility: 'private' })
for (const [trigger, id] of [['join-code-btn', 'join-dialog'], ['fairness-btn', 'fairness-footer']]) {
  const dialog = ui(id) as HTMLDialogElement
  ui(trigger).onclick = () => {
    ui('join-error').textContent = ''
    dialog.showModal()
  }
  dialog.querySelector<HTMLButtonElement>('.dialog-close')!.onclick = () => dialog.close()
}
ui('join-form').onsubmit = event => {
  event.preventDefault()
  ui('join-error').textContent = ''
  send({ type: 'join_room', code: (ui('join-code') as HTMLInputElement).value.trim() })
}
ui('save-config-btn').addEventListener('click', () => {
  send({ type: 'set_room_config', length: matchLength((ui('config-length') as HTMLSelectElement).value),
    bots: {}, no_elimination: (ui('config-no-elimination') as HTMLInputElement).checked,
    overtime: (ui('config-overtime') as HTMLSelectElement).value === 'true' })
})
ui('start-room-btn').addEventListener('click', () => send({ type: 'start_room' }))
ui('leave-room-btn').addEventListener('click', () => send({ type: 'leave_room' }))

void api('/api/me').then((result) => {
  activeUser = result.user
  clearAuthHash()
  connectLobby()
}).catch(() => showAuth(authMode, false))

const emailDialog = ui('account-email-dialog') as HTMLDialogElement
const emailForm = ui('account-email-form') as HTMLFormElement
const emailAddress = ui('account-email-address') as HTMLInputElement
const emailCode = ui('account-email-code') as HTMLInputElement
const recoveryUsername = ui('recovery-username') as HTMLInputElement
const emailSendButton = ui('account-email-send') as HTMLButtonElement
const emailRetryAt = { verify: 0, recover: 0 }
let emailCooldownTimer: number | undefined
let emailActionPending = false
let recoveringPassword = false

function renderEmailSendButton(): void {
  window.clearTimeout(emailCooldownTimer)
  const retryAt = emailRetryAt[recoveringPassword ? 'recover' : 'verify']
  const seconds = Math.max(0, Math.ceil((retryAt - Date.now()) / 1000))
  emailSendButton.disabled = emailActionPending || seconds > 0
  emailSendButton.textContent = seconds > 0 ? t('email.retryIn', { seconds }) : t('email.send')
  if (seconds > 0 && emailDialog.open) {
    emailCooldownTimer = window.setTimeout(renderEmailSendButton, 250)
  }
}

function openEmailDialog(recovery: boolean, email = ''): void {
  recoveringPassword = recovery
  emailForm.reset()
  emailAddress.value = email
  recoveryUsername.value = recovery ? (ui('auth-username') as HTMLInputElement).value : ''
  recoveryUsername.disabled = !recovery
  recoveryUsername.required = recovery
  ui('recovery-username-field').hidden = !recovery
  ui('account-email-title').textContent = recovery ? t('email.recover') : t('email.verify')
  ui('account-email-submit').textContent = recovery ? t('email.reset') : t('email.confirm')
  ui('account-email-status').textContent = ''
  ui('account-email-status').dataset.state = ''
  emailDialog.showModal()
  renderEmailSendButton()
}

async function submitEmailAction(sendCode: boolean): Promise<void> {
  if (emailActionPending || (sendCode && emailSendButton.disabled)) return
  if (!emailAddress.reportValidity() || (recoveringPassword && !recoveryUsername.reportValidity())) return
  const code = emailCode.value.trim()
  const status = ui('account-email-status')
  if (!sendCode && !/^[0-9a-f]{8}$/i.test(code)) {
    status.dataset.state = 'error'
    status.textContent = t('email.invalidCode')
    return
  }
  const recovery = recoveringPassword
  const endpoint = recovery ? (sendCode ? 'recovery/send' : 'recovery/reset') : (sendCode ? 'email/send' : 'email/verify')
  const submitButton = ui('account-email-submit') as HTMLButtonElement
  emailActionPending = true
  submitButton.disabled = true
  renderEmailSendButton()
  try {
    await api('/api/account/' + endpoint, {
      method: 'POST',
      body: JSON.stringify({
        email: emailAddress.value.trim(),
        language: getLocale(),
        ...(recovery ? { username: recoveryUsername.value.trim() } : {}),
        ...(sendCode ? {} : { code }),
      }),
    })
    status.dataset.state = 'success'
    if (sendCode) {
      emailRetryAt[recovery ? 'recover' : 'verify'] = Date.now() + 60_000
      status.textContent = recovery ? t('email.recoverySent') : t('email.sent')
      emailCode.focus()
    } else {
      emailCode.value = ''
      if (recovery) {
        status.textContent = t('email.passwordSent')
      } else {
        emailDialog.close()
        renderProfileSection()
        window.alert(t('email.complete'))
      }
    }
  } catch (error) {
    status.dataset.state = 'error'
    status.textContent = error instanceof Error ? error.message : t('email.failed')
  } finally {
    emailActionPending = false
    submitButton.disabled = false
    renderEmailSendButton()
  }
}

ui('forgot-password').onclick = () => openEmailDialog(true)
ui('account-email-close').onclick = () => emailDialog.close()
ui('account-email-send').onclick = () => { void submitEmailAction(true) }
emailForm.onsubmit = event => {
  event.preventDefault()
  void submitEmailAction(false)
}


initCommunity(() => { void toggleCatalog('fans-box') })
