import { parseCallDisplay } from './call'
import { store, updateStore } from '../state/store'
import { send } from '../net/ws'
import { sortTiles } from '../tiles'
import { makeTile, renderBoard } from './board'
import type { ClaimType } from '../protocol/messages'
import { t } from '../i18n'

function el(id: string): HTMLElement {
  return document.getElementById(id) as HTMLElement
}

let _selectedTile: string | null = null
let _selectionExplicit = false
let _handEventsBound = false
let _waitAutoDiscardTimer: number | null = null
let _autoWinTimer: number | null = null
let _autoWinTimerKey = ''
let _passMode = false
let dismissedActionTurn: number | null = null
let _skipOpenCalls = false
let _autoWin = true
let _onActionPreferenceChange: () => void = () => {}

export function initActionPreferences(onChange: () => void): void {
  _onActionPreferenceChange = onChange
}

export function resetActionPreferences(): void {
  _skipOpenCalls = false
  _autoWin = true
  clearAutoWinTimer()
  syncActionPreferences()
}

function clearAutoWinTimer(): void {
  if (_autoWinTimer !== null) window.clearTimeout(_autoWinTimer)
  _autoWinTimer = null
  _autoWinTimerKey = ''
}

function scheduleAutoWin(key: string, action: () => void): void {
  if (_autoWinTimer !== null) {
    if (_autoWinTimerKey === key) return
    clearAutoWinTimer()
  }
  _autoWinTimerKey = key
  _autoWinTimer = window.setTimeout(() => {
    _autoWinTimer = null
    _autoWinTimerKey = ''
    if (!_autoWin) return
    action()
  }, 2500)
}

export function applyAutomaticActions(): boolean {
  const claimWinReady = _autoWin && store.claimOptions.includes('win')
  const tsumoReady = _autoWin && store.myTurnOptions.includes('tsumo') && store.currentSeat === store.mySeat
  if (!claimWinReady && !tsumoReady) clearAutoWinTimer()

  if (store.claimOptions.length > 0) {
    if (store.claimOptions.every((option) => option === 'skip')) {
      clearAutoWinTimer()
      sendClaim('skip')
      return true
    }
    if (claimWinReady) {
      const windowId = store.claimWindowId
      scheduleAutoWin(`claim:${windowId}`, () => {
        if (!_autoWin || !store.claimOptions.includes('win') || store.claimWindowId !== windowId) return
        sendClaim('win')
      })
      return true
    }
    const hasOpenCall = store.claimOptions.some((option) =>
      option === 'straight_call' || option === 'triplet_call' || option === 'direct_quad_call')
    if (_skipOpenCalls && hasOpenCall && !store.claimOptions.includes('win')) {
      clearAutoWinTimer()
      sendClaim('skip')
      return true
    }
  }

  if (tsumoReady) {
    const turnId = store.turnId
    scheduleAutoWin(`tsumo:${turnId}`, () => {
      if (!_autoWin || store.currentSeat !== store.mySeat || store.turnId !== turnId
          || !store.myTurnOptions.includes('tsumo')) return
      sendTsumo()
    })
    return true
  }
  return false
}

export function resetTurnToggles(): void {
  _passMode = false
  dismissedActionTurn = null
  if (store.declareWaitMode || store.declareWaitSelection) {
    updateStore({ declareWaitMode: false, declareWaitSelection: null })
  }
}

function enterDeclareWaitMode(): void {
  if (store.hasDeclaredWait || !store.myTurnOptions.includes('declare_wait') || !store.waitOptions.length) return
  clearSelection()
  updateStore({ declareWaitMode: true, declareWaitSelection: null })
  renderBoard()
  renderControls()
}

function exitDeclareWaitMode(): void {
  clearSelection()
  updateStore({ declareWaitMode: false, declareWaitSelection: null })
  renderBoard()
  renderControls()
}

function clearWaitAutoDiscardTimer(): void {
  if (_waitAutoDiscardTimer !== null) window.clearTimeout(_waitAutoDiscardTimer)
  _waitAutoDiscardTimer = null
}

function canAddPass(): boolean {
  if (store.canDiscardFaceDown === false || store.wallCount <= 0) return false
  const holders = [store.mySeat, ...Object.keys(store.others).map(Number)].filter(seat =>
    (seat === store.mySeat ? store.calls : store.others[seat]?.calls ?? []).filter(call => parseCallDisplay(call).tiles.length === 4).length >= 4)
  if (holders.length >= 2 || (holders.length === 1 && holders[0] !== store.mySeat)) return false
  return store.pass_count < 2 && store.pass_count + store.straightTripletCount < 3
}

