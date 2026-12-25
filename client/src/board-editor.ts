import { layoutRect, landscapePoint } from './viewport'
import './board-editor.css'
import { t } from './i18n'
import { makeTile } from './render/tile'
import { makeCallStr, renderCall, replaceTripletWithUpgradedQuad } from './render/call'
import { exportDiagram } from './render/diagram-image'
import {
  deckSize, handSize, maxRound, meldTiles, randomRivers, readBoardFile, remainingTiles, riverPosition, sampleTiles,
  tileTypes, validRound,
  type BoardFile, type Meld, type Seat, type Tile,
} from './board-editor-data'

type Zone = 'hand' | 'draw' | 'river'
type PlacedTile = { seat: number; zone: Zone; index: number }
type Selection = { tile: Tile } | PlacedTile

const knownHandOrder = [
  ...['b', 'c', 'd'].flatMap(suit => tileTypes.filter(tile => tile.endsWith(suit))),
  'E', 'S', 'W', 'N', 'R', 'G', 'Wh',
]
const seatNames = ['東家', '南家', '西家', '北家']
let seats: Seat[] = seatNames.map(() => ({ hand: [], river: [], calls: [] }))
let drawn: Tile[] = []
const rotations = [0, -90, 180, 90]
const ranks = '一二三四五六七八九'
const honors: Record<string, string> = { E: '東', S: '南', W: '西', N: '北', Wh: '白', G: '發', R: '中' }
const suits: Record<string, string> = { c: '萬', d: '筒', b: '索' }
const translate: typeof t = (key, params) => t(key, params, 'zh-Hant')
const meldDisplay = { translate, concealKongEnds: true }
const el = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T
const status = el('status')
const remove = el<HTMLButtonElement>('remove-tile')
const palette = el('palette')
const phase = el<HTMLSelectElement>('phase')
const round = el<HTMLInputElement>('round')
round.max = String(maxRound)
const paletteButtons = new Map<Tile, HTMLButtonElement>()
const dialog = el<HTMLDialogElement>('call-dialog')
const form = el<HTMLFormElement>('call-form')
const kind = el<HTMLSelectElement>('call-kind')
const source = el<HTMLSelectElement>('call-source')
const callTile = el<HTMLSelectElement>('call-tile')
const sequence = el<HTMLSelectElement>('call-sequence')
const save = el<HTMLButtonElement>('save-call')
let selected: Selection | undefined
let dragged: Selection | undefined
let editing = { seat: 0, index: -1 }

function tileName(tile: Tile): string {
  if (tile === null) return '背面牌'
  return honors[tile] ?? ranks[Number(tile[0]) - 1] + suits[tile[1]]
}

function callString(seat: number, meld: Meld): string {
  const { kind, tile, source } = meld
  const from = (seat + source) % 4
  const tiles = meldTiles(meld)
  if (kind === 'upgraded_quad_declare') {
    const pong = makeCallStr('triplet_call', Array<string>(3).fill(tile), seat, from, tile, translate)
    return replaceTripletWithUpgradedQuad([pong], tiles, translate)[0]
  }
  const claimed = kind === 'concealed_quad_declare' ? null : tile
  return makeCallStr(kind, tiles, seat, from, claimed, translate)
}

function sortKnownHand(): void {
  seats[0].hand.sort((a, b) => knownHandOrder.indexOf(a ?? '') - knownHandOrder.indexOf(b ?? ''))
}

function tilesIn(seat: number, zone: Zone): Tile[] {
  return zone === 'draw' ? drawn : seats[seat][zone]
}

function tileOf(item: Selection): Tile {
  return 'tile' in item ? item.tile : tilesIn(item.seat, item.zone)[item.index]
}

function sameTile(a: Selection | undefined, b: Selection): boolean {
  if (!a) return false
  if ('tile' in b) return 'tile' in a && a.tile === b.tile
  return !('tile' in a) && a.seat === b.seat && a.zone === b.zone && a.index === b.index
}

function select(item?: Selection): void {
  selected = item
  document.querySelectorAll('.tile-button').forEach(button => button.setAttribute('aria-pressed', 'false'))
  if (item) {
    const button = 'tile' in item
      ? paletteButtons.get(item.tile)
      : el(`tiles-${item.seat}-${item.zone}`).children[item.index]
    button?.setAttribute('aria-pressed', 'true')
  }
  el('selection').textContent = item ? `已選 ${tileName(tileOf(item))}` : '尚未選牌'
  remove.disabled = !item || 'tile' in item
}

