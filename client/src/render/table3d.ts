import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { store } from '../state/store'
import { tableTiles, tableSummary } from './table-state'
import type { TableTile } from './table-state'
import './table3d.css'

let disposeActive: (() => void) | undefined
export function mountTable(host: HTMLElement): { update: () => void; dispose: () => void } {
  disposeActive?.()
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  renderer.setClearColor(0x10281f)
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = .95
  renderer.domElement.ariaLabel = '3D 麻將牌桌'
  host.append(renderer.domElement)
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(38, 1, .1, 100)
  scene.add(new THREE.HemisphereLight(0xfff5df, 0x17473d, 1.1))
  const light = new THREE.DirectionalLight(0xfff6d7, 2)
  light.position.set(-8, 16, 7)
  light.castShadow = true
  light.shadow.mapSize.set(2048, 2048)
  Object.assign(light.shadow.camera, { left: -13, right: 13, top: 13, bottom: -13 })
  light.shadow.normalBias = .035
  light.shadow.bias = -.0002
  scene.add(light)
  const felt = new THREE.Mesh(new RoundedBoxGeometry(21.5, .15, 15.3, 3, .1), new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1 }))
  felt.position.y = -.12
  felt.receiveShadow = true
  const feltCanvas = document.createElement('canvas')
  feltCanvas.width = feltCanvas.height = 256
  const fc = feltCanvas.getContext('2d')!
  fc.fillStyle = '#14544a'; fc.fillRect(0, 0, 256, 256)
  let seed = 17
  for (let i = 0; i < 9000; i++) {
    seed = seed * 16807 % 2147483647; const x = seed % 256
    seed = seed * 16807 % 2147483647
    fc.fillStyle = i % 2 ? 'rgba(255,255,255,.05)' : 'rgba(0,0,0,.06)'
    fc.fillRect(x, seed % 256, 1, 1)
  }
  const feltTexture = new THREE.CanvasTexture(feltCanvas)
  feltTexture.wrapS = feltTexture.wrapT = THREE.RepeatWrapping
  feltTexture.repeat.set(6, 4); feltTexture.colorSpace = THREE.SRGBColorSpace
  felt.material.map = feltTexture
  scene.add(felt)
  const rim = new THREE.Mesh(new RoundedBoxGeometry(23, 1, 16.8, 3, .3), new THREE.MeshStandardMaterial({ color: 0x344534, roughness: .6 }))
  rim.position.y = -.7
  rim.castShadow = true; rim.receiveShadow = true
  scene.add(rim)
  const center = new THREE.Mesh(new RoundedBoxGeometry(3, .14, 3, 3, .14), new THREE.MeshStandardMaterial({ color: 0xb6a36d, metalness: .4, roughness: .5 }))
  center.position.y = -.03
  scene.add(center)
  const scoreCanvas = document.createElement('canvas')
  scoreCanvas.width = scoreCanvas.height = 768
  const scoreContext = scoreCanvas.getContext('2d')!
  const scoreTexture = new THREE.CanvasTexture(scoreCanvas)
  scoreTexture.colorSpace = THREE.SRGBColorSpace
  scoreTexture.anisotropy = Math.min(16, renderer.capabilities.getMaxAnisotropy())
  const scoreFace = new THREE.Mesh(new THREE.PlaneGeometry(2.8, 2.8), new THREE.MeshBasicMaterial({ map: scoreTexture, toneMapped: false }))
  scoreFace.rotation.x = -Math.PI / 2; scoreFace.position.y = .048; scene.add(scoreFace)
  function updateScores() {
    const summary = tableSummary(store), ctx = scoreContext
    ctx.fillStyle = '#092b23'; ctx.fillRect(0, 0, 768, 768)
    ctx.strokeStyle = '#607b5d'; ctx.lineWidth = 3; ctx.strokeRect(142, 142, 484, 484)
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
    const fitFont = (text: string, largest: number, width: number) => {
      ctx.font = `bold ${largest}px system-ui`
      const size = Math.min(largest, largest * width / Math.max(1, ctx.measureText(text).width))
      ctx.font = `bold ${Math.floor(size)}px system-ui`
    }
    ctx.fillStyle = store.overtimeActive ? '#ffe19b' : '#f4ead1'
    fitFont(summary.remaining, 380, 444); ctx.fillText(summary.remaining, 384, 384)
    for (let i = 0; i < 4; i++) {
      ctx.save(); ctx.translate(384, 384); ctx.rotate(-i * Math.PI / 2)
      fitFont(summary.scores[i], 132, 508); ctx.fillStyle = i === 0 ? '#f6d887' : '#eee7d1'
      ctx.fillText(summary.scores[i], 0, 312); ctx.restore()
    }
    scoreTexture.needsUpdate = true
    host.dataset.remaining = summary.remaining
    host.dataset.scores = summary.scores.join('|')
    renderer.domElement.setAttribute('aria-label', `3D 麻將牌桌 · ${summary.remaining} · ${summary.scores.join(' / ')}`)
  }
  const geometry = new RoundedBoxGeometry(.58, .33, .8, 3, .035)
  const body = new THREE.MeshStandardMaterial({ color: 0xf3ecd8, roughness: .65 })
  const gold = new THREE.MeshStandardMaterial({ color: 0xffd46c, emissive: 0x4c3000, roughness: .6 })
  const faceGeometry = new THREE.PlaneGeometry(.58, .8)
  const materials = new Map<string, THREE.MeshBasicMaterial>()
  const loader = new THREE.TextureLoader()
  let alive = true, frame = 0, signature = '', first = true
  const nodes = new Map<string, { group: THREE.Group; data: string; start: number; target: number }>()
  const reduced = matchMedia('(prefers-reduced-motion: reduce)')
  const draw = () => {
    frame = 0
    if (!alive) return
    let moving = false
    const now = performance.now()
    for (const node of nodes.values()) {
      const p = reduced.matches ? 1 : Math.min(1, (now - node.start) / 190)
      node.group.position.y = node.target + (1 - p) ** 2 * 1.1
      if (p < 1) moving = true
    }
    renderer.render(scene, camera)
    if (moving) frame = requestAnimationFrame(draw)
  }
  const requestDraw = () => { if (alive && !frame) frame = requestAnimationFrame(draw) }
  function material(tile: string | null) {
    const key = tile ?? 'tile_back'
    let mat = materials.get(key)
    if (!mat) {
      const texture = loader.load(`/tiles/${key}.png`, requestDraw)
      // Remove the original PNG outer transparent margin and duplicate black frame.
      if (tile !== null) { texture.repeat.set(.83, .83); texture.offset.set(.085, .085) }
      texture.colorSpace = THREE.SRGBColorSpace
      texture.anisotropy = Math.min(16, renderer.capabilities.getMaxAnisotropy())
      // Printed ink and UI text retain their original contrast under the table's exposure.
      mat = new THREE.MeshBasicMaterial({ map: texture, transparent: true, toneMapped: false })
      materials.set(key, mat)
    }
    return mat
  }
  function mesh(tile: TableTile) {
    const group = new THREE.Group()
    const block = new THREE.Mesh(geometry, tile.highlight ? gold : body)
    block.castShadow = true; block.receiveShadow = true; group.add(block)
    const face = new THREE.Mesh(faceGeometry, material(tile.tile))
    face.rotation.x = -Math.PI / 2
    face.position.y = .168
    group.add(face)
    // Rotate the local upright rack around the table, rather than tilting in world axes.
    group.rotation.order = 'YXZ'
    if (tile.standing) group.rotation.x = -Math.PI / 2
    group.rotation.y = tile.angle
    group.position.set(tile.x, tile.standing ? .4 : .16, tile.z)
    return group
  }
  const resize = () => {
    if (!alive) return
    const w = host.clientWidth, h = host.clientHeight
    if (!w || !h) return
    camera.aspect = w / h
    const distance = Math.max(23.5, 23.5 * 1.65 / camera.aspect)
    const angle = 56 * Math.PI / 180
    camera.position.set(0, Math.sin(angle) * distance, Math.cos(angle) * distance)
    camera.lookAt(0, 0, 0)
    camera.updateProjectionMatrix()
    renderer.setSize(w, h, false)
    requestDraw()
  }
  const observer = new ResizeObserver(resize)
  observer.observe(host)
  const interrupt = () => { for (const n of nodes.values()) n.start = 0; resize() }
  document.addEventListener('landscaperesize', interrupt)
  const lost = (e: Event) => { e.preventDefault(); dispose(); host.dispatchEvent(new Event('tablefailed')) }
  renderer.domElement.addEventListener('webglcontextlost', lost)
  function update() {
    const tiles = tableTiles(store)
    const next = JSON.stringify([tiles, tableSummary(store)])
    if (next === signature) return
    signature = next
    updateScores()
    const ids = new Set(tiles.map(t => t.id))
    for (const [id, node] of nodes) if (!ids.has(id)) { scene.remove(node.group); nodes.delete(id) }
    for (const tile of tiles) {
      const data = JSON.stringify(tile), old = nodes.get(tile.id)
      if (old?.data === data) continue
      if (old) scene.remove(old.group)
      const group = mesh(tile)
      nodes.set(tile.id, { group, data, start: first || old ? 0 : performance.now(), target: group.position.y })
      scene.add(group)
    }
    first = false
    resize()
  }
  function dispose() {
    if (!alive) return
    alive = false
    cancelAnimationFrame(frame)
    observer.disconnect()
    document.removeEventListener('landscaperesize', interrupt)
    renderer.domElement.removeEventListener('webglcontextlost', lost)
    scene.traverse(obj => { if (obj instanceof THREE.Mesh) obj.geometry.dispose() })
    for (const mat of materials.values()) { mat.map?.dispose(); mat.dispose() }
    body.dispose(); gold.dispose(); feltTexture.dispose(); scoreTexture.dispose()
    ;(scoreFace.material as THREE.Material).dispose()
    ;(felt.material as THREE.Material).dispose(); (rim.material as THREE.Material).dispose(); (center.material as THREE.Material).dispose()
    renderer.dispose()
    renderer.domElement.remove()
  }
  disposeActive = dispose
  update()
  return { update, dispose }
}
