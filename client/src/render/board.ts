import { store } from '../state/store'
import type { TenpaiDetails } from '../state/store'
import { sortTiles } from '../tiles'
import { onLocaleChange, resolveMessage, t, type LocalizedMessage, type TranslationKey } from '../i18n'
import { renderCall } from './call'
import { makeTile } from './tile'
export { makeTile } from './tile'

function el(id: string): HTMLElement {
  return document.getElementById(id) as HTMLElement
}

function clearEl(id: string): void {
  el(id).innerHTML = ''
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

export function renderBoard(): void {
  const board = el('board')
  board.dataset.currentSeat = String(store.currentSeat)
  el('wall-counter').textContent = t('board.wall', { count: store.wallCount })
  const overtimeIndicator = el('overtime-indicator')
  overtimeIndicator.hidden = !store.overtimeActive || !store.overtimeSummary
  if (store.overtimeSummary) {
    overtimeIndicator.textContent = t('board.overtimeSummary', {
      winner: seatLabel(store.overtimeSummary.winnerSeat),
      tile: store.overtimeSummary.tile,
      score: store.overtimeSummary.score,
      count: store.wallCount,
    })
  }

  const current = playerAt(store.currentSeat)
  const curName = current?.name ?? t('seat.number', { seat: store.currentSeat })
  el('round-label').textContent = t('board.round', { hand: store.handNo, total: store.totalHands, dealer: seatLabel(store.dealer) })
  el('current-seat-label').textContent = store.awaitingClaims
    ? t('board.awaitingClaims')
    : t('board.currentTurn', { seat: seatLabel(store.currentSeat), name: curName })
  renderDeadline()

  const badge = el('declare-wait-badge') as HTMLElement
  badge.style.display = store.hasDeclaredWait ? 'inline' : 'none'

  const positions = [
    { section: 'opp-top', river: 'river-2', calls: 'calls-2', hand: 'hand-2', relative: 2 },
    { section: 'opp-left', river: 'river-3', calls: 'calls-3', hand: 'hand-3', relative: 3 },
    { section: 'opp-right', river: 'river-1', calls: 'calls-1', hand: 'hand-1', relative: 1 },
  ]
  for (const position of positions) {
    const seat = (store.mySeat + position.relative) % 4
    const section = el(position.section)
    section.dataset.seat = String(seat)
    section.classList.toggle('is-active-turn', seat === store.currentSeat)
    const player = playerAt(seat)
    section.classList.toggle('has-calls', Boolean(store.others[seat]?.calls.length))
    const declaredWait = Boolean(player?.hasDeclaredWait)
    section.classList.toggle('has-declared-wait', declaredWait)
    const waitBadge = section.querySelector('.wait-status-badge') as HTMLElement | null
    if (waitBadge) waitBadge.hidden = !declaredWait
    renderPlayerInfo(section, seat, seatLabel(seat))
    renderRiver(seat, position.river)
    renderCalls(seat, position.calls)
    renderOpponentHand(seat, position.hand)
  }

  const playerArea = el('player-area')
  playerArea.dataset.seat = String(store.mySeat)
  playerArea.classList.toggle('is-active-turn', store.mySeat === store.currentSeat)
  playerArea.classList.toggle('has-declared-wait', store.hasDeclaredWait)
  renderPlayerInfo(playerArea, store.mySeat, t('seat.self'))
  renderWaitInfo()
  renderTenpaiDetails()
  renderRiver(store.mySeat, 'river-0')
  renderLatestDiscard()
  renderHand()
  renderDeclareWaitPanel()
}

function renderWaitInfo(): void {
  const toggle = el('wait-info-toggle') as HTMLButtonElement
  const panel = el('wait-info-panel')
  const body = el('wait-info-body')
  const hasOptions = store.waitOptions.length > 0
  toggle.hidden = !hasOptions
  if (!hasOptions) {
    panel.hidden = true
    toggle.setAttribute('aria-expanded', 'false')
    body.replaceChildren()
    return
  }

  body.replaceChildren()
  for (const option of store.waitOptions) {
    const row = document.createElement('div')
    row.className = 'wait-info-row'
    row.textContent = t('board.waitInfoRow', {
      discard: option.discard,
      waits: option.waits.join('/'),
      outs: option.outs,
    })
    body.appendChild(row)
  }
}

function renderTenpaiDetails(): void {
  const toggle = el('tenpai-info-toggle') as HTMLButtonElement
  const handToggle = el('tenpai-hand-toggle') as HTMLButtonElement
  const panel = el('tenpai-info-panel')
  const body = el('tenpai-info-body')
  const details = store.tenpaiDetails
  const hasDetails = Boolean(details && details.waits.length)
  toggle.hidden = !hasDetails
  handToggle.hidden = !hasDetails
  if (!hasDetails || !details) {
    panel.hidden = true
    el('player-area').classList.remove('tenpai-panel-open')
    toggle.setAttribute('aria-expanded', 'false')
    handToggle.setAttribute('aria-expanded', 'false')
    body.replaceChildren()
    return
  }

  body.replaceChildren()
  appendTenpaiInfo(body, details, true, true)
}

function appendTenpaiInfo(container: HTMLElement, details: TenpaiDetails, showDeclared: boolean, showRequirement = true): void {
  if (showRequirement) {
    const requirement = document.createElement('div')
    requirement.className = 'tenpai-requirement'
    requirement.textContent = t('board.tenpaiRequirement', { threshold: details.threshold })
    const pass = document.createElement('span')
    pass.className = `tenpai-pass${details.pass_count > 0 ? ' is-checked' : ''}`
    pass.textContent = `${details.pass_count > 0 ? '✓ ' : ''}${t('board.tenpaiPassUsed')}`
    requirement.appendChild(pass)
    if (showDeclared && details.declared_wait) {
      const declared = document.createElement('span')
      declared.className = 'tenpai-declared'
      declared.textContent = t('board.tenpaiDeclared')
      requirement.appendChild(declared)
    }
    container.appendChild(requirement)
  }

  for (const wait of details.waits) {
    const row = document.createElement('div')
    const valid = wait.ron_ok || wait.tsumo_ok
    row.className = `tenpai-wait ${valid ? 'is-valid' : 'is-insufficient'}`
    row.appendChild(makeTile(wait.tile, ['small-tile']))
    const info = document.createElement('div')
    info.className = 'tenpai-wait-info'
    const remaining = document.createElement('span')
    remaining.className = 'tenpai-remaining'
    remaining.textContent = t('board.tenpaiRemaining', { count: wait.remaining })
    const ron = document.createElement('span')
    ron.className = `tenpai-score ${wait.ron_ok ? 'is-ok' : 'is-no'}`
    ron.textContent = t('board.tenpaiRon', { score: wait.ron })
    if (!wait.ron_ok) ron.append(document.createTextNode(` ${t('board.tenpaiInsufficient')}`))
    const tsumo = document.createElement('span')
    tsumo.className = `tenpai-score ${wait.tsumo_ok ? 'is-ok' : 'is-no'}`
    tsumo.textContent = t('board.tenpaiTsumo', { score: wait.tsumo })
    if (!wait.tsumo_ok) {
      tsumo.append(document.createTextNode(` ${t('board.tenpaiInsufficient')}`))
    } else if (wait.tsumo_waived) {
      tsumo.append(document.createTextNode(` ${t('board.tenpaiConcealedTsumo')}`))
    }
    info.append(remaining, ron, tsumo)
    row.appendChild(info)
    container.appendChild(row)
  }
}

function renderRiver(seat: number, riverId: string): void {
  const riverEl = el(riverId)
  riverEl.replaceChildren()
  const tiles = document.createElement('div')
  tiles.className = 'river-tiles'
  riverEl.appendChild(tiles)
  const river = seat === store.mySeat
    ? store.river
    : (store.others[seat]?.river ?? [])
  const calledIdxs = store.calledRiverTiles[seat] ?? []
  const declaredMark = store.declaredWaitMarks[seat]

  river.forEach((t, i) => {
    if (calledIdxs.includes(i)) {
      const slot = document.createElement('div')
      slot.className = 'river-slot'
      if (declaredMark?.riverIndex === i) slot.classList.add('declared-wait-slot')
      tiles.appendChild(slot)
      return
    }
    const tileEl = makeTile(t, ['small-tile'])
    if (declaredMark?.riverIndex === i) tileEl.classList.add('declared-wait-tile')
    tiles.appendChild(tileEl)
  })

  // Long rivers grow instead of scrolling: our river and the opposite river
  // grow away from the table centre (4th row), while side rivers widen so the
  // rotated 6th row is not clipped.
  const columns = riverId === 'river-0' || riverId === 'river-2' ? 7 : 4
  const rows = Math.ceil(river.length / columns)
  const isLong = riverId === 'river-0' || riverId === 'river-2' ? rows > 3 : rows > 5
  riverEl.classList.toggle('is-long', isLong)
  riverEl.dataset.rows = String(rows)
}

function renderCalls(seat: number, callsId: string): void {
  clearEl(callsId)
  const calls = seat === store.mySeat ? store.calls : (store.others[seat]?.calls ?? [])
  const target = el(callsId)
  target.classList.toggle('has-quad', calls.some((call) => call.includes('quad')))
  // The two side players stack melds bottom-to-top, so their newest call is
  // displayed at the top and call #1 at the bottom.
  const ordered = callsId === 'calls-1' || callsId === 'calls-3' ? [...calls].reverse() : calls

  for (const callStr of ordered) {
    target.appendChild(renderCall(callStr, { showSource: false }))
  }
}

function renderOpponentHand(seat: number, handId: string): void {
  const hand = el(handId)
  hand.replaceChildren()
  const player = playerAt(seat)
  const count = Math.max(0, player?.hand_count ?? 0)
  const tiles = document.createElement('div')
  tiles.className = 'opponent-hand-tiles'
  for (let i = 0; i < count; i += 1) tiles.appendChild(makeTile(null, ['small-tile', 'opponent-back']))
  hand.appendChild(tiles)
}

function renderLatestDiscard(): void {
  const latest = el('latest-discard')
  latest.replaceChildren()
  const discard = store.lastDiscard
  latest.classList.toggle('has-discard', Boolean(discard))
  if (!discard) return
  const tile = makeTile(discard.tile, ['latest-tile'])
  tile.ariaLabel = discard.tile ? `${seatLabel(discard.seat)} ${discard.tile}` : `${seatLabel(discard.seat)} ${t('board.tile.faceDown')}`
  latest.appendChild(tile)
}

function playerAt(seat: number): { name?: string; score?: number; connected?: boolean; is_bot?: boolean; hand_count?: number; hasDeclaredWait?: boolean } | undefined {
  if (seat === store.mySeat) {
    const mine = store.players.find((p) => p.seat === seat)
    return { name: mine?.name ?? store.myName, score: mine?.score ?? 0, connected: true, is_bot: mine?.is_bot, hand_count: store.hand.length, hasDeclaredWait: store.hasDeclaredWait }
  }
  return store.others[seat]
}

function renderPlayerInfo(section: HTMLElement, seat: number, relation: string): void {
  const player = playerAt(seat)
  const name = section.querySelector('.player-name') as HTMLElement
  const details = section.querySelector('.player-details') as HTMLElement
  name.textContent = player?.name ?? t('seat.waiting')
  if (!player) { details.textContent = relation; return }
  const connection = player.is_bot || player.connected !== false ? t('board.playerConnected') : t('board.playerOffline')
  const windKeys: TranslationKey[] = ['wind.east', 'wind.south', 'wind.west', 'wind.north']
  const wind = windKeys[seat] ? t(windKeys[seat]) : t('seat.number', { seat })
  details.textContent = t('board.playerMeta', { wind, relation, score: player.score ?? 0, connection })
}

function seatLabel(seat: number): string {
  const relative = (seat - store.mySeat + 4) % 4
  const labels: TranslationKey[] = ['seat.self', 'seat.next', 'seat.opposite', 'seat.previous']
  return labels[relative] ? t(labels[relative]) : t('seat.number', { seat })
}

function renderHand(): void {
  const handEl = el('hand-area')
  handEl.innerHTML = ''
  clearEl('calls-0')

  // Keep calls outside the selectable hand so the hand stays a single visual row.
  for (const callStr of store.calls) {
    el('calls-0').appendChild(renderCall(callStr, { showSource: false }))
  }

  const handTiles = document.createElement('div')
  handTiles.className = 'hand-tiles'
  handTiles.classList.toggle('is-declared-wait', store.hasDeclaredWait)

  const declareMode = store.declareWaitMode && store.waitOptions.length > 0
  const candidates = declareMode
    ? new Set(store.waitOptions.map((option) => option.discard))
    : null

  // Keep the drawn tile outside the declared-wait frame: it is a separate
  // right-hand tile and the default discard selection.
  const isMyTurn = store.myTurnOptions.length > 0
  let drawnTile: string | null = (isMyTurn && store.drawnTile) ? store.drawnTile : null
  let restHand: string[]

  if (drawnTile !== null && store.hand.includes(drawnTile)) {
    const idx = store.hand.lastIndexOf(drawnTile)
    restHand = [...store.hand.slice(0, idx), ...store.hand.slice(idx + 1)]
  } else {
    drawnTile = null
    restHand = store.hand
  }

  const appendTile = (tile: string, drawn: boolean, target: HTMLElement = handTiles): void => {
    if (candidates) {
      if (candidates.has(tile)) {
        const classes = ['clickable', 'declare-wait-candidate']
        if (drawn) classes.push('drawn-tile')
        if (store.declareWaitSelection === tile) classes.push('selected')
        target.appendChild(makeTile(tile, classes))
      } else {
        const classes = ['declare-wait-disabled']
        if (drawn) classes.push('drawn-tile')
        target.appendChild(makeTile(tile, classes))
      }
      return
    }
    const classes = ['clickable']
    if (drawn) classes.push('drawn-tile')
    target.appendChild(makeTile(tile, classes))
  }

  for (const t of sortTiles(restHand)) appendTile(t, false)
  handEl.appendChild(handTiles)
  if (drawnTile !== null) appendTile(drawnTile, true, handEl)
}

function renderDeclareWaitPanel(): void {
  const panel = el('declare-wait-panel')
  const body = el('declare-wait-body')
  const playerArea = el('player-area')
  const selected = store.declareWaitSelection
  const option = selected ? store.waitOptions.find((item) => item.discard === selected) : null
  const open = store.declareWaitMode && Boolean(selected && option)
  playerArea.classList.toggle('declare-wait-open', store.declareWaitMode)
  panel.hidden = !open
  if (!open || !selected || !option) {
    body.replaceChildren()
    return
  }

  body.replaceChildren()
  const lead = document.createElement('div')
  lead.className = 'declare-wait-lead'
  lead.appendChild(makeTile(selected, ['small-tile']))
  const label = document.createElement('span')
  label.textContent = t('controls.declareWaitDiscard', { tile: selected })
  lead.appendChild(label)
  body.appendChild(lead)
  if (option.details) {
    appendTenpaiInfo(body, option.details, false, false)
  } else {
    const fallback = document.createElement('div')
    fallback.className = 'wait-info-row'
    fallback.textContent = t('board.waitInfoRow', {
      discard: option.discard, waits: option.waits.join('/'), outs: option.outs,
    })
    body.appendChild(fallback)
  }
}

type DisplayMessage = string | LocalizedMessage
let statusMessage: DisplayMessage | null = null

export function setStatus(msg: DisplayMessage): void {
  statusMessage = msg
  el('status-bar').textContent = resolveMessage(msg)
}

function renderDeadline(): void {
  const claiming = store.claimOptions.length > 0 && store.claimWindowId !== null
  const turning = store.currentSeat === store.mySeat && store.myTurnOptions.length > 0 && store.turnId !== null
  const deadline = claiming ? store.claimDeadlineAt : turning ? store.turnDeadlineAt : null
  const remaining = deadline ? Math.max(0, Math.ceil((deadline - Date.now()) / 1000)) : 0
  el('hand-deadline').textContent = deadline ? String(remaining) : ''
  const cards = el('time-cards')
  cards.setAttribute('aria-label', t('board.timeCardsAria', { count: store.timeCardsRemaining }))
  if (cards.dataset.count !== String(store.timeCardsRemaining)) {
    cards.replaceChildren()
    for (let i = 0; i < store.timeCardsRemaining; i += 1) {
      const card = document.createElement('img')
      card.src = '/time-card.png'
      card.alt = ''
      card.draggable = false
      cards.appendChild(card)
    }
    cards.dataset.count = String(store.timeCardsRemaining)
  }
}

window.setInterval(() => {
  if (store.phase === 'playing') renderDeadline()
}, 250)

const _logBuffer: Array<{ timestamp: string; message: DisplayMessage }> = []

export function addLog(msg: DisplayMessage): void {
  _logBuffer.push({ timestamp: new Date().toISOString(), message: msg })
  if (_logBuffer.length > 50) _logBuffer.shift()

  renderLog()
}

export function exportLog(): void {
  const content = _logBuffer.map((entry) => `[${entry.timestamp}] ${resolveMessage(entry.message)}`).join('\n')
  const blob = new Blob([content], { type: 'text/plain' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `imr_${new Date().toISOString().replace(/[:.]/g, '-')}.log`
  a.click()
  URL.revokeObjectURL(url)
}

function renderLog(): void {
  const log = el('log')
  log.replaceChildren()
  for (const entry of [..._logBuffer].reverse()) {
    const div = document.createElement('div')
    div.textContent = resolveMessage(entry.message)
    log.appendChild(div)
  }
}

onLocaleChange(() => {
  if (statusMessage) el('status-bar').textContent = resolveMessage(statusMessage)
  renderLog()
})