function tileButton(item: Selection): HTMLButtonElement {
  const tile = tileOf(item)
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'tile-button'
  button.setAttribute('aria-label', tileName(tile))
  button.setAttribute('aria-pressed', 'false')
  button.draggable = true
  button.append(makeTile(tile))
  button.addEventListener('click', event => {
    event.stopPropagation()
    select(sameTile(selected, item) ? undefined : item)
  })
  if (!('tile' in item)) button.addEventListener('dblclick', () => removeTile(item))
  button.addEventListener('dragstart', event => {
    if (!event.dataTransfer || button.disabled) return
    dragged = item
    event.dataTransfer.effectAllowed = 'copyMove'
    event.dataTransfer.setData('text/plain', tileName(tile))
  })
  return button
}

function updatePalette(): void {
  const counts = remainingTiles(seats, drawn[0] ?? null)
  for (const [tile, button] of paletteButtons) {
    if (tile === null) continue
    const count = counts.get(tile) ?? 0
    const badge = button.querySelector('.remaining')!
    badge.textContent = String(count)
    button.setAttribute('aria-label', `${tileName(tile)}，剩 ${count} 張`)
    button.disabled = count === 0
    button.draggable = count > 0
  }
}

function place(item: Selection, target: PlacedTile): void {
  const tile = tileOf(item)
  if ('tile' in item && tile !== null && !remainingTiles(seats, drawn[0] ?? null).get(tile)) return
  const knownHand = target.seat === 0 && target.zone === 'hand'
  const drawSlot = target.zone === 'draw'
  const tiles = tilesIn(target.seat, target.zone)
  const sameZone = !('tile' in item) && item.seat === target.seat && item.zone === target.zone
  if ((knownHand || drawSlot) && tile === null) {
    status.textContent = '已知手牌和摸牌請放入正面牌。'
    return
  }
  const limit = drawSlot ? 1 : knownHand ? handSize : deckSize
  if (!sameZone && tiles.length >= limit) {
    status.textContent = drawSlot ? '摸牌格只放一張牌，請先移除現有摸牌。' : `這個區域最多放 ${limit} 張牌。`
    return
  }
  let index = target.index
  if (!('tile' in item)) {
    if (sameZone && item.index < index) index--
    tilesIn(item.seat, item.zone).splice(item.index, 1)
  }
  tiles.splice(index, 0, tile)
  if (knownHand) sortKnownHand()
  renderBoard()
  const label = target.zone === 'draw' ? '摸牌格' : target.zone === 'hand' ? '手牌' : '牌河'
  status.textContent = `${tileName(tile)}已放入${seatNames[target.seat]}${label}。`
}

function removeTile(item: PlacedTile): void {
  const [tile] = tilesIn(item.seat, item.zone).splice(item.index, 1)
  renderBoard()
  status.textContent = `已移除${tileName(tile)}。`
}

function allowDrop(target: HTMLElement): void {
  target.addEventListener('dragover', event => {
    if (!dragged || !event.dataTransfer || (target === palette && 'tile' in dragged)) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'tile' in dragged ? 'copy' : 'move'
    target.classList.add('drop-target')
  })
  target.addEventListener('dragleave', event => {
    if (!(event.relatedTarget instanceof Node && target.contains(event.relatedTarget))) {
      target.classList.remove('drop-target')
    }
  })
}