function canAddStraightTripletCall(): boolean {
  return store.pass_count === 0
    ? store.straightTripletCount < 4
    : store.pass_count + store.straightTripletCount < 3
}

function discard(tile: string, faceDown = false): void {
  if (_autoWinTimer !== null) return
  const declaringWait = store.declareWaitMode && !store.hasDeclaredWait && store.myTurnOptions.includes('declare_wait')
  if (declaringWait) {
    send({ type: 'self_action', action: 'declare_wait', tile, turn_id: store.turnId ?? undefined })
  } else {
    send({ type: 'discard', tile, face_down: (faceDown || _passMode) && canAddPass(), turn_id: store.turnId ?? undefined })
  }
  clearSelection()
  store.myTurnOptions = []
  _passMode = false
}

function clearSelection(): void {
  _selectedTile = null
  _selectionExplicit = false
}

function shortcutDiscardTiles(): string[] {
  if (!store.myTurnOptions.includes('discard')) return []
  const hand = [...store.hand]
  if (store.drawnTile) {
    const idx = hand.lastIndexOf(store.drawnTile)
    if (idx >= 0) hand.splice(idx, 1)
  }
  return sortTiles(hand)
}

// Returns all valid straight-call sequences [t1,t2,t3] the hand can form using claimTile
function getStraightCallOptions(hand: string[], claimTile: string): string[][] {
  const m = claimTile.match(/^([1-9])([bcd])$/)
  if (!m) return []
  const v = parseInt(m[1])
  const suit = m[2]
  const options: string[][] = []
  for (const low of [v - 2, v - 1, v]) {
    if (low < 1 || low + 2 > 9) continue
    const seq = [`${low}${suit}`, `${low + 1}${suit}`, `${low + 2}${suit}`]
    const needed = seq.filter(t => t !== claimTile)
    const copy = [...hand]
    let ok = true
    for (const t of needed) {
      const idx = copy.indexOf(t)
      if (idx < 0) { ok = false; break }
      copy.splice(idx, 1)
    }
    if (ok) options.push(seq)
  }
  return options
}

let meldSelection = ''
let meldWindow = ''

function renderActionMenu(): void {
  const key = store.claimOptions.length
    ? `claim:${store.claimWindowId}:${store.claimTile}`
    : `turn:${store.turnId}`
  if (key !== meldWindow) meldSelection = ''
  meldWindow = key
  let number = 0
  const menu = el('action-menu')
  menu.replaceChildren()
  const parent = document.querySelector('#player-area > .player-info')
  if (parent && menu.parentElement !== parent) parent.appendChild(menu)
  menu.classList.remove('meld-option-list')
  el('app').classList.remove('has-meld-options')
  document.querySelector('.table-surface')?.classList.remove('has-meld-options')
  const pending = _autoWinTimer !== null
  const add = (label: string, tiles: string[], action: () => void, enabled = !pending) => {
    const button = makeActionChoiceButton(`${++number}. ${label}`, tiles, action)
    button.value = `${label}:${tiles.join(',')}`
    button.classList.toggle('keyboard-selected', button.value === meldSelection)
    button.disabled = !enabled
    button.classList.toggle('highlight', enabled)
    menu.appendChild(button)
  }
  if (store.claimOptions.length) {
    if (!pending && !_skipOpenCalls && store.claimTile) {
      const tile = store.claimTile
      if (store.claimOptions.includes('straight_call') && canAddStraightTripletCall()) {
        for (const tiles of getStraightCallOptions(store.hand, tile)) add(t('controls.eat'), tiles, () => sendClaim('straight_call', tiles.filter(item => item !== tile)))
      }
      if (store.claimOptions.includes('triplet_call') && canAddStraightTripletCall()) add(t('controls.pong'), Array(3).fill(tile), () => sendClaim('triplet_call'))
      if (store.claimOptions.includes('direct_quad_call')) add(t('controls.exposedKong'), Array(4).fill(tile), () => sendClaim('direct_quad_call'))
    }
    if (store.claimOptions.includes('win')) addWinChoice(() => sendClaim('win'))
    menu.appendChild(makeActionMenuButton(t('controls.cancel'), !pending && store.claimOptions.includes('skip'), () => sendClaim('skip'), 'menu-cancel'))
  } else if (store.currentSeat === store.mySeat && dismissedActionTurn !== store.turnId) {
    if (!pending) {
      if (store.myTurnOptions.includes('concealed_quad_declare')) {
        for (const tile of store.concealedQuadTiles) add(t('controls.concealedKong'), Array(4).fill(tile), () => sendQuad('concealed_quad_declare', tile))
      }
      if (!_skipOpenCalls && store.myTurnOptions.includes('upgraded_quad_declare')) {
        for (const tile of store.upgradedQuadTiles) add(t('controls.addedKong'), Array(4).fill(tile), () => sendQuad('upgraded_quad_declare', tile))
      }
    }
    if (store.myTurnOptions.includes('tsumo')) addWinChoice(sendTsumo)
    if (menu.childElementCount) menu.appendChild(makeActionMenuButton(t('controls.cancel'), !pending, () => {
      dismissedActionTurn = store.turnId
      renderControls()
    }, 'menu-cancel'))
  }
  if (!number) meldSelection = ''
  menu.hidden = !menu.childElementCount
  if (!menu.hidden) {
    const choices = document.createElement('div')
    choices.className = 'action-choices'
    for (const button of Array.from(menu.children)) {
      if (!button.classList.contains('menu-cancel')) choices.appendChild(button)
    }
    menu.insertBefore(choices, menu.firstElementChild)
  }
  for (const button of menu.querySelectorAll('.menu-cancel')) {
    const countdown = document.createElement('small')
    countdown.className = 'action-countdown'
    button.insertBefore(countdown, button.firstElementChild)
  }
  updateActionCountdowns()
}

