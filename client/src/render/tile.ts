import { t } from '../i18n'

declare const __TILE_IMAGES__: Record<string, string>
const tileImages = __TILE_IMAGES__

export function makeTile(tile: string | null, classes: string[] = []): HTMLElement {
  const div = document.createElement('div')
  div.className = ['tile', ...classes].join(' ')
  if (classes.includes('clickable')) {
    div.tabIndex = 0
    div.role = 'button'
    div.ariaLabel = tile ? t('board.tile.select', { tile }) : t('board.tile.faceDown')
  }
  const img = document.createElement('img')
  if (tile === null) {
    div.classList.add('face-down')
    img.alt = t('board.tile.faceDown')
  } else {
    div.dataset.tile = tile
    img.alt = tile
  }
  const name = tile ?? 'tile_back'
  const original = `/tiles/${name}.png`
  img.onerror = () => {
    if (img.src.startsWith('data:')) {
      img.src = original
      return
    }
    img.remove()
    if (tile !== null) {
      const label = document.createElement('span')
      label.className = 'tile-fallback'
      label.textContent = tile
      div.appendChild(label)
    }
  }
  img.src = tileImages[name] ?? original
  img.draggable = false
  div.appendChild(img)
  if (classes.includes('claimed-tile')) {
    const badge = document.createElement('span')
    badge.className = 'called-badge'
    badge.textContent = 'C'
    div.appendChild(badge)
  }
  return div
}
