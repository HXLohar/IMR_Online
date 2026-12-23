export async function exportDiagram(diagram: HTMLElement): Promise<void> {
  await Promise.all(Array.from(diagram.querySelectorAll('img'), img => img.decode()))
  await document.fonts.ready
  const canvas = document.createElement('canvas')
  const bounds = diagram.getBoundingClientRect()
  const scale = Math.min(2, 8192 / Math.max(bounds.width, bounds.height))
  canvas.width = Math.ceil(bounds.width * scale)
  canvas.height = Math.ceil(bounds.height * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('Canvas unavailable')
  ctx.scale(scale, scale)
  ctx.translate(-bounds.left, -bounds.top)

  function paintBox(element: HTMLElement, context: CanvasRenderingContext2D): void {
    const { x, y, width, height } = element.getBoundingClientRect()
    const style = getComputedStyle(element)
    context.beginPath()
    context.roundRect(x, y, width, height, parseFloat(style.borderTopLeftRadius) || 0)
    context.fillStyle = style.backgroundColor
    context.fill()
    const border = parseFloat(style.borderTopWidth)
    if (border) {
      context.strokeStyle = style.borderTopColor
      context.lineWidth = border
      context.stroke()
    }
  }

  function paintText(element: HTMLElement, context: CanvasRenderingContext2D): void {
    const { x, y, width, height } = element.getBoundingClientRect()
    const style = getComputedStyle(element)
    context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`
    context.fillStyle = style.color
    context.textAlign = style.textAlign === 'center' ? 'center' : 'left'
    context.textBaseline = 'middle'
    context.fillText(element.textContent ?? '', x + (context.textAlign === 'center' ? width / 2 : 0), y + height / 2)
  }

  function withRotation(context: CanvasRenderingContext2D, element: HTMLElement, angle: number, draw: () => void): void {
    if (!angle) {
      draw()
      return
    }
    const rect = element.getBoundingClientRect()
    const x = rect.left + rect.width / 2
    const y = rect.top + rect.height / 2
    context.save()
    context.translate(x, y)
    context.rotate(angle * Math.PI / 180)
    context.translate(-x, -y)
    draw()
    context.restore()
  }

  function paintTiles(row: HTMLElement, context: CanvasRenderingContext2D): void {
    const rotation = Number(row.classList.contains('tile-row') ? row.dataset.rotation : 0)
    row.querySelectorAll<HTMLImageElement>('.tile img').forEach(img => {
      const tile = img.parentElement!
      withRotation(context, tile, rotation, () => {
        if (tile.classList.contains('latest-discard')) paintBox(tile, context)
        const { x, y, width, height } = img.getBoundingClientRect()
        context.drawImage(img, x, y, width, height)
      })
    })
    row.querySelectorAll<HTMLElement>('.called-badge').forEach(badge => {
      paintBox(badge, context)
      paintText(badge, context)
    })
  }

  diagram.classList.add('export-measure')
  try {
    paintBox(diagram, ctx)
    paintText(diagram.querySelector('.diagram-title')!, ctx)
    paintText(diagram.querySelector('#diagram-phase')!, ctx)
    diagram.querySelectorAll<HTMLElement>('.seat, #rivers').forEach(section => {
      paintBox(section, ctx)
      paintText(section.querySelector('h3')!, ctx)
    })
    diagram.querySelectorAll<HTMLElement>('.board-zone:not([hidden])').forEach(zone => {
      paintBox(zone, ctx)
      const label = zone.querySelector<HTMLElement>('h4')!
      paintText(label.querySelector('button') ?? label, ctx)
    })
    diagram.querySelectorAll<HTMLElement>('.tile-row').forEach(row => paintTiles(row, ctx))
    diagram.querySelectorAll<HTMLElement>('.call-group').forEach(group => {
      withRotation(ctx, group, Number(group.dataset.rotation), () => {
        paintBox(group, ctx)
        paintTiles(group, ctx)
        const source = group.querySelector<HTMLElement>('.call-source')
        if (source) paintText(source, ctx)
      })
    })
  } finally {
    diagram.classList.remove('export-measure')
  }

  const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(result => {
    if (result) resolve(result)
    else reject(new Error('PNG encoding failed'))
  }, 'image/png'))
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'IMR-麻將盤面.png'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