function addWinChoice(onClick: () => void): void {
  const button = makeActionMenuButton(t('controls.winShort'), true, onClick, 'win-choice')
  const score = document.createElement('strong')
  score.className = 'action-win-score'
  score.textContent = store.winScore === null ? '—' : store.winScore.toLocaleString()
  button.insertBefore(score, button.firstElementChild)
  el('action-menu').appendChild(button)
}

function updateActionCountdowns(): void {
  const deadline = store.claimOptions.length ? store.claimDeadlineAt : store.turnDeadlineAt
  const seconds = deadline === null ? '—' : String(Math.max(0, Math.ceil((deadline - Date.now()) / 1000)))
  document.querySelectorAll('#action-menu .action-countdown').forEach(node => { node.textContent = seconds + ' s' })
}
window.setInterval(updateActionCountdowns, 200)

function makeActionMenuButton(label: string, active: boolean, onClick: () => void, extraClass = ''): HTMLButtonElement {
  const btn = makeBtn(label, onClick, 'action-menu-button')
  if (extraClass) btn.classList.add(extraClass)
  btn.disabled = !active
  btn.classList.toggle('highlight', active)
  return btn
}

function makeActionChoiceButton(label: string, tiles: string[], onClick: () => void): HTMLButtonElement {
  const btn = makeActionMenuButton(label, true, onClick, 'tile-choice')
  const row = document.createElement('span')
  row.className = 'choice-tiles'
  for (const tile of tiles) row.appendChild(makeTile(tile, ['small-tile']))
  btn.appendChild(row)
  return btn
}

function sendClaim(action: ClaimType, tiles?: string[]): void {
  if (action === 'win') clearAutoWinTimer()
  send({ type: 'claim', claim: action, tiles, window_id: store.claimWindowId ?? undefined })
  clearClaim(action !== 'skip')
  renderControls()
}

function sendTsumo(): void {
  clearAutoWinTimer()
  send({ type: 'self_action', action: 'tsumo', turn_id: store.turnId ?? undefined })
  store.myTurnOptions = []
  renderControls()
}

function sendQuad(action: 'concealed_quad_declare' | 'upgraded_quad_declare', tile: string): void {
  send({ type: 'self_action', action, tile, turn_id: store.turnId ?? undefined })
  clearSelection()
  store.myTurnOptions = []
  store.concealedQuadTiles = []
  store.upgradedQuadTiles = []
  dismissedActionTurn = null
  renderControls()
}

