import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { chromium } from 'playwright'

const server = await createServer({ server: { port: 5188, strictPort: true } })
await server.listen()
const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/**', route => route.fulfill({ status: 401, contentType: 'application/json', body: '{}' }))
  await page.goto('http://localhost:5188')
  await page.evaluate(async () => {
    const { updateStore } = await import('/src/state/store.ts')
    updateStore({ phase: 'playing', mySeat: 2, currentSeat: 2, turnId: 7, turnDeadlineAt: Date.now() + 30000,
      hand: ['1c','2c','3c','4c','5c','6c','7c','8c','9c','1b','2b','3b','4b','4b'], drawnTile: '4b', myTurnOptions: ['discard'],
      players: [0,1,2,3].map(seat => ({seat, name: `測試 ${seat}`, score: 10000})),
      river: Array(28).fill('1d'), calledRiverTiles: {2:[0]}, declaredWaitMarks: {2:{riverIndex:3,tile:'1d'}}, lastDiscard: { seat:2, riverIndex:27, tile:'1d' },
      others: Object.fromEntries([0,1,3].map(seat => [seat,{seat,name:`測試 ${seat}`,score:10000,hand_count:10,connected:true,river:Array(30).fill('3c'),calls:['open|上家|0|[1c2c3c]']}])) })
    document.querySelector('#auth-screen').style.display = 'none'
    document.querySelector('#app').className = 'game-mode'
    document.body.classList.add('game-mode')
    document.querySelector('#board').style.display = ''
    const { renderBoard } = await import('/src/render/board.ts')
    const { renderControls } = await import('/src/render/controls.ts')
    renderBoard(); renderControls()
    const { syncTable } = await import('/src/render/table-controller.ts')
    syncTable()
  })
  await page.locator('#table-3d canvas').waitFor()
  const actionSizes=await page.locator('.battle-actions button:visible').evaluateAll(nodes=>nodes.map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}))
  assert(actionSizes.length>=4 && actionSizes.every(([w,h])=>w===112&&h===36))
  let selectedIndex = 2
  for (const [width,height] of [[1366,768],[1920,1080],[1280,720]]) {
    await page.setViewportSize({width,height})
    await page.waitForTimeout(250)
    const metrics = await page.evaluate(() => {
      const canvas = document.querySelector('canvas').getBoundingClientRect()
      const tiles = [...document.querySelectorAll('#hand-area .tile')].map(e => e.getBoundingClientRect())
      return { ratio: canvas.width*canvas.height/(innerWidth*innerHeight),
        fits: tiles.every(r => r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight),
        onTable: tiles.every(r => r.top>canvas.top && r.bottom<canvas.bottom), count:tiles.length }
    })
    assert(metrics.ratio>.87, `Table should fill the desktop viewport at ${width}x${height}`)
    assert(metrics.fits && metrics.onTable, 'The entire local rack should sit on the near edge of the table')
    assert.equal(metrics.count,14)
    selectedIndex++
    await page.locator('#hand-area .tile').nth(selectedIndex).click()
    assert(await page.locator('#hand-area .tile').nth(selectedIndex).evaluate(e => e.classList.contains('selected')))
    assert.equal(await page.locator('#hand-area .tile').nth(selectedIndex).evaluate(e=>getComputedStyle(e).outlineColor),'rgb(17, 17, 17)')
  }
  assert(await page.evaluate(async () => {
    const { store } = await import('/src/state/store.ts')
    const { tableTiles } = await import('/src/render/table-state.ts')
    const tiles = tableTiles(store)
    const own = tiles.filter(t=>t.id.startsWith('2:river:'))
    const row = own.filter(t=>t.id !== '2:river:0' && Number(t.id.split(':')[2])<6)
    return row.length===5 && own.find(t=>t.id==='2:river:6').z > row[0].z
      && tiles.find(t=>t.id==='3:back:0').x > 0 && tiles.find(t=>t.id==='1:back:0').x < 0
      && !tiles.some(t => t.id==='2:river:0') && tiles.filter(t=>t.highlight).length===1 && tiles.filter(t=>t.standing).length===30
  }))
  await page.evaluate(async () => { const { syncTable } = await import('/src/render/table-controller.ts'); syncTable(); syncTable() })
  assert.equal(await page.locator('canvas').count(),1)
  await page.evaluate(async () => {
    const { updateStore } = await import('/src/state/store.ts')
    updateStore({ wallCount: 8, overtimeActive: true, players:[{seat:2,name:'Me',score:12345},{seat:3,name:'Next',score:-1200},{seat:0,name:'Opposite',score:30000},{seat:1,name:'Previous',score:8888}] })
    const { syncTable } = await import('/src/render/table-controller.ts'); syncTable()
  })
  assert.equal(await page.locator('#table-3d').getAttribute('data-remaining'),'+8')
  assert.equal(await page.locator('#table-3d').getAttribute('data-scores'),'12,345|-1,200|30,000|8,888')
  assert(!(await page.locator('#wall-counter').isVisible()))
  assert(!(await page.locator('#player-area .player-details').textContent()).includes('12,345'))
  const imageFillsFace = await page.locator('#hand-area .tile').first().evaluate(tile => {
    const face = tile.getBoundingClientRect(), image = tile.querySelector('img').getBoundingClientRect()
    return image.width >= face.width && image.height >= face.height
  })
  assert(imageFillsFace)
  // A completed four-Quad hand blocks others. Four Quads spread across seats do not.
  await page.evaluate(async () => {
    const {store}=await import('/src/state/store.ts')
    store.wallCount=10;store.canDiscardFaceDown=true;store.currentSeat=store.mySeat;store.myTurnOptions=['discard']
    store.calls=[]
    const quad='concealed_quad_declare|Previous|-1|[1c1c1c1c]'
    store.others[0].calls=Array(4).fill(quad);store.others[1].calls=[];store.others[3].calls=[]
    const {renderControls}=await import('/src/render/controls.ts');renderControls()
  })
  assert(await page.locator('.pass-toggle').isDisabled())
  await page.evaluate(async () => {
    const {store}=await import('/src/state/store.ts')
    const quad='concealed_quad_declare|Previous|-1|[1c1c1c1c]'
    store.calls=[quad];for(const other of Object.values(store.others))other.calls=[quad]
    const {renderControls}=await import('/src/render/controls.ts');renderControls()
  })
  assert(!(await page.locator('.pass-toggle').isDisabled()))
  await page.evaluate(async()=>{const {store}=await import('/src/state/store.ts');store.wallCount=0;const {renderControls}=await import('/src/render/controls.ts');renderControls()})
  assert(await page.locator('.pass-toggle').isDisabled())
  await page.evaluate(() => document.querySelector('canvas').dispatchEvent(new Event('webglcontextlost',{cancelable:true})))
  await page.locator('#table-3d.table-flat img').first().waitFor()
  assert.equal(await page.locator('canvas').count(),0)
  assert.equal(await page.locator('#hand-area .tile').count(),14)
  await page.evaluate(async()=>{ const {leaveTable}=await import('/src/render/table-controller.ts'); leaveTable() })
  assert.equal(await page.locator('#table-3d').count(),0)
  assert.deepEqual(errors,[])
  console.log('Desktop 3D table: viewport coverage, rack clicks, seat mapping, hidden tiles, long rivers, context loss and cleanup passed.')
} finally { await browser.close(); await server.close() }
