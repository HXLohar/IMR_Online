import { SORT_KEY } from './tiles'

export type Tile = string | null
export type Meld = { kind: string; tile: string; source: number; start: string }
export type Seat = { hand: Tile[]; river: Tile[]; calls: Meld[] }
export type BoardFile = { version: 1; phase: number; round: number; drawnTile: Tile; seats: Seat[] }

export const tileTypes = Object.keys(SORT_KEY)
export const handSize = 13
export const deckSize = 136
export const maxRound = deckSize
const meldKinds = ['straight_call', 'triplet_call', 'direct_quad_call', 'upgraded_quad_declare', 'concealed_quad_declare']

export function meldTiles({ kind, tile, start }: Meld): string[] {
  if (kind === 'straight_call') {
    return [0, 1, 2].map(offset => String(Number(start[0]) + offset) + start[1])
  }
  return Array<string>(kind === 'triplet_call' ? 3 : 4).fill(tile)
}

export function remainingTiles(
  seats: Seat[],
  drawnTile: Tile,
  { omitCall, omitRivers = false }: { omitCall?: { seat: number; index: number }; omitRivers?: boolean } = {},
): Map<string, number> {
  const counts = new Map(tileTypes.map(tile => [tile, 4]))
  function take(tile: Tile): void {
    if (tile !== null) counts.set(tile, counts.get(tile)! - 1)
  }
  take(drawnTile)
  seats.forEach((player, seat) => {
    player.hand.forEach(take)
    if (!omitRivers) player.river.forEach(take)
    player.calls.forEach((meld, index) => {
      if (omitCall?.seat !== seat || omitCall.index !== index) meldTiles(meld).forEach(take)
    })
  })
  return counts
}

export function sampleTiles(counts: Map<string, number>, size: number): string[] {
  const bag = [...counts].flatMap(([tile, count]) => Array<string>(count).fill(tile))
  if (bag.length < size) throw new Error('可用牌張不足。')
  return Array.from({ length: size }, () => {
    const index = Math.floor(Math.random() * bag.length)
    const tile = bag[index]
    bag[index] = bag[bag.length - 1]
    bag.pop()
    return tile
  })
}

export function riverSizes(seats: Seat[], round: number, phase: number): number[] {
  // Claim turns add discards without an ordinary draw.
  const sizes = seats.map((_, seat) => round - 1 + Number(phase > 0 && seat <= phase))
  seats.forEach((player, seat) => {
    for (const meld of player.calls) {
      if (meld.kind === 'concealed_quad_declare') continue
      const from = (seat + meld.source) % 4
      sizes[from]--
      sizes[seat]++
    }
  })
  if (sizes.some(size => size < 0) || (phase > 0 && sizes[phase] === 0)) {
    throw new Error('巡數與鳴牌或最新棄牌不相容，請調高巡數。')
  }
  return sizes
}

export function riverPosition(seat: number, index: number, count: number): { row: number; column: number } {
  if (seat === 0) return { row: Math.floor(index / 7) + 1, column: index % 7 + 1 }
  if (seat === 2) return { row: Math.ceil(count / 7) - Math.floor(index / 7), column: 7 - index % 7 }
  // Keep the table width fixed by deepening the side rivers when they exceed four columns.
  const depth = Math.max(4, Math.ceil(count / 4))
  return seat === 3
    ? { row: index % depth + 1, column: 4 - Math.floor(index / depth) }
    : { row: depth - index % depth, column: Math.floor(index / depth) + 1 }
}

export function randomRivers(seats: Seat[], drawnTile: Tile, round: number, phase: number): Tile[][] {
  const sizes = riverSizes(seats, round, phase)
  const counts = remainingTiles(seats, drawnTile, { omitRivers: true })
  const latest = phase > 0 ? seats[phase].river.slice(-1)[0] ?? null : null
  if (latest !== null) {
    counts.set(latest, counts.get(latest)! - 1)
    sizes[phase]--
  }
  const total = sizes.reduce((sum, count) => sum + count, 0)
  const reserve = seats.reduce((sum, player) => {
    const known = player.hand.filter(tile => tile !== null).length
    return sum + Math.max(player.hand.length, handSize - 3 * player.calls.length) - known
  }, 0) + Number(phase === 0 && drawnTile === null)
  if ([...counts.values()].reduce((sum, count) => sum + count, 0) < total + reserve) {
    throw new Error('剩餘牌張不足以填滿這個巡數的牌河，請調低巡數。')
  }
  const tiles = sampleTiles(counts, total)
  const rivers: Tile[][] = sizes.map(size => tiles.splice(0, size))
  if (latest !== null) rivers[phase].push(latest)
  return rivers
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isTile(value: unknown): value is Tile {
  return value === null || (typeof value === 'string' && tileTypes.includes(value))
}

function isMeld(value: unknown): value is Meld {
  if (!isRecord(value)) return false
  const { kind, tile, source, start } = value
  if (typeof kind !== 'string' || !meldKinds.includes(kind) || !isTile(tile) || tile === null ||
      (source !== 1 && source !== 2 && source !== 3) || typeof start !== 'string') return false
  if (kind !== 'straight_call') return true
  return /^[1-7][bcd]$/.test(start) && meldTiles({ kind, tile, source, start }).includes(tile)
}

function isSeat(value: unknown): value is Seat {
  return isRecord(value) &&
    Array.isArray(value.hand) && value.hand.length <= deckSize && value.hand.every(isTile) &&
    Array.isArray(value.river) && value.river.length <= deckSize && value.river.every(isTile) &&
    Array.isArray(value.calls) && value.calls.length <= Math.floor(deckSize / 3) && value.calls.every(isMeld)
}

export function validRound(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= maxRound
}

export function readBoardFile(json: string): BoardFile {
  const value: unknown = JSON.parse(json)
  if (!isRecord(value)) throw new Error('盤面格式無效。')
  const { version, phase, round, drawnTile, seats } = value
  if (version !== 1 || typeof phase !== 'number' || ![0, 1, 2, 3].includes(phase) ||
      !validRound(round) || !isTile(drawnTile) || !Array.isArray(seats) || seats.length !== 4 || !seats.every(isSeat)) {
    throw new Error('盤面格式無效或版本不支援。')
  }
  if (seats[0].hand.length > handSize || seats[0].hand.includes(null)) {
    throw new Error('自家手牌最多 13 張，且必須為正面牌。')
  }
  if ([...remainingTiles(seats, drawnTile).values()].some(count => count < 0)) {
    throw new Error('盤面中有同一牌種超過四張。')
  }
  return { version, phase, round, drawnTile, seats }
}