export function renderControls(): void {
  if (!canAddPass()) _passMode = false
  renderActionMenu()
  const hasDecision = store.claimOptions.length > 0 ||
    (store.currentSeat === store.mySeat && store.myTurnOptions.length > 0)
  el('fans-decision').hidden = store.phase !== 'playing' || !hasDecision
  renderActionPreferences()
  const ctrl = el('controls')
  ctrl.innerHTML = ''
  ctrl.classList.toggle('has-claim-options', store.claimOptions.length > 0)
  clearWaitAutoDiscardTimer()
  const actionOptions = document.createElement('div')
  actionOptions.className = 'action-options'
  if (!store.myTurnOptions.length || store.currentSeat !== store.mySeat) clearSelection()
  if (store.declareWaitMode && (!store.myTurnOptions.includes('declare_wait') || store.hasDeclaredWait)) {
    updateStore({ declareWaitMode: false, declareWaitSelection: null })
  }

  // --- Claim window ---
  if (store.claimOptions.length > 0) {
    // Display the tile being claimed
    if (store.claimTile) {
      const info = document.createElement('div')
      info.className = 'claim-info'
      const lbl = document.createElement('span')
      lbl.textContent = t('controls.awaitingTile')
      lbl.style.fontSize = '13px'
      info.appendChild(lbl)
      info.appendChild(makeTile(store.claimTile))
      ctrl.appendChild(info)
    }

    syncRiverLayering()
    return
  }

  // --- Declare-wait tile selection ---
  if (store.declareWaitMode && store.myTurnOptions.includes('declare_wait')) {
    makeHandClickable()
    const hint = document.createElement('div')
    hint.className = 'declare-wait-hint'
    hint.textContent = t('controls.declareWaitHint')
    ctrl.append(hint, makeBtn(t('controls.cancel'), () => exitDeclareWaitMode(), 'control-action', 'declare-wait-exit'))
    syncRiverLayering()
    return
  }

  // --- My turn ---
  if (store.myTurnOptions.length > 0 && store.currentSeat === store.mySeat) {
    makeHandClickable()

    if (store.myTurnOptions.includes('discard')) {
      ctrl.appendChild(makeBtn(t('controls.discard'), () => {
        if (!_selectedTile) { alert(t('controls.selectDiscard')); return }
        discard(_selectedTile)
      }, 'control-action', 'discard-action'))

      const passBtn = makeToggleBtn(t('controls.passFaceDown'), _passMode, (active) => {
        _passMode = active
        renderControls()
      })
      passBtn.classList.add('pass-toggle')
      passBtn.disabled = !canAddPass()
      actionOptions.appendChild(passBtn)
    }

    if (store.myTurnOptions.includes('redraw')) {
      ctrl.appendChild(makeBtn(t('controls.redraw'), () => {
        send({ type: 'self_action', action: 'redraw', turn_id: store.turnId ?? undefined })
        store.myTurnOptions = []
      }, 'control-action'))
    }

    if (store.hasDeclaredWait || store.myTurnOptions.includes('declare_wait')) {
      const waitBtn = makeToggleBtn(t('controls.declareWait'), store.declareWaitMode, (active) => {
        if (store.hasDeclaredWait) return
        if (active) enterDeclareWaitMode()
        else exitDeclareWaitMode()
      })
      waitBtn.classList.add('wait-toggle')
      waitBtn.disabled = store.hasDeclaredWait || !store.waitOptions.length
      actionOptions.appendChild(waitBtn)
    }
    scheduleWaitAutoDiscard()
  }
  ctrl.appendChild(actionOptions)
  if (_autoWinTimer !== null) {
    ctrl.querySelectorAll('button').forEach((button) => {
      (button as HTMLButtonElement).disabled = true
    })
  }
  syncRiverLayering()
}

// The 4th discard row is allowed to spill over our section.  While a claim or
// tsumo menu is open inside the player info it must stay above that overflow.
function syncRiverLayering(): void {
  const menu = document.getElementById('action-menu')
  const tableCenter = document.getElementById('table-center')
  if (!tableCenter) return
  const menuInInfo = Boolean(menu && !menu.hidden && menu.parentElement?.classList.contains('player-info'))
  const hasLongRiver = Boolean(tableCenter.querySelector('.river-area.is-long'))
  tableCenter.classList.toggle('is-raised', !menuInInfo && hasLongRiver)
}

