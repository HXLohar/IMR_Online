import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { chromium } from 'playwright'

const server=await createServer({server:{port:5189,strictPort:true}})
await server.listen()
const browser=await chromium.launch({channel:'chrome',headless:true})
try {
  const page=await browser.newPage({viewport:{width:1366,height:768}})
  const requests=[]
  await page.route('**/api/**',r=>r.fulfill({status:401,contentType:'application/json',body:'{}'}))
  await page.route('**/api/leaderboard/winning-hands?**',r=>{
    const url=new URL(r.request().url()); requests.push(url.searchParams)
    const p=Number(url.searchParams.get('page'))
    return r.fulfill({contentType:'application/json',body:JSON.stringify({page:p,pages:5,total:100,items:[{rank:(p-1)*20+1,username:'Sample player',score:500,achieved_at:100,win_type:'tsumo',hand:['3b','4c','2c','1c','2c','E','E','3c','4b','5b','6b'],winning_tile:'2c',calls:['concealed_quad_declare|Previous|1|[5b5b5b5b]'],fans:[{id:407,name:'槓上開花',name_e:'Kong Flower'}]}]})})
  })
  await page.goto('http://localhost:5189')
  page.setDefaultTimeout(5000)
  await page.evaluate(async()=>{const {setLocale}=await import('/src/i18n.ts');setLocale('zh-Hant')})
  await page.locator('#auth-screen .community-entry button').first().click()
  await page.getByRole('tab',{name:'報聽',exact:true}).click()
  assert((await page.locator('#rules-panel').textContent()).includes('100 分'))
  await page.getByRole('tab',{name:'扣打',exact:true}).click()
  assert((await page.locator('#rules-panel').textContent()).includes('4500'))
  for(const locale of ['en','zh-Hans','zh-Hant']) {
    await page.evaluate(async locale=>{const {setLocale}=await import('/src/i18n.ts');setLocale(locale)},locale)
    assert((await page.locator('#rules-panel').textContent()).length>200)
    if(locale==='en')assert(!/\b(kong|kan)s?\b/i.test(await page.locator('#rules-panel').textContent()))
  }
  await page.getByRole('button',{name:'關閉',exact:true}).click()
  assert.equal(await page.locator('#achievements-btn, a[href="/board-editor.html"]').count(),0)
  await page.evaluate(()=>{
    document.querySelector('#app').className='shell-mode'
    document.querySelector('#auth-screen').style.display='none'
    document.querySelector('#lobby-screen').style.display=''
  })
  for(const locale of ['zh-Hant','zh-Hans','en']) {
    await page.evaluate(async locale=>{const {setLocale}=await import('/src/i18n.ts');setLocale(locale)},locale)
    const buttons=await page.locator('.shell-user button').evaluateAll(nodes=>nodes.map(e=>{const r=e.getBoundingClientRect();return {w:r.width,h:r.height,y:r.top}}))
    assert.equal(buttons.length,6)
    assert(buttons.every(b=>b.w===112&&b.h===36))
    assert.equal(new Set(buttons.map(b=>b.y)).size,2)
  }
  await page.evaluate(async()=>{const {setLocale}=await import('/src/i18n.ts');setLocale('zh-Hant')})
  await page.locator('.shell-user .community-entry button').nth(1).click()
  await page.getByText('Sample player',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('ranked_only'),'false')
  assert.equal(requests.at(-1).get('exclude_overtime'),'false')
  await page.getByLabel('僅段位對戰',{exact:true}).check()
  await page.getByText('Sample player',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('ranked_only'),'true')
  await page.getByRole('button',{name:'下一頁',exact:true}).click()
  await page.getByText('2 / 5',{exact:true}).waitFor()
  await page.getByLabel('不考慮加時',{exact:true}).check()
  await page.getByText('1 / 5',{exact:true}).waitFor()
  assert.equal(requests.at(-1).get('exclude_overtime'),'true')
  await page.evaluate(async()=>{const {setLocale}=await import('/src/i18n.ts');setLocale('en')})
  await page.getByText('Quad Flower',{exact:true}).waitFor()
  assert.equal(await page.locator('.leaderboard-tiles .tile').count(),15)
  assert.deepEqual(await page.locator('.leaderboard-tiles > .tile').evaluateAll(nodes=>nodes.map(e=>e.dataset.tile)),['1c','2c','3c','4c','3b','4b','5b','6b','E','E'])
  assert.equal(await page.locator('.winning-hand-completion .result-hand-plus').textContent(),'+')
  assert.equal(await page.locator('.winning-hand-completion .winning').getAttribute('data-tile'),'2c')
  assert.equal(await page.locator('.winning-hand-labels .result-tag').count(),2)
  assert((await page.locator('.winning-hand-labels').textContent()).toLowerCase().includes('quad'))
  assert.equal(await page.locator('#leaderboard-dialog').evaluate(e=>e.scrollWidth<=e.clientWidth),true)
  console.log('Rules: all locales, tabs and Quad terminology passed. Leaderboard: default filters, filtering, pagination reset and winning tile rendering passed.')
} finally {await browser.close();await server.close()}
