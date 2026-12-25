import type { GameStore } from '../state/store'
import { parseCallDisplay } from './call'

export interface TableTile { id: string; tile: string | null; x: number; z: number; angle: number; standing: boolean; highlight: boolean }
export function tableSummary(s: GameStore) {
  return {
    remaining: `${s.overtimeActive ? '+' : ''}${s.wallCount}`,
    scores: [0, 1, 2, 3].map(relative => {
      const seat = (s.mySeat + relative) % 4
      const score = s.players.find(p => p.seat === seat)?.score ?? s.others[seat]?.score ?? 0
      return new Intl.NumberFormat('en-US').format(score)
    }),
  }
}
export function tableTiles(s: GameStore): TableTile[] {
  const tiles: TableTile[] = []
  for (let relative = 0; relative < 4; relative++) {
    const seat = (s.mySeat + relative) % 4
    const angle = relative * Math.PI / 2
    const place = (id: string, tile: string | null, x: number, z: number, standing = false, highlight = false, extra = 0) => {
      tiles.push({ id: `${seat}:${id}`, tile, x: x * Math.cos(angle) + z * Math.sin(angle), z: z * Math.cos(angle) - x * Math.sin(angle), angle: angle + extra, standing, highlight })
    }
    const river = relative === 0 ? s.river : s.others[seat]?.river ?? []
    const columns = 6
    river.forEach((tile, i) => {
      if (s.calledRiverTiles[seat]?.includes(i)) return
      place(`river:${i}`, tile, ((i % columns) - (columns - 1) / 2) * .60, 2.25 + Math.floor(i / columns) * Math.min(.82, 3.7 / Math.max(1, Math.ceil(river.length / columns) - 1)), false, s.lastDiscard?.seat === seat && s.lastDiscard.riverIndex === i, s.declaredWaitMarks[seat]?.riverIndex === i ? Math.PI / 2 : 0)
    })
    const calls = relative === 0 ? s.calls : s.others[seat]?.calls ?? []
    calls.forEach((call, group) => {
      const parsed = parseCallDisplay(call)
      parsed.tiles.forEach((tile, i) => place(`call:${group}:${i}`, tile, -4.8 + group * 2.35 + i * .57, 5.8, false, false, parsed.claimedIndex === i ? Math.PI / 2 : 0))
    })
    if (relative) {
      const count = Math.max(0, s.others[seat]?.hand_count ?? 0)
      for (let i = 0; i < count; i++) place(`back:${i}`, null, (i - (count - 1) / 2) * .57, 7, true)
    }
  }
  return tiles
}