function scheduleWaitAutoDiscard(): void {
  const drawn = store.drawnTile
  if (!store.hasDeclaredWait || !drawn || !store.myTurnOptions.includes('discard')) return

  _selectedTile = drawn
  _selectionExplicit = false
  syncHandSelection(el('hand-area'))

  if (store.myTurnOptions.some(option => option !== 'discard')) return

  _waitAutoDiscardTimer = window.setTimeout(() => {
    if (store.hasDeclaredWait && store.drawnTile === drawn && store.myTurnOptions.includes('discard')) {
      discard(drawn)
    }
  }, canAddPass() ? 6000 : 2000)
}

// keepTile=true: preserve claimTile so call_made can use it to remove hand tiles
function clearClaim(keepTile = false): void {
  store.claimOptions = []
  store.claimFromSeat = null
  if (!keepTile) store.claimTile = null
  dismissedActionTurn = null
}

function makeBtn(label: string, onClick: () => void, ...classes: string[]): HTMLButtonElement {
  const btn = document.createElement('button')
  btn.classList.add(...classes)
  btn.textContent = label
  btn.addEventListener('click', onClick)
  return btn
}

function makeToggleBtn(label: string, pressed: boolean, onToggle: (active: boolean) => void): HTMLButtonElement {
  const btn = makeBtn(label, () => onToggle(btn.getAttribute('aria-pressed') !== 'true'), 'control-toggle')
  btn.setAttribute('aria-pressed', String(pressed))
  btn.classList.toggle('is-pressed', pressed)
  return btn
}

const actionPreferences = [
  { key: 'controls.skipOpenCalls' as const, get: () => _skipOpenCalls, set: (value: boolean) => { _skipOpenCalls = value } },
  { key: 'controls.autoWin' as const, get: () => _autoWin, set: (value: boolean) => { _autoWin = value } },
]

// Raised/sunken switches live at the top-right of our section; they are built
// once and only their label/state is refreshed on every render.
function renderActionPreferences(): void {
  const host = document.getElementById('battle-preferences')
  if (!host) return
  if (host.dataset.built !== 'true') {
    host.replaceChildren()
    for (const preference of actionPreferences) {
      const button = document.createElement('button')
      button.type = 'button'
      button.className = 'preference-toggle'
      const label = document.createElement('span')
      label.className = 'preference-label'
      button.appendChild(label)
      button.addEventListener('click', () => {
        const pressed = button.getAttribute('aria-pressed') !== 'true'
        preference.set(pressed)
        syncActionPreferences()
        _onActionPreferenceChange()
      })
      host.appendChild(button)
    }
    host.dataset.built = 'true'
  }
  syncActionPreferences()
}

function syncActionPreferences(): void {
  const host = document.getElementById('battle-preferences')
  if (!host) return
  const buttons = host.querySelectorAll<HTMLButtonElement>('.preference-toggle')
  actionPreferences.forEach((preference, index) => {
    const button = buttons[index]
    if (!button) return
    const pressed = preference.get()
    button.setAttribute('aria-pressed', String(pressed))
    button.classList.toggle('is-pressed', pressed)
    const label = button.querySelector('.preference-label')
    if (label) label.textContent = t(preference.key)
  })
}

function makeHandClickable(): void {
  const handEl = el('hand-area')
  if (!_handEventsBound) {
    handEl.addEventListener('click', (event) => {
      const tile = handTileFromEvent(handEl, event)
      if (!tile || !store.myTurnOptions.length || store.currentSeat !== store.mySeat) return
      const tileStr = tile.dataset.tile ?? ''
      if (store.declareWaitMode) {
        if (!store.waitOptions.some((option) => option.discard === tileStr)) return
        updateStore({ declareWaitSelection: tileStr })
        renderBoard()
        return
      }
      if (_selectionExplicit && tile.classList.contains('selected')) {
        clearSelection()
      } else {
        _selectedTile = tileStr
        _selectionExplicit = true
      }
      syncHandSelection(handEl, tile)
    })
    handEl.addEventListener('dblclick', (event) => {
      if (store.declareWaitMode || document.documentElement.dataset.mobile === 'true') return
      const tile = handTileFromEvent(handEl, event)
      if (tile && store.myTurnOptions.includes('discard')) discard(tile.dataset.tile ?? '')
    })
    handEl.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || !el('action-menu').hidden) return
      const tile = handTileFromEvent(handEl, event)
      if (!tile) return
      event.preventDefault()
      tile.click()
    })
    _handEventsBound = true
  }
  syncHandSelection(handEl)
}

