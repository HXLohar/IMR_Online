import { store } from '../state/store'
import { tableTiles, tableSummary } from './table-state'
let active: { update: () => void; dispose: () => void } | undefined
let loading = false, failed = false, generation = 0
let drawnKey = ""
function flatTable() {
  const host = document.createElement("div")
  host.id = "table-3d"; host.className = "table-flat"
  document.querySelector(".table-surface")!.prepend(host)
  document.querySelector("#app")!.classList.add("table-3d")
  const update = () => {
    host.replaceChildren()
    const summary = tableSummary(store)
    host.dataset.remaining = summary.remaining; host.dataset.scores = summary.scores.join('|')
    const panel = document.createElement('div'); panel.className = 'flat-scoreboard'
    const count = document.createElement('b'); count.textContent = summary.remaining; panel.append(count)
    summary.scores.forEach((score, i) => { const label = document.createElement('span'); label.className = `edge-${i}`; label.textContent = score; panel.append(label) })
    host.append(panel)
    for (const tile of tableTiles(store)) {
      const img = document.createElement("img")
      img.src = `/tiles/${tile.tile ?? "tile_back"}.png`
      img.alt = tile.tile ?? "牌背"
      img.style.left = `${49 + tile.x * 3.6}%`
      img.style.top = `${44 + tile.z * 5}%`
      img.style.transform = `rotate(${tile.angle}rad)`
      if (tile.highlight) img.className = "latest"
      host.append(img)
    }
  }
  update()
  return { update, dispose: () => host.remove() }
}
export function leaveTable(): void {
  generation++
  drawnKey = ''
  active?.dispose()
  active = undefined
  document.querySelector('#table-3d')?.remove()
  document.querySelector('#app')?.classList.remove('table-3d')
}
export function syncTable(): void {
  const key = `${store.turnId}:${store.drawnTile}`
  if (key !== drawnKey) { document.querySelector("#hand-area .drawn-tile")?.classList.add("arriving"); drawnKey = key }
  if (active) { active.update(); return }
  if (loading || !document.querySelector('#app.game-mode')) return
  if (failed) { active = flatTable(); return }
  loading = true
  const token = generation
  import('./table3d').then(({ mountTable }) => {
    if (token !== generation) return
    const surface = document.querySelector<HTMLElement>('.table-surface')!
    const host = document.createElement('div')
    host.id = 'table-3d'
    surface.prepend(host)
    host.addEventListener('tablefailed', () => { failed = true; leaveTable(); active = flatTable() })
    try {
      active = mountTable(host)
      document.querySelector('#app')?.classList.add('table-3d')
    } catch (error) {
      console.warn('3D table unavailable; using 2D table.', error)
      failed = true
      leaveTable()
      active = flatTable()
    }
  }).catch(error => { failed = true; active = flatTable(); console.warn('3D table could not load', error) }).finally(() => { loading = false })
}
