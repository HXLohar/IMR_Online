import './viewport.css'

// Coordinates are expressed in the landscape layout, including on portrait phones.
export function landscapePoint(x: number, y: number): { x: number; y: number } {
  return document.documentElement.dataset.rotated === 'true'
    ? { x: y - (window.visualViewport?.offsetTop ?? 0), y: (window.visualViewport?.width ?? innerWidth) - x }
    : { x, y }
}

export function layoutRect(element: Element): DOMRect {
  const r = element.getBoundingClientRect()
  if (document.documentElement.dataset.rotated !== 'true') return r
  const p = landscapePoint(r.right, r.top)
  return new DOMRect(p.x, p.y, r.height, r.width)
}

let lastOrientation = false
function resize(): void {
  const root = document.documentElement
  const mobile = matchMedia('(pointer: coarse)').matches || navigator.maxTouchPoints > 0
  const vv = window.visualViewport
  // The layout viewport keeps the orientation stable when the software keyboard opens.
  const rotated = mobile && document.documentElement.clientHeight > document.documentElement.clientWidth
  const width = Math.min(vv?.width ?? innerWidth, root.clientWidth)
  const height = Math.min(vv?.height ?? innerHeight, root.clientHeight)
  root.dataset.rotated = String(rotated)
  root.dataset.mobile = String(mobile)
  root.style.setProperty('--view-w', `${rotated ? height : width}px`)
  root.style.setProperty('--view-h', `${rotated ? width : height}px`)
  root.style.setProperty('--physical-w', `${width}px`)
  root.style.setProperty('--view-top', `${vv?.offsetTop ?? 0}px`)
  root.style.setProperty('--view-left', `${vv?.offsetLeft ?? 0}px`)
  if (lastOrientation !== rotated) {
    lastOrientation = rotated
    document.dispatchEvent(new Event('landscapechange'))
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  }
  document.dispatchEvent(new Event('landscaperesize'))
}
window.addEventListener('resize', resize)
window.visualViewport?.addEventListener('resize', resize)
window.visualViewport?.addEventListener('scroll', resize)
resize()