function renderBoard(): void {
  const discarder = Number(phase.value)
  const lastDiscard = seats[discarder].river.slice(-1)[0] ?? null
  el('diagram-phase').textContent = discarder === 0
    ? '自家（東家）回合，尚未出牌'
    : `${seatNames[discarder]}打出${lastDiscard === null ? '未知牌' : tileName(lastDiscard)}，等待響應`
  el('drop-0-draw').hidden = discarder !== 0

  seats.forEach((player, seat) => {
    const zones: Zone[] = seat === 0 ? ['hand', 'draw', 'river'] : ['hand', 'river']
    for (const zone of zones) {
      const row = el(`tiles-${seat}-${zone}`)
      const tiles = zone === 'draw' && discarder !== 0 ? [] : tilesIn(seat, zone)
      row.replaceChildren(...tiles.map((_, index) => tileButton({ seat, zone, index })))
      if (zone === 'hand' && seat !== 0) {
        // A kong occupies one three-tile meld slot, with the extra tile offset by the replacement draw.
        const unknownCount = Math.max(0, handSize - 3 * player.calls.length - player.hand.length)
        row.setAttribute('aria-label', `未亮明手牌，自動補齊 ${unknownCount} 張未知牌`)
        for (let index = 0; index < unknownCount; index++) {
          const placeholder = document.createElement('div')
          placeholder.append(makeTile(null))
          placeholder.setAttribute('aria-hidden', 'true')
          row.append(placeholder)
        }
      } else if (zone === 'river' && discarder !== 0 && seat === discarder) {
        if (!row.lastElementChild) {
          const placeholder = document.createElement('div')
          placeholder.append(makeTile(null))
          row.append(placeholder)
        }
        row.lastElementChild?.firstElementChild?.classList.add('latest-discard')
      }
      if (zone === 'river') {
        const count = row.children.length
        Array.from(row.children, (tile, index) => {
          const position = riverPosition(seat, index, count)
          const slot = tile as HTMLElement
          slot.style.gridRow = String(position.row)
          slot.style.gridColumn = String(position.column)
        })
      }
    }
    el(`calls-${seat}`).replaceChildren(...player.calls.map((meld, index) => {
      const slot = document.createElement('div')
      slot.className = 'call-slot'
      const group = renderCall(callString(seat, meld), meldDisplay)
      group.style.setProperty('--rotation', `${rotations[seat]}deg`)
      group.dataset.rotation = String(rotations[seat])
      const button = document.createElement('button')
      button.type = 'button'
      button.className = 'call-edit'
      button.textContent = '編輯'
      button.setAttribute('aria-label', `編輯${tileName(meld.tile)} ${group.querySelector('.call-source')?.textContent}`)
      button.addEventListener('dblclick', event => event.stopPropagation())
      button.addEventListener('click', () => openCall(seat, index))
      slot.title = '雙擊移除鳴牌'
      slot.addEventListener('dblclick', () => removeCall(seat, index))
      slot.append(group, button)
      return slot
    }))
  })
  updatePalette()
  select()
}

function removeCall(seat: number, index: number): void {
  seats[seat].calls.splice(index, 1)
  renderBoard()
  status.textContent = '已移除鳴牌。'
}

function fillSelect(field: HTMLSelectElement, values: string[], name: (value: string) => string): void {
  const previous = field.value
  field.replaceChildren(...values.map(value => new Option(name(value), value)))
  if (values.includes(previous)) field.value = previous
}

function readCall(): Meld {
  return { kind: kind.value, tile: callTile.value, source: Number(source.value), start: sequence.value }
}

function updateCall(): void {
  const isChi = kind.value === 'straight_call'
  el('source-field').hidden = kind.value === 'concealed_quad_declare'
  el('sequence-field').hidden = !isChi
  el('tile-field-label').textContent = isChi ? '被吃的牌' : '鳴牌牌種'
  fillSelect(callTile, isChi ? tileTypes.slice(0, 27) : tileTypes, tileName)
  if (isChi) {
    const [rank, suit] = callTile.value
    const starts = [Number(rank) - 2, Number(rank) - 1, Number(rank)].filter(n => n >= 1 && n <= 7)
    fillSelect(sequence, starts.map(n => n + suit), start => (
      [0, 1, 2].map(offset => tileName(String(Number(start[0]) + offset) + suit)).join('、')
    ))
  }
  const call = callString(editing.seat, readCall())
  el('call-preview').replaceChildren(renderCall(call, meldDisplay))
  const counts = remainingTiles(seats, drawn[0] ?? null, { omitCall: editing })
  const missing = new Set<string>()
  for (const tile of meldTiles(readCall())) {
    const remaining = (counts.get(tile) ?? 0) - 1
    if (remaining < 0) missing.add(tileName(tile))
    counts.set(tile, remaining)
  }
  el('call-error').textContent = missing.size ? `可用牌張不足（${[...missing].join('、')}）。` : ''
  save.disabled = missing.size > 0
}

function openCall(seat: number, index = -1): void {
  editing = { seat, index }
  const meld = seats[seat].calls[index]
  kind.value = meld?.kind ?? 'triplet_call'
  source.value = String(meld?.source ?? 3)
  fillSelect(callTile, tileTypes, tileName)
  callTile.value = meld?.tile ?? tileTypes[0]
  updateCall()
  if (meld?.kind === 'straight_call') {
    sequence.value = meld.start
    updateCall()
  }
  el('call-title').textContent = `${seatNames[seat]} · ${meld ? '編輯鳴牌' : '添加鳴牌'}`
  el('delete-call').hidden = !meld
  save.textContent = meld ? '儲存鳴牌' : '加入鳴牌'
  dialog.showModal()
}

