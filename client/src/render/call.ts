import { t, type TranslationKey } from '../i18n'
import { makeTile } from './tile'

function parseTilesFromCallStr(callStr: string): string[] {
  const inner = callStr.replace(/[\[\]]/g, '').replace('*', '')
  return inner.match(/(?:Wh|[1-9][bcdBCD]|[ESWNRG])/g) ?? [inner]
}

export function parseCallDisplay(callStr: string): { kind: string; source: string; claimedIndex: number; tiles: string[] } {
  const parts = callStr.split('|')
  if (parts.length >= 4) {
    return { kind: parts[0], source: parts[1], claimedIndex: Number(parts[2]), tiles: parseTilesFromCallStr(parts.slice(3).join('|')) }
  }
  if (parts.length >= 3) {
    return { kind: parts[0], source: parts[1], claimedIndex: -1, tiles: parseTilesFromCallStr(parts.slice(2).join('|')) }
  }
  return {
    kind: callStr.includes('*') ? 'concealed_quad_declare' : 'open',
    source: '', claimedIndex: -1, tiles: parseTilesFromCallStr(callStr),
  }
}

export function renderCall(callStr: string, { translate = t, concealKongEnds = false, showSource = true } = {}): HTMLElement {
  const call = parseCallDisplay(callStr)
  const concealed = call.kind === 'concealed_quad_declare'
  const group = document.createElement('div')
  group.className = `call-group ${concealed ? 'concealed-call' : 'open-call'}`
  const row = document.createElement('div')
  row.className = 'call-tiles'
  call.tiles.forEach((tile, i) => {
    const faceDown = concealKongEnds && concealed && call.tiles.length === 4 && (i === 0 || i === 3)
    row.appendChild(makeTile(faceDown ? null : tile, i === call.claimedIndex ? ['claimed-tile'] : []))
  })
  group.appendChild(row)
  if (showSource && call.source) {
    const source = document.createElement('div')
    source.className = 'call-source'
    source.textContent = localizeCallSource(call.source, translate)
    group.appendChild(source)
  }
  return group
}

function localizeCallSource(source: string, translate: typeof t): string {
  const [base, suffix] = source.split(' + ')
  const actionKeys: Record<string, TranslationKey> = {
    '吃': 'controls.eat', '碰': 'controls.pong', '明槓': 'controls.exposedKong',
    '明杠': 'controls.exposedKong', Chow: 'controls.eat', Pong: 'controls.pong', 'Open kong': 'controls.exposedKong',
    '暗槓': 'controls.concealedKong', '暗杠': 'controls.concealedKong', 'Concealed kong': 'controls.concealedKong',
    '補槓': 'controls.addedKong', '补杠': 'controls.addedKong', 'Added kong': 'controls.addedKong',
  }
  const relationKeys: Record<string, TranslationKey> = {
    '上家': 'seat.previous', '下家': 'seat.next', '對家': 'seat.opposite', '对家': 'seat.opposite',
    'Previous player': 'seat.previous', 'Next player': 'seat.next', Opponent: 'seat.opposite',
  }
  const parts = base.split('-')
  const actionKey = actionKeys[parts[0]]
  const relationKey = relationKeys[parts.slice(1).join('-')]
  let localized = actionKey ? translate(actionKey) : base
  if (relationKey) localized += `-${translate(relationKey)}`
  if (suffix) localized += ` + ${translate('controls.addedKong')}`
  return localized
}

function callSourceLabel(callType: string, seat: number, fromSeat: number, translate: typeof t): string {
  if (callType === 'concealed_quad_declare') return translate('controls.concealedKong')
  if (callType === 'upgraded_quad_declare') return translate('controls.addedKong')
  const name: Record<string, TranslationKey> = {
    straight_call: 'controls.eat', triplet_call: 'controls.pong', direct_quad_call: 'controls.exposedKong',
  }
  const relation: Record<number, TranslationKey> = { 1: 'seat.next', 2: 'seat.opposite', 3: 'seat.previous' }
  const dist = (fromSeat - seat + 4) % 4
  return `${name[callType] ? translate(name[callType]) : callType}-${translate(relation[dist] ?? 'seat.number', { seat: fromSeat })}`
}

export function makeCallStr(callType: string, tiles: string[], seat: number, fromSeat: number, claimedTile: string | null, translate = t): string {
  const source = callSourceLabel(callType, seat, fromSeat, translate)
  const ordered = [...tiles]
  let claimedIndex = -1

  if (callType === 'straight_call' && claimedTile) {
    const rest = ordered.filter(t => t !== claimedTile).sort(tileCompare)
    ordered.splice(0, ordered.length, claimedTile, ...rest)
    claimedIndex = 0
  } else if ((callType === 'triplet_call' || callType === 'direct_quad_call') && claimedTile) {
    const dist = (fromSeat - seat + 4) % 4
    claimedIndex = dist === 3 ? 0 : dist === 2 ? 1 : ordered.length - 1
  }

  return `${callType}|${source}|${claimedIndex}|[${ordered.join('')}]`
}

export function replaceTripletWithUpgradedQuad(calls: string[], tiles: string[], translate = t): string[] {
  const tile = tiles[0]
  const next = [...calls]
  const idx = next.findIndex(c => c.startsWith('triplet_call|') && parseTiles(c).every(t => t === tile))
  const oldParts = idx >= 0 ? next[idx].split('|') : []
  const addedKong = translate('controls.addedKong')
  const label = idx >= 0 ? `${next[idx].split('|')[1]} + ${addedKong}` : addedKong
  const claimedIndex = oldParts.length >= 4 ? oldParts[2] : '-1'
  const call = `upgraded_quad_declare|${label}|${claimedIndex}|[${tiles.join('')}]`
  if (idx >= 0) next[idx] = call
  else next.push(call)
  return next
}

function parseTiles(callStr: string): string[] {
  const parts = callStr.split('|')
  const inner = parts.slice(parts.length >= 4 ? 3 : 2).join('|').replace(/[\[\]]/g, '')
  return inner.match(/(?:Wh|[1-9][bcdBCD]|[ESWNRG])/g) ?? []
}

function tileCompare(a: string, b: string): number {
  return tileRank(a) - tileRank(b)
}

function tileRank(tile: string): number {
  const suit = tile.match(/[bcd]$/)?.[0] ?? tile
  const suitRank: Record<string, number> = { c: 0, d: 10, b: 20, E: 30, S: 31, W: 32, N: 33, Wh: 34, G: 35, R: 36 }
  const value = Number(tile[0])
  return (suitRank[suit] ?? suitRank[tile] ?? 99) + (Number.isFinite(value) ? value : 0)
}
