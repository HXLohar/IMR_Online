import { t, type TranslationKey } from '../i18n'
import { sortTiles } from '../tiles'
import { renderCall } from './call'
import { makeTile } from './tile'

interface WinningHand {
  hand?: string[]
  calls?: string[]
  winning_tile?: string
  win_type?: string
  special_win_tags?: string[]
  fans?: { id?: number }[]
}

// Profile and leaderboard share tile order, winning-tile separation and labels.
export function renderWinningHand(win: WinningHand): HTMLElement {
  const row = document.createElement('div')
  row.className = 'winning-hand result-hand-tiles'
  const hand = [...(win.hand ?? [])]
  const winning = win.winning_tile || hand[hand.length - 1] || ''
  const index = hand.lastIndexOf(winning)
  if (index >= 0) hand.splice(index, 1)
  for (const tile of sortTiles(hand)) row.append(makeTile(tile))
  for (const call of win.calls ?? []) row.append(renderCall(call, { showSource: false }))
  if (winning) {
    const completion = document.createElement('span')
    completion.className = 'winning-hand-completion'
    const plus = document.createElement('span')
    plus.className = 'result-hand-plus'; plus.textContent = '+'
    const tile = makeTile(winning); tile.classList.add('winning')
    completion.append(plus, tile)
    const labels = document.createElement('span'); labels.className = 'winning-hand-labels'
    const label = (key: TranslationKey, special = false) => {
      const tag = document.createElement('span')
      tag.className = `result-tag ${special ? 'result-tag-special-win' : 'result-tag-win-type'}`
      tag.textContent = t(key); labels.append(tag)
    }
    label(win.win_type === 'tsumo' ? 'result.tsumo' : 'result.ron')
    const special = new Set(win.special_win_tags ?? [])
    const fanTags: Record<number, string> = { 407: 'after_quad', 408: 'robbing_quad', 409: 'last_tile' }
    for (const fan of win.fans ?? []) {
      const tag = fanTags[Number(fan.id)]
      if (tag) special.add(tag)
    }
    const keys: Record<string, TranslationKey> = { after_quad: 'result.afterQuad', robbing_quad: 'result.robbingQuad', last_tile: 'result.lastTile' }
    for (const tag of special) if (keys[tag]) label(keys[tag], true)
    completion.append(labels); row.append(completion)
  }
  return row
}