for (const [index, tile] of [...tileTypes, null].entries()) {
  const button = tileButton({ tile })
  if (tile !== null) {
    const count = document.createElement('span')
    count.className = 'remaining'
    button.append(count)
  }
  button.style.gridRow = String(Math.floor(index / 9) + 1)
  paletteButtons.set(tile, button)
  el('palette-tiles').append(button)
}

seatNames.forEach((name, seat) => {
  const handLabel = seat === 0 ? '已知手牌' : '未亮明手牌'
  const section = document.createElement('section')
  section.className = `seat seat-${seat}`
  section.innerHTML = `
    <div class="zone-header">
      <h3>${name}</h3>
      <button type="button" id="add-${seat}" aria-label="添加${name}鳴牌">＋ 添加鳴牌</button>
    </div>
    <div class="seat-line">
      <div class="board-zone hand-zone" id="drop-${seat}-hand">
        <h4><button type="button" aria-label="放入${name}${handLabel}">${handLabel}</button></h4>
        <div class="tile-row hand" id="tiles-${seat}-hand" role="group" aria-label="${handLabel}"></div>
      </div>
      ${seat === 0 ? `<div class="board-zone draw-zone" id="drop-0-draw">
        <h4><button type="button" aria-label="放入自家摸牌">摸牌</button></h4>
        <div class="tile-row hand" id="tiles-0-draw"></div>
      </div>` : ''}
      <div class="board-zone">
        <h4>鳴牌</h4>
        <div class="calls" id="calls-${seat}"></div>
      </div>
    </div>`
  el('seats').append(section)
  const river = document.createElement('div')
  river.className = `board-zone river-zone river-${seat}`
  river.id = `drop-${seat}-river`
  river.innerHTML = `
    <h4><button type="button" aria-label="放入${name}牌河">${name}牌河</button></h4>
    <div class="tile-row river" id="tiles-${seat}-river"></div>`
  el('rivers').append(river)
  el(`add-${seat}`).addEventListener('click', () => openCall(seat))
  const zones: Zone[] = seat === 0 ? ['hand', 'draw', 'river'] : ['hand', 'river']
  for (const zone of zones) {
    const area = el(`drop-${seat}-${zone}`)
    const row = el(`tiles-${seat}-${zone}`)
    row.dataset.rotation = String(rotations[seat])
    row.style.setProperty('--rotation', `${rotations[seat]}deg`)
    area.addEventListener('click', () => {
      if (selected) place(selected, { seat, zone, index: tilesIn(seat, zone).length })
    })
    allowDrop(area)
    area.addEventListener('drop', event => {
      if (!dragged) return
      event.preventDefault()
      area.classList.remove('drop-target')
      const button = (event.target as HTMLElement).closest('.tile-button')
      let index = tilesIn(seat, zone).length
      if (button && row.contains(button)) {
        const rect = layoutRect(button)
        const point = landscapePoint(event.clientX, event.clientY)
        index = Array.from(row.children).indexOf(button)
        if (zone === 'river' && !('tile' in dragged) && dragged.zone === 'river' && dragged.seat === seat) {
          const river = seats[seat].river
          const from = dragged.index
          const tile = river[from]
          river[from] = river[index]
          river[index] = tile
          dragged = undefined
          renderBoard()
          status.textContent = `${seatNames[seat]}牌河已對調兩張牌。`
          return
        }
        const vertical = seat === 1 || seat === 3
        const secondHalf = vertical
          ? point.y >= rect.top + rect.height / 2
          : point.x >= rect.left + rect.width / 2
        const reversed = vertical ? seat === 1 : seat === 2
        if (secondHalf !== reversed) index++
      }
      place(dragged, { seat, zone, index })
      dragged = undefined
    })
  }
})

