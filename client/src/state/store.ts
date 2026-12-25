// Local view state — server pushes plus small UI-only selection state

export interface OtherPlayer {
  seat: number
  name: string
  is_bot: boolean
  connected: boolean
  score: number
  hand_count: number
  calls: string[]
  river: (string | null)[]     // null = face-down
  pass_count: number
  straightTripletCount: number
  hasDeclaredWait: boolean
}

export interface PlayerInfo {
  seat: number
  user_id?: number | null
  name: string
  is_bot: boolean
  connected?: boolean
  score?: number
}

export interface WaitOption {
  discard: string
  waits: string[]
  outs: number
  details: TenpaiDetails | null
}

export interface TenpaiWait {
  tile: string
  remaining: number
  ron: number
  tsumo: number
  ron_ok: boolean
  tsumo_ok: boolean
  tsumo_waived: boolean
}

export interface TenpaiDetails {
  pass_count: number
  declared_wait: boolean
  concealed: boolean
  threshold: number
  waits: TenpaiWait[]
}

export interface DeclaredWaitMark {
  tile: string
  riverIndex: number
}

export interface GameStore {
  phase: 'connecting' | 'lobby' | 'playing' | 'ended'
  mySeat: number
  myName: string
  players: PlayerInfo[]

  // My state
  hand: string[]
  calls: string[]
  river: (string | null)[]
  pass_count: number
  canDiscardFaceDown?: boolean
  straightTripletCount: number
  hasDeclaredWait: boolean

  // Others (indexed by seat)
  others: Record<number, OtherPlayer>

  wallCount: number
  overtimeActive: boolean
  overtimeSummary: { winnerSeat: number; tile: string; score: number } | null
  currentSeat: number
  awaitingClaims: boolean
  dealer: number
  handNo: number
  totalHands: number

  // Turn options
  myTurnOptions: string[]
  winScore: number | null
  concealedQuadTiles: string[]
  upgradedQuadTiles: string[]
  waitOptions: WaitOption[]
  tenpaiDetails: TenpaiDetails | null
  declaredWaitMarks: Record<number, DeclaredWaitMark>
  drawnTile: string | null
  turnId: number | null
  turnDeadlineAt: number | null

  // Local declare-wait selection UI (not a server game state)
  declareWaitMode: boolean
  declareWaitSelection: string | null

  // Claim window
  claimOptions: string[]
  claimTile: string | null
  claimFromSeat: number | null
  claimWindowId: number | null
  claimDeadlineAt: number | null
  timeCardsRemaining: number

  // Result
  lastResult: unknown | null

  // river tile indices (per seat) that were claimed by another player
  calledRiverTiles: Record<number, number[]>
  lastDiscard: { seat: number; riverIndex: number; tile: string | null } | null
}

export const store: GameStore = {
  phase: 'connecting',
  mySeat: 0,
  myName: 'Guest',
  players: [],
  hand: [],
  calls: [],
  river: [],
  pass_count: 0,
  straightTripletCount: 0,
  hasDeclaredWait: false,
  others: {},
  wallCount: 0,
  overtimeActive: false,
  overtimeSummary: null,
  currentSeat: 0,
  awaitingClaims: false,
  dealer: 0,
  handNo: 1,
  totalHands: 1,
  myTurnOptions: [],
  winScore: null,
  concealedQuadTiles: [],
  upgradedQuadTiles: [],
  waitOptions: [],
  tenpaiDetails: null,
  declaredWaitMarks: {},
  drawnTile: null,
  turnId: null,
  turnDeadlineAt: null,
  declareWaitMode: false,
  declareWaitSelection: null,
  claimOptions: [],
  claimTile: null,
  claimFromSeat: null,
  claimWindowId: null,
  claimDeadlineAt: null,
  timeCardsRemaining: 2,
  lastResult: null,
  calledRiverTiles: {},
  lastDiscard: null,
}

export function updateStore(partial: Partial<GameStore>): void {
  Object.assign(store, partial)
}