function handTileFromEvent(handEl: HTMLElement, event: Event): HTMLElement | null {
  const target = event.target instanceof Element ? event.target.closest<HTMLElement>('.tile.clickable') : null
  return target && handEl.contains(target) ? target : null
}

function syncHandSelection(handEl: HTMLElement, preferred?: HTMLElement): void {
  const tiles = Array.from(handEl.querySelectorAll<HTMLElement>('.tile[data-tile]'))
  for (const tile of tiles) tile.classList.remove('selected', 'default-selected')

  if (store.declareWaitMode) {
    for (const tile of tiles) {
      if (tile.dataset.tile === store.declareWaitSelection) tile.classList.add('selected')
    }
    return
  }

  if (_selectionExplicit && _selectedTile) {
    const selected = preferred?.dataset.tile === _selectedTile
      ? preferred
      : tiles.find(tile => tile.dataset.tile === _selectedTile)
    if (selected) {
      selected.classList.add('selected')
      return
    }
  }

  const fallback = tiles.find(tile => tile.classList.contains('drawn-tile')) ?? tiles[tiles.length - 1]
  _selectedTile = fallback?.dataset.tile ?? null
  _selectionExplicit = false
  fallback?.classList.add('default-selected')
}

// ---------------------------------------------------------------------------
// Keyboard shortcuts
// ---------------------------------------------------------------------------

export function initKeyboardShortcuts(render: () => void): void {
  document.addEventListener('keydown', (e) => {
    if ((el('fans-box') as HTMLDialogElement).open) return
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return
    if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || store.declareWaitMode) return
    const ownTurn = store.currentSeat === store.mySeat && store.myTurnOptions.length > 0
    if (!store.claimOptions.length && !ownTurn) return

    const menu = el('action-menu')
    const melds = Array.from(menu.querySelectorAll<HTMLButtonElement>('.tile-choice')).filter(btn => !btn.disabled)
    if (e.key === 'Enter') {
      e.preventDefault()
      if (e.repeat) return
      const win = menu.querySelector<HTMLButtonElement>('.win-choice')
      if (win) win.click()
      else if (melds.length === 1) melds[0].click()
      else melds.find(btn => btn.value === meldSelection)?.click()
      return
    }
    if (melds.length && /^[0-9]$/.test(e.key)) {
      e.preventDefault()
      const selected = melds[Number(e.key) - 1]
      if (!selected) return
      meldSelection = selected.value
      for (const btn of melds) btn.classList.toggle('keyboard-selected', btn === selected)
      selected.scrollIntoView({ block: 'nearest', inline: 'nearest' })
      return
    }
    if (e.code === 'Space') {
      e.preventDefault()
      const tile = store.drawnTile
      if (e.repeat || !ownTurn || store.claimOptions.length || !tile || _autoWinTimer !== null) return
      if (store.myTurnOptions.includes('upgraded_quad_declare') && store.upgradedQuadTiles.includes(tile)) {
        sendQuad('upgraded_quad_declare', tile)
      } else if (store.myTurnOptions.includes('redraw')) {
        send({ type: 'self_action', action: 'redraw', turn_id: store.turnId ?? undefined })
        store.myTurnOptions = []
      } else if (store.myTurnOptions.includes('discard')) {
        discard(tile)
      }
      render()
      return
    }
    if (!ownTurn || store.claimOptions.length || _autoWinTimer !== null || e.repeat) return

    const shortcutIndex = '1234567890qwe'.indexOf(e.key.toLowerCase())
    if (shortcutIndex >= 0) {
      if (!store.myTurnOptions.includes('discard')) return
      const tile = shortcutDiscardTiles()[shortcutIndex]
      if (!tile) return
      e.preventDefault()
      discard(tile)
      render()
      return
    }

    if (e.key === 'p' || e.key === 'P') {
      if (!store.myTurnOptions.includes('discard') || !_selectedTile) return
      if (!canAddPass()) return
      if (!window.confirm(t('controls.confirmPass', { tile: _selectedTile }))) return
      send({ type: 'discard', tile: _selectedTile, face_down: true, turn_id: store.turnId ?? undefined })
      clearSelection()
      store.myTurnOptions = []
      render()
    }

    if (e.key === 'r' || e.key === 'R') {
      if (!store.myTurnOptions.includes('redraw')) return
      send({ type: 'self_action', action: 'redraw', turn_id: store.turnId ?? undefined })
      store.myTurnOptions = []
      render()
    }
  })
}