allowDrop(palette)
palette.addEventListener('drop', event => {
  if (!dragged || 'tile' in dragged) return
  event.preventDefault()
  palette.classList.remove('drop-target')
  removeTile(dragged)
  dragged = undefined
})
document.addEventListener('dragend', () => {
  dragged = undefined
  document.querySelectorAll('.drop-target').forEach(area => area.classList.remove('drop-target'))
})
remove.addEventListener('click', () => {
  if (selected && !('tile' in selected)) removeTile(selected)
})
document.addEventListener('keydown', event => {
  if (dialog.open || saveDialog.open || event.target instanceof HTMLInputElement) return
  if (event.key === 'Escape') select()
  if (event.key === 'Delete' && selected && !('tile' in selected)) removeTile(selected)
})
form.addEventListener('change', updateCall)
form.addEventListener('submit', event => {
  event.preventDefault()
  updateCall()
  if (save.disabled) return
  const calls = seats[editing.seat].calls
  const index = editing.index < 0 ? calls.length : editing.index
  calls[index] = readCall()
  dialog.close()
  renderBoard()
})
el('delete-call').addEventListener('click', () => {
  dialog.close()
  removeCall(editing.seat, editing.index)
})
el('cancel-call').addEventListener('click', () => dialog.close())
phase.addEventListener('change', renderBoard)

el('random-rivers').addEventListener('click', () => {
  const turn = round.valueAsNumber
  if (!validRound(turn)) {
    round.reportValidity()
    return
  }
  try {
    const rivers = randomRivers(seats, drawn[0] ?? null, turn, Number(phase.value))
    seats.forEach((player, seat) => { player.river = rivers[seat] })
    renderBoard()
    status.textContent = `第 ${turn} 巡牌河已填充（${rivers.map((river, seat) => `${seatNames[seat]}${river.length}張`).join('、')}）。`
  } catch (error) {
    status.textContent = error instanceof Error ? error.message : '無法填充牌河。'
  }
})

const saveDialog = el<HTMLDialogElement>('save-dialog')
const saveName = el<HTMLInputElement>('save-name')
el('save-board').addEventListener('click', () => {
  if (!validRound(round.valueAsNumber)) {
    round.reportValidity()
    return
  }
  saveName.setCustomValidity('')
  saveDialog.showModal()
  saveName.select()
})
el('cancel-save').addEventListener('click', () => saveDialog.close())
saveName.addEventListener('input', () => saveName.setCustomValidity(''))
el<HTMLFormElement>('save-form').addEventListener('submit', event => {
  event.preventDefault()
  const name = saveName.value.trim().replace(/\.json$/i, '').trim()
  if (!name || name.endsWith('.') || /[<>:"/\\|?*]/.test(name) ||
      /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(name)) {
    saveName.setCustomValidity('請輸入有效的檔名。')
    saveName.reportValidity()
    return
  }
  const turn = round.valueAsNumber
  const board: BoardFile = { version: 1, phase: Number(phase.value), round: turn, drawnTile: drawn[0] ?? null, seats }
  const url = URL.createObjectURL(new Blob([JSON.stringify(board, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${name}.json`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  saveName.value = name
  saveDialog.close()
  status.textContent = '已儲存盤面 JSON。'
})

const boardFile = el<HTMLInputElement>('board-file')
el('load-board').addEventListener('click', () => boardFile.click())
boardFile.addEventListener('change', async () => {
  const file = boardFile.files?.[0]
  boardFile.value = ''
  if (!file) return
  try {
    if (file.size > 64 * 1024) throw new Error('盤面檔案過大。')
    const board = readBoardFile(await file.text())
    seats = board.seats
    drawn = board.drawnTile === null ? [] : [board.drawnTile]
    phase.value = String(board.phase)
    round.value = String(board.round)
    saveName.value = file.name.replace(/\.json$/i, '')
    sortKnownHand()
    renderBoard()
    status.textContent = '已載入盤面，可以接著編輯。'
  } catch (error) {
    status.textContent = error instanceof Error && !(error instanceof SyntaxError) ? error.message : '無法讀取盤面 JSON。'
  }
})

const exportButton = el<HTMLButtonElement>('export')
exportButton.addEventListener('click', async () => {
  exportButton.disabled = true
  try {
    await exportDiagram(el('diagram'))
    status.textContent = '已下載盤面 PNG。'
  } catch {
    status.textContent = '匯出失敗，請確認牌圖已載入後再試一次。'
  } finally {
    exportButton.disabled = false
  }
})
const initialTiles = sampleTiles(remainingTiles(seats, null), handSize + 1)
drawn = [initialTiles.pop()!]
seats[0].hand = initialTiles
sortKnownHand()
renderBoard()
